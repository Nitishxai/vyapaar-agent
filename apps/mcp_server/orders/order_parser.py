import ipaddress
import json
import re
from http.client import HTTPException
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from nitrostack import injectable
from pydantic import ValidationError

from apps.mcp_server.orders.order_schemas import (
    OrderDraft,
    OrderParseOutput,
    OrderInput,
    ParsedOrderItem,
    parse_explicit_quantity,
)

OLLAMA_MODEL = "llama3.2:3b"
OLLAMA_API_URL = "http://127.0.0.1:11434/api/chat"
CLARIFICATION_MESSAGE = (
    "I couldn't safely verify every product and quantity in that order. "
    "Please clarify the missing or ambiguous details."
)
SYSTEM_PROMPT = """Copy line items from the order into the provided JSON schema.
A product and quantity must both appear explicitly in the same order clause.
Copy product_text and quantity_text exactly. quantity_text must be only the
number word or digits, not a unit. Never reuse a quantity across clauses or
infer a product or quantity. In Hinglish, "de do" means "give"; it is not the
number "do". If any requested item lacks a quantity in its own clause, return
{"items":[]}.

Examples:
Order: Add 2 packs of tea and 3 coffee.
JSON: {"items":[{"product_text":"tea","quantity_text":"2"},{"product_text":"coffee","quantity_text":"3"}]}
Order: मुझे दो चाय और 3 कॉफी चाहिए
JSON: {"items":[{"product_text":"चाय","quantity_text":"दो"},{"product_text":"कॉफी","quantity_text":"3"}]}
Order: Mujhe do chai aur 3 coffee chahiye
JSON: {"items":[{"product_text":"chai","quantity_text":"do"},{"product_text":"coffee","quantity_text":"3"}]}
Order: Bhai 2 Maggi aur Parle-G de do.
JSON: {"items":[]}"""


class OrderParserUnavailableError(RuntimeError):
    """Local Ollama could not complete an order parsing request."""


def _validate_loopback_url(api_url: str) -> None:
    parsed = urlsplit(api_url)
    if parsed.scheme != "http" or parsed.username or parsed.password:
        raise ValueError("Ollama must use an unauthenticated local HTTP endpoint")
    try:
        address = ipaddress.ip_address(parsed.hostname or "")
    except ValueError as exc:
        raise ValueError("Ollama endpoint must use a loopback IP address") from exc
    if not address.is_loopback or parsed.path != "/api/chat":
        raise ValueError("Ollama endpoint must be the local /api/chat endpoint")


def _contains_verbatim(text: str, phrase: str) -> bool:
    phrase = phrase.strip()
    if not phrase:
        return False
    pattern = rf"(?<!\w){re.escape(phrase)}(?!\w)"
    return re.search(pattern, text, flags=re.IGNORECASE | re.UNICODE) is not None


def _phrase_spans(text: str, phrase: str) -> list[tuple[int, int]]:
    phrase = phrase.strip()
    if not phrase:
        return []
    pattern = rf"(?<!\w){re.escape(phrase)}(?!\w)"
    return [
        (match.start(), match.end())
        for match in re.finditer(pattern, text, flags=re.IGNORECASE | re.UNICODE)
    ]


def _order_clauses(text: str) -> list[tuple[int, int]]:
    separators = re.compile(r"\b(?:and|aur)\b|और|[,;،؛\n]", re.IGNORECASE)
    clauses: list[tuple[int, int]] = []
    start = 0
    for separator in separators.finditer(text):
        clauses.append((start, separator.start()))
        start = separator.end()
    clauses.append((start, len(text)))
    return clauses


def _span_distance(left: tuple[int, int], right: tuple[int, int]) -> int:
    return max(0, left[0] - right[1], right[0] - left[1])


def _associated_quantity_span(
    text: str,
    product_text: str,
    quantity_text: str,
    other_products: list[str],
) -> tuple[int, int] | None:
    numeric_quantity = re.fullmatch(r"\d+(?:,\d{3})*", quantity_text.strip()) is not None
    associations: list[tuple[int, int, int]] = []

    for clause_start, clause_end in _order_clauses(text):
        clause = text[clause_start:clause_end]
        product_spans = _phrase_spans(clause, product_text)
        quantity_spans = _phrase_spans(clause, quantity_text)
        if not product_spans or not quantity_spans:
            continue

        other_spans = [
            span
            for other_product in other_products
            if other_product.casefold() != product_text.casefold()
            for span in _phrase_spans(clause, other_product)
        ]
        for product_span in product_spans:
            for quantity_span in quantity_spans:
                if not numeric_quantity and quantity_span[1] > product_span[0]:
                    continue
                distance = _span_distance(product_span, quantity_span)
                if other_spans and any(
                    _span_distance(quantity_span, other_span) <= distance
                    for other_span in other_spans
                ):
                    continue
                associations.append(
                    (
                        distance,
                        clause_start + quantity_span[0],
                        clause_start + quantity_span[1],
                    )
                )

    if not associations:
        return None

    associations.sort()
    if len(associations) > 1 and associations[0][0] == associations[1][0]:
        return None
    return associations[0][1], associations[0][2]


def _needs_clarification() -> OrderParseOutput:
    return OrderParseOutput(
        status="needs_clarification",
        items=[],
        message=CLARIFICATION_MESSAGE,
    )


@injectable()
class OllamaOrderParser:
    def __init__(
        self,
        api_url: str = OLLAMA_API_URL,
        timeout_seconds: float = 45,
    ) -> None:
        _validate_loopback_url(api_url)
        self.api_url = api_url
        self.timeout_seconds = timeout_seconds

    def _request_model(self, order_text: str) -> bytes:
        payload = {
            "model": OLLAMA_MODEL,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": order_text},
            ],
            "format": OrderDraft.model_json_schema(),
            "stream": False,
            "options": {"temperature": 0},
        }
        request = Request(
            self.api_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout_seconds) as response:
                return response.read()
        except (HTTPException, URLError, TimeoutError, OSError) as exc:
            raise OrderParserUnavailableError(
                "Local Ollama is unavailable. Ensure it is running with "
                f"the {OLLAMA_MODEL} model installed."
            ) from exc

    def parse(self, order: OrderInput) -> OrderParseOutput:
        try:
            response = json.loads(self._request_model(order.order_text))
            content = response["message"]["content"]
            if not isinstance(content, str):
                return _needs_clarification()
            draft = OrderDraft.model_validate_json(content)
        except (
            json.JSONDecodeError,
            KeyError,
            TypeError,
            UnicodeDecodeError,
            ValidationError,
        ):
            return _needs_clarification()

        parsed_items: list[ParsedOrderItem] = []
        used_quantity_spans: set[tuple[int, int]] = set()
        all_products = [item.product_text for item in draft.items]
        for item in draft.items:
            quantity = parse_explicit_quantity(item.quantity_text)
            quantity_span = _associated_quantity_span(
                order.order_text,
                item.product_text,
                item.quantity_text,
                all_products,
            )
            if (
                quantity is None
                or quantity <= 0
                or not _contains_verbatim(order.order_text, item.product_text)
                or quantity_span is None
                or quantity_span in used_quantity_spans
            ):
                return _needs_clarification()
            used_quantity_spans.add(quantity_span)
            parsed_items.append(
                ParsedOrderItem(
                    product_name=item.product_text.strip(),
                    quantity=quantity,
                    product_evidence=item.product_text,
                    quantity_evidence=item.quantity_text,
                )
            )

        if not parsed_items:
            return _needs_clarification()

        return OrderParseOutput(
            status="parsed",
            items=parsed_items,
            message="Order details were extracted from the provided text; verify before use.",
        )
