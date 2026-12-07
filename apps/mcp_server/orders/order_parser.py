from collections.abc import Sequence
import ipaddress
import json
import os
import re
import unicodedata
from http.client import HTTPException
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener, urlopen

_DEFAULT_URLOPEN = urlopen
_NO_PROXY_OPENER = build_opener(ProxyHandler({}))

from nitrostack import injectable
from pydantic import ValidationError

from apps.mcp_server.inventory.inventory_schemas import ProductOutput
from apps.mcp_server.orders.order_schemas import (
    OrderDraft,
    OrderParseOutput,
    OrderInput,
    OrderUnit,
    ParsedOrderItem,
    parse_explicit_quantity,
)

OLLAMA_MODEL = "llama3.2:3b"
OLLAMA_API_URL = "http://127.0.0.1:11434/api/chat"
CLARIFICATION_MESSAGE = (
    "I couldn't safely verify every product, quantity, and unit in that order. "
    "Please clarify the missing or ambiguous details."
)
TOKEN_EDGE_PUNCTUATION = ".,!?;:()[]{}\"'।॥"
SYSTEM_PROMPT = """Copy line items from the order into the provided JSON schema.
A product and quantity must both appear explicitly in the same order clause.
Copy product_text, quantity_text, and any unit_text verbatim as exact
substrings of the user order. Preserve the exact script and spelling of the
user input: NEVER transliterate or translate Latin/Hinglish words (such as
chawal, maggi, kg) into Devanagari, and NEVER transliterate Devanagari words
into Latin. quantity_text must be only the number word or digits, not a unit.
CRITICAL UNIT RULE: If no unit word appears explicitly in the clause,
unit_text MUST be null. NEVER guess or invent "pack", "packs", "piece", or
"pieces" from a product name or quantity (for example, "3 maggi de do" has NO
unit word, so unit_text MUST be null). Supported units are kg (kilo, kilogram,
किलो, किलोग्राम, किग्रा), gram/g (ग्राम, ग्रा), litre (litres, लीटर), ml
(मिलीलीटर, मिली), piece (pieces, पीस), pack (packs, पैकेट), and dozen
(दर्जन). Never infer a product, quantity, or unit, convert quantities or
units, or reuse evidence across products. In Hinglish, "de do" means "give"; it
is not the number "do". If any requested product or quantity is missing, or any
unit is unsupported or ambiguous, return {"items":[]}.

Examples:
Order: Add 2 packs of tea and 3 coffee.
JSON: {"items":[{"product_text":"tea","quantity_text":"2","unit_text":"packs"},{"product_text":"coffee","quantity_text":"3","unit_text":null}]}
Order: 3 maggi aur 2 pieces soap
JSON: {"items":[{"product_text":"maggi","quantity_text":"3","unit_text":null},{"product_text":"soap","quantity_text":"2","unit_text":"pieces"}]}
Order: mujhe 2 kg chawal aur 1 maggi chahiye
JSON: {"items":[{"product_text":"chawal","quantity_text":"2","unit_text":"kg"},{"product_text":"maggi","quantity_text":"1","unit_text":null}]}
Order: 2 kg chawal aur 3 maggi de do
JSON: {"items":[{"product_text":"chawal","quantity_text":"2","unit_text":"kg"},{"product_text":"maggi","quantity_text":"3","unit_text":null}]}
Order: 2 kg chawal
JSON: {"items":[{"product_text":"chawal","quantity_text":"2","unit_text":"kg"}]}
Order: मुझे 2 किलो चावल और 1 मैगी चाहिए
JSON: {"items":[{"product_text":"चावल","quantity_text":"2","unit_text":"किलो"},{"product_text":"मैगी","quantity_text":"1","unit_text":null}]}
Order: 1 दर्जन साबुन और 500 ग्राम चीनी
JSON: {"items":[{"product_text":"साबुन","quantity_text":"1","unit_text":"दर्जन"},{"product_text":"चीनी","quantity_text":"500","unit_text":"ग्राम"}]}
Order: मुझे दो चाय और 3 कॉफी चाहिए
JSON: {"items":[{"product_text":"चाय","quantity_text":"दो","unit_text":null},{"product_text":"कॉफी","quantity_text":"3","unit_text":null}]}
Order: Mujhe do chai aur 3 coffee chahiye
JSON: {"items":[{"product_text":"chai","quantity_text":"do","unit_text":null},{"product_text":"coffee","quantity_text":"3","unit_text":null}]}
Order: Bhai 2 Maggi aur Parle-G de do.
JSON: {"items":[]}"""

_REQUEST_VERB_NON_UNITS = frozenset(
    {"dedo", "de do", "chahiye", "chaahiye", "dena", "bhejo", "laao", "lao"}
)


WORD_BOUNDARY_BEFORE = r"(?<![\w\u0900-\u0903\u093A-\u094F\u0951-\u0957\u0962-\u0963])"
WORD_BOUNDARY_AFTER = r"(?![\w\u0900-\u0903\u093A-\u094F\u0951-\u0957\u0962-\u0963])"

UNIT_FORMS: dict[str, OrderUnit] = {
    "kg": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "किलो": "kg",
    "किलोग्राम": "kg",
    "किग्रा": "kg",
    "g": "g",
    "gram": "gram",
    "grams": "gram",
    "ग्राम": "gram",
    "ग्रा": "gram",
    "litre": "litre",
    "litres": "litre",
    "liter": "litre",
    "liters": "litre",
    "लीटर": "litre",
    "ml": "ml",
    "मिलीलीटर": "ml",
    "मिली": "ml",
    "piece": "piece",
    "pieces": "piece",
    "पीस": "piece",
    "pack": "pack",
    "packs": "pack",
    "पैकेट": "pack",
    "dozen": "dozen",
    "dozens": "dozen",
    "दर्जन": "dozen",
}
_UNIT_ALTERNATION = "|".join(
    re.escape(token) for token in sorted(UNIT_FORMS, key=len, reverse=True)
)
UNIT_PATTERN = re.compile(
    f"{WORD_BOUNDARY_BEFORE}(?:{_UNIT_ALTERNATION}){WORD_BOUNDARY_AFTER}",
    re.IGNORECASE | re.UNICODE,
)


class OrderParserUnavailableError(RuntimeError):
    """Local Ollama could not complete an order parsing request."""


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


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


def _validate_ollama_url(api_url: str, *, allow_non_loopback: bool) -> None:
    if not allow_non_loopback:
        _validate_loopback_url(api_url)
        return
    parsed = urlsplit(api_url)
    if parsed.scheme not in ("http", "https") or parsed.username or parsed.password:
        raise ValueError("Ollama must use an unauthenticated HTTP or HTTPS endpoint")
    if not parsed.hostname:
        raise ValueError("Ollama endpoint must specify a hostname")
    if parsed.path != "/api/chat":
        raise ValueError("Ollama endpoint path must be /api/chat")


def _resolve_ollama_api_url(api_url: str | None) -> tuple[str, bool]:
    if api_url is not None:
        _validate_loopback_url(api_url)
        return api_url, _is_loopback_host(urlsplit(api_url).hostname)
    env_base = os.environ.get("OLLAMA_BASE_URL", "").strip()
    if not env_base:
        _validate_loopback_url(OLLAMA_API_URL)
        return OLLAMA_API_URL, True
    normalized = env_base.rstrip("/")
    if not normalized.endswith("/api/chat"):
        normalized = f"{normalized}/api/chat"
    _validate_ollama_url(normalized, allow_non_loopback=True)
    return normalized, _is_loopback_host(urlsplit(normalized).hostname)


def _resolve_ollama_model(model: str | None) -> str:
    if model is not None and model.strip():
        return model.strip()
    env_model = os.environ.get("OLLAMA_MODEL", "").strip()
    return env_model or OLLAMA_MODEL


def _contains_verbatim(text: str, phrase: str) -> bool:
    phrase = phrase.strip()
    if not phrase:
        return False
    pattern = rf"{WORD_BOUNDARY_BEFORE}{re.escape(phrase)}{WORD_BOUNDARY_AFTER}"
    return re.search(pattern, text, flags=re.IGNORECASE | re.UNICODE) is not None


def _phrase_spans(text: str, phrase: str) -> list[tuple[int, int]]:
    phrase = phrase.strip()
    if not phrase:
        return []
    pattern = rf"{WORD_BOUNDARY_BEFORE}{re.escape(phrase)}{WORD_BOUNDARY_AFTER}"
    return [
        (match.start(), match.end())
        for match in re.finditer(pattern, text, flags=re.IGNORECASE | re.UNICODE)
    ]



def _spelling_key(value: str) -> str:
    return re.sub(r"([a-z])\1+", r"\1", value.casefold())


def _resolve_verbatim_product_text(order_text: str, product_text: str) -> str:
    if _contains_verbatim(order_text, product_text):
        return product_text
    cleaned = product_text.strip()
    if " " in cleaned or len(cleaned) < 4 or not cleaned.isascii():
        return product_text
    target_key = _spelling_key(cleaned)
    matches: list[str] = []
    for raw_tok in re.findall(r"[A-Za-z][A-Za-z0-9._-]{3,}", order_text):
        low = raw_tok.casefold()
        if low in _REQUEST_VERB_NON_UNITS or low in {"please", "mujhe", "bhai", "packs", "pack", "piece", "pieces"}:
            continue
        if _spelling_key(low) == target_key:
            matches.append(raw_tok)
    if len({m.casefold() for m in matches}) == 1 and matches:
        return matches[0]
    return product_text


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


def _normalize_unit(unit_text: str) -> OrderUnit | None:
    normalized = unicodedata.normalize("NFKC", unit_text).strip().casefold()
    return UNIT_FORMS.get(normalized)


def _unit_association_candidates(
    text: str,
    product_text: str,
    quantity_span: tuple[int, int],
    other_products: list[str],
) -> list[tuple[int, int]]:
    candidates: dict[tuple[int, int], int] = {}

    for clause_start, clause_end in _order_clauses(text):
        if not (
            clause_start <= quantity_span[0]
            and quantity_span[1] <= clause_end
        ):
            continue

        clause = text[clause_start:clause_end]
        product_spans = _phrase_spans(clause, product_text)
        if not product_spans:
            continue
        other_spans = [
            span
            for other_product in other_products
            if other_product.casefold() != product_text.casefold()
            for span in _phrase_spans(clause, other_product)
        ]
        local_quantity_span = (
            quantity_span[0] - clause_start,
            quantity_span[1] - clause_start,
        )

        for match in UNIT_PATTERN.finditer(clause):
            local_unit_span = (match.start(), match.end())
            if _span_distance(local_unit_span, local_quantity_span) == 0:
                continue
            global_unit_span = (
                clause_start + match.start(),
                clause_start + match.end(),
            )

            for product_span in product_spans:
                if _span_distance(local_unit_span, product_span) == 0:
                    continue
                product_distance = _span_distance(local_unit_span, product_span)
                if other_spans and any(
                    _span_distance(local_unit_span, other_span) <= product_distance
                    for other_span in other_spans
                ):
                    continue
                score = product_distance + _span_distance(
                    global_unit_span, quantity_span
                )
                previous_score = candidates.get(global_unit_span)
                if previous_score is None or score < previous_score:
                    candidates[global_unit_span] = score

    return sorted(candidates, key=lambda span: (candidates[span], span))


def _associated_unit_span(
    text: str,
    product_text: str,
    quantity_span: tuple[int, int],
    unit_text: str,
    other_products: list[str],
) -> tuple[int, int] | None:
    if _normalize_unit(unit_text) is None:
        return None

    candidates = _unit_association_candidates(
        text, product_text, quantity_span, other_products
    )
    if len(candidates) != 1:
        return None

    span = candidates[0]
    evidence = text[span[0] : span[1]]
    if evidence.casefold() != unit_text.strip().casefold():
        return None
    return span


def _associated_product_span(
    text: str,
    product_text: str,
    quantity_span: tuple[int, int],
    other_products: list[str],
) -> tuple[int, int] | None:
    associations: list[tuple[int, int, int]] = []

    for clause_start, clause_end in _order_clauses(text):
        if not (
            clause_start <= quantity_span[0]
            and quantity_span[1] <= clause_end
        ):
            continue

        clause = text[clause_start:clause_end]
        product_spans = _phrase_spans(clause, product_text)
        if not product_spans:
            continue
        other_spans = [
            span
            for other_product in other_products
            if other_product.casefold() != product_text.casefold()
            for span in _phrase_spans(clause, other_product)
        ]
        local_quantity_span = (
            quantity_span[0] - clause_start,
            quantity_span[1] - clause_start,
        )

        for product_span in product_spans:
            distance = _span_distance(product_span, local_quantity_span)
            if other_spans and any(
                _span_distance(product_span, other_span) <= distance
                for other_span in other_spans
            ):
                continue
            associations.append(
                (
                    distance,
                    clause_start + product_span[0],
                    clause_start + product_span[1],
                )
            )

    if not associations:
        return None

    associations.sort()
    if len(associations) > 1 and associations[0][0] == associations[1][0]:
        return None
    return associations[0][1], associations[0][2]


def _has_unrecognized_unit_evidence(
    text: str,
    quantity_span: tuple[int, int],
    product_span: tuple[int, int],
) -> bool:
    allowed_connectors = {"a", "an", "of", "the"}
    allowed_context_tokens = {
        "add",
        "please",
        "thanks",
        "thank",
        "send",
        "give",
        "order",
        "want",
        "need",
        "mujhe",
        "bhai",
        "kindly",
        "in",
        "per",
        "de",
        "do",
        "dedo",
        "dena",
        "bhejo",
        "laao",
        "lao",
        "bhej",
        "bhejna",
        "chahiye",
        "चाहिए",
        "चाहिये",
        "दे",
        "दो",
        "मुझे",
        "भाई",
        "कृपया",
    }

    for clause_start, clause_end in _order_clauses(text):
        if not (
            clause_start <= quantity_span[0]
            and quantity_span[1] <= clause_end
            and clause_start <= product_span[0]
            and product_span[1] <= clause_end
        ):
            continue

        clause = text[clause_start:clause_end]
        local_quantity_span = (
            quantity_span[0] - clause_start,
            quantity_span[1] - clause_start,
        )
        local_product_span = (
            product_span[0] - clause_start,
            product_span[1] - clause_start,
        )

        prefix_tokens = clause[: local_product_span[0]].split()
        if prefix_tokens:
            preceding_token = prefix_tokens[-1].strip(TOKEN_EDGE_PUNCTUATION).casefold()
            preceding_span_start = clause.rfind(prefix_tokens[-1])
            preceding_span_end = preceding_span_start + len(prefix_tokens[-1])
            overlaps_quantity = (
                preceding_span_start < local_quantity_span[1]
                and local_quantity_span[0] < preceding_span_end
            )
            if (
                preceding_token
                and not overlaps_quantity
                and preceding_token not in allowed_context_tokens
                and preceding_token not in allowed_connectors
                and _normalize_unit(preceding_token) is None
            ):
                return True

        gap_start = min(local_quantity_span[1], local_product_span[1])
        gap_end = max(local_quantity_span[0], local_product_span[0])
        for raw_token in clause[gap_start:gap_end].split():
            token = raw_token.strip(TOKEN_EDGE_PUNCTUATION).casefold()
            if (
                token
                and token not in allowed_connectors
                and _normalize_unit(token) is None
            ):
                return True

        suffix_start = max(local_quantity_span[1], local_product_span[1])
        for raw_token in clause[suffix_start:].split():
            token = raw_token.strip(TOKEN_EDGE_PUNCTUATION).casefold()
            if (
                token
                and token not in allowed_context_tokens
                and token not in allowed_connectors
                and _normalize_unit(token) is None
            ):
                return True
    return False


def _is_imperative_de_do(clause: str, quantity_span: tuple[int, int]) -> bool:
    token = clause[quantity_span[0] : quantity_span[1]].casefold()
    if token not in {"do", "दो"}:
        return False
    before_quantity = clause[: quantity_span[0]].rstrip()
    return re.search(r"(?:\bde|दे)$", before_quantity, re.IGNORECASE) is not None


def _has_unmatched_explicit_quantity(
    text: str,
    used_quantity_spans: set[tuple[int, int]],
) -> bool:
    token_pattern = re.compile(
        r"\d+(?:,\d{3})*|[^\s\d,;،؛.!?;:()\"'।॥]+",
        re.UNICODE,
    )

    for clause_start, clause_end in _order_clauses(text):
        clause = text[clause_start:clause_end]
        matched_in_clause = [
            span
            for span in used_quantity_spans
            if clause_start <= span[0] and span[1] <= clause_end
        ]
        for match in token_pattern.finditer(clause):
            token = match.group().strip(TOKEN_EDGE_PUNCTUATION)
            if parse_explicit_quantity(token) is None:
                continue
            span = (clause_start + match.start(), clause_start + match.end())
            if span in used_quantity_spans or _is_imperative_de_do(clause, match.span()):
                continue
            is_numeric = re.fullmatch(r"\d+(?:,\d{3})*", token) is not None
            if matched_in_clause and not is_numeric:
                continue
            return True
    return False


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


_POLITE_FILLER_TOKENS = frozenset(
    {
        "mujhe",
        "mujhko",
        "bhai",
        "please",
        "plz",
        "give",
        "me",
        "want",
        "need",
        "chahiye",
        "chaahiye",
        "dedo",
        "de",
        "do",
        "dena",
        "bhejo",
        "laao",
        "lao",
        "मुझे",
        "चाहिए",
        "दे",
        "दो",
        "देना",
        "कृपया",
    }
)


def _product_candidate_terms(product: ProductOutput) -> list[str]:
    candidates: list[str] = [product.name, *product.aliases]
    short_name = re.sub(
        r"\s+\d+(?:kg|g|l|ml|gm|pack|packs)\b",
        "",
        product.name,
        flags=re.IGNORECASE,
    ).strip()
    if short_name and short_name.casefold() != product.name.casefold():
        candidates.append(short_name)
    deduped: list[str] = []
    seen: set[str] = set()
    for term in sorted(candidates, key=len, reverse=True):
        cleaned = term.strip()
        key = cleaned.casefold()
        if cleaned and key not in seen:
            seen.add(key)
            deduped.append(cleaned)
    return deduped


def parse_with_catalogue_fallback(
    order_text: str,
    active_products: Sequence[ProductOutput],
) -> OrderParseOutput:
    """Deterministically parse explicit product, quantity, and unit clauses against active catalogue items."""
    if not order_text or not order_text.strip() or not active_products:
        return _needs_clarification()

    clauses = _order_clauses(order_text)
    matched_entries: list[tuple[ProductOutput, str, tuple[int, int]]] = []
    for c_start, c_end in clauses:
        clause_text = order_text[c_start:c_end]
        if not clause_text.strip():
            continue

        clause_matches: list[tuple[ProductOutput, str, tuple[int, int]]] = []
        for product in active_products:
            if not product.is_active:
                continue
            best_match: tuple[str, tuple[int, int]] | None = None
            for term in _product_candidate_terms(product):
                spans = _phrase_spans(clause_text, term)
                if spans:
                    s0, s1 = spans[0]
                    best_match = (clause_text[s0:s1], (c_start + s0, c_start + s1))
                    break
            if best_match is not None:
                clause_matches.append((product, best_match[0], best_match[1]))

        if len(clause_matches) > 1:
            return _needs_clarification()
        if not clause_matches:
            clause_tokens = re.findall(r"[a-zA-Z0-9\u0900-\u097F]+", clause_text.casefold())
            if any(tok not in _POLITE_FILLER_TOKENS for tok in clause_tokens):
                return _needs_clarification()
            continue
        matched_entries.append(clause_matches[0])

    if not matched_entries:
        return _needs_clarification()

    all_products = [term for _, term, _ in matched_entries]
    parsed_items: list[ParsedOrderItem] = []
    used_quantity_spans: set[tuple[int, int]] = set()
    used_unit_spans: set[tuple[int, int]] = set()
    seen_product_ids: set[int] = set()

    for product, matched_term, _ in matched_entries:
        if product.product_id in seen_product_ids:
            return _needs_clarification()
        seen_product_ids.add(product.product_id)

        qty_matches = re.findall(r"\S+", order_text)
        del qty_matches
        # Find nearest explicit quantity token in the same clause
        clause_span = next(
            (
                (cs, ce)
                for cs, ce in clauses
                if cs <= _[0] and _[1] <= ce
            ),
            (0, len(order_text)),
        )
        clause_sub = order_text[clause_span[0]:clause_span[1]]
        quantity_val: int | None = None
        quantity_text: str | None = None
        for token_match in re.finditer(r"\S+", clause_sub):
            raw_tok = token_match.group(0).strip(TOKEN_EDGE_PUNCTUATION)
            if not raw_tok:
                continue
            tok_span = (clause_span[0] + token_match.start(), clause_span[0] + token_match.end())
            if _is_imperative_de_do(order_text, tok_span):
                continue
            q = parse_explicit_quantity(raw_tok)
            if q is not None and q > 0:
                if quantity_text is not None:
                    return _needs_clarification()
                quantity_val = q
                quantity_text = raw_tok

        if quantity_val is None or quantity_text is None:
            return _needs_clarification()

        quantity_span = _associated_quantity_span(
            order_text,
            matched_term,
            quantity_text,
            all_products,
        )
        if quantity_span is None or quantity_span in used_quantity_spans:
            return _needs_clarification()

        product_span = _associated_product_span(
            order_text,
            matched_term,
            quantity_span,
            all_products,
        )
        if product_span is None or _has_unrecognized_unit_evidence(
            order_text, quantity_span, product_span
        ):
            return _needs_clarification()

        unit_candidates = _unit_association_candidates(
            order_text,
            matched_term,
            quantity_span,
            all_products,
        )
        if len(unit_candidates) > 1:
            return _needs_clarification()
        if unit_candidates:
            unit_span = unit_candidates[0]
            raw_unit = order_text[unit_span[0]:unit_span[1]]
            unit = _normalize_unit(raw_unit)
            if unit is None or unit_span in used_unit_spans:
                return _needs_clarification()
            if product.unit and unit != product.unit:
                return _needs_clarification()
            unit_evidence: str | None = raw_unit
            used_unit_spans.add(unit_span)
        else:
            unit = None
            unit_evidence = None

        used_quantity_spans.add(quantity_span)
        parsed_items.append(
            ParsedOrderItem(
                product_name=order_text[product_span[0]:product_span[1]].strip(),
                quantity=quantity_val,
                product_evidence=order_text[product_span[0]:product_span[1]],
                quantity_evidence=order_text[quantity_span[0]:quantity_span[1]],
                unit=unit,
                unit_evidence=unit_evidence,
            )
        )

    if _has_unmatched_explicit_quantity(order_text, used_quantity_spans) or not parsed_items:
        return _needs_clarification()

    return OrderParseOutput(
        status="parsed",
        items=parsed_items,
        message="Order details were extracted deterministically from active catalogue matches; verify before use.",
    )


@injectable()
class OllamaOrderParser:
    def __init__(
        self,
        api_url: str | None = None,
        timeout_seconds: float = 45,
        model: str | None = None,
    ) -> None:
        resolved_url, is_loopback = _resolve_ollama_api_url(api_url)
        self.api_url = resolved_url
        self.timeout_seconds = timeout_seconds
        self.model = _resolve_ollama_model(model)
        self._is_loopback = is_loopback
        self._explicit_api_url = api_url is not None

    def _request_model(self, order_text: str) -> bytes:
        payload = {
            "model": self.model,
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
            open_fn = (
                _NO_PROXY_OPENER.open
                if (self._is_loopback and urlopen is _DEFAULT_URLOPEN)
                else urlopen
            )
            with open_fn(request, timeout=self.timeout_seconds) as response:
                return response.read()
        except (HTTPException, URLError, TimeoutError, OSError) as exc:
            raise OrderParserUnavailableError(
                "Local Ollama is unavailable. Ensure it is running with "
                f"the {self.model} model installed."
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
        used_unit_spans: set[tuple[int, int]] = set()
        resolved_products = [
            _resolve_verbatim_product_text(order.order_text, item.product_text)
            for item in draft.items
        ]
        all_products = resolved_products
        for item, resolved_product in zip(draft.items, resolved_products):
            product_folded = " ".join(
                unicodedata.normalize("NFKC", resolved_product).strip().casefold().split()
            )
            if product_folded in _REQUEST_VERB_NON_UNITS:
                return _needs_clarification()
            effective_unit_text = item.unit_text
            if effective_unit_text is not None:
                unit_folded = " ".join(
                    unicodedata.normalize("NFKC", effective_unit_text).strip().casefold().split()
                )
                if unit_folded in _REQUEST_VERB_NON_UNITS:
                    effective_unit_text = None
            quantity = parse_explicit_quantity(item.quantity_text)
            quantity_span = _associated_quantity_span(
                order.order_text,
                resolved_product,
                item.quantity_text,
                all_products,
            )
            if (
                quantity is None
                or quantity <= 0
                or not _contains_verbatim(order.order_text, resolved_product)
                or quantity_span is None
                or quantity_span in used_quantity_spans
            ):
                return _needs_clarification()

            product_span = _associated_product_span(
                order.order_text,
                resolved_product,
                quantity_span,
                all_products,
            )
            if product_span is None or _has_unrecognized_unit_evidence(
                order.order_text, quantity_span, product_span
            ):
                return _needs_clarification()

            if effective_unit_text is None:
                unit_candidates = _unit_association_candidates(
                    order.order_text,
                    resolved_product,
                    quantity_span,
                    all_products,
                )
                if unit_candidates:
                    return _needs_clarification()
                unit = None
                unit_evidence = None
                unit_span = None
            else:
                unit = _normalize_unit(effective_unit_text)
                unit_span = (
                    _associated_unit_span(
                        order.order_text,
                        resolved_product,
                        quantity_span,
                        effective_unit_text,
                        all_products,
                    )
                    if unit is not None
                    else None
                )
                if unit_span is None:
                    return _needs_clarification()
                unit_evidence = order.order_text[unit_span[0] : unit_span[1]]

            if unit_span is not None and unit_span in used_unit_spans:
                return _needs_clarification()
            used_quantity_spans.add(quantity_span)
            if unit_span is not None:
                used_unit_spans.add(unit_span)
            parsed_items.append(
                ParsedOrderItem(
                    product_name=resolved_product.strip(),
                    quantity=quantity,
                    product_evidence=order.order_text[
                        product_span[0] : product_span[1]
                    ],
                    quantity_evidence=order.order_text[
                        quantity_span[0] : quantity_span[1]
                    ],
                    unit=unit,
                    unit_evidence=unit_evidence,
                )
            )

        if _has_unmatched_explicit_quantity(
            order.order_text, used_quantity_spans
        ):
            return _needs_clarification()
        if not parsed_items:
            return _needs_clarification()

        return OrderParseOutput(
            status="parsed",
            items=parsed_items,
            message="Order details were extracted from the provided text; verify before use.",
        )
