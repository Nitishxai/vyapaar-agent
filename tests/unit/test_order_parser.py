import json
from urllib.error import URLError

import pytest
from pydantic import ValidationError

from apps.mcp_server.orders.order_parser import (
    OLLAMA_MODEL,
    OLLAMA_API_URL,
    OllamaOrderParser,
    OrderParserUnavailableError,
)
from apps.mcp_server.orders.order_schemas import OrderInput, OrderParseOutput


class FakeResponse:
    def __init__(self, value: bytes) -> None:
        self.value = value

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        _ = _args
        return None

    def read(self) -> bytes:
        return self.value


def install_model_response(monkeypatch, content: str) -> list[dict[str, object]]:
    requests: list[dict[str, object]] = []

    def fake_urlopen(request, timeout: float) -> FakeResponse:
        requests.append(
            {
                "url": request.full_url,
                "body": json.loads(request.data),
                "timeout": timeout,
            }
        )
        return FakeResponse(
            json.dumps({"message": {"content": content}}, ensure_ascii=False).encode(
                "utf-8"
            )
        )

    monkeypatch.setattr("apps.mcp_server.orders.order_parser.urlopen", fake_urlopen)
    return requests


@pytest.mark.parametrize(
    ("order_text", "draft", "product_name", "quantity"),
    [
        (
            "Please add 2 packs of tea.",
            {"items": [{"product_text": "tea", "quantity_text": "2"}]},
            "tea",
            2,
        ),
        (
            "मुझे दो चाय चाहिए",
            {"items": [{"product_text": "चाय", "quantity_text": "दो"}]},
            "चाय",
            2,
        ),
        (
            "Mujhe do chai aur 3 coffee chahiye",
            {
                "items": [
                    {"product_text": "chai", "quantity_text": "do"},
                    {"product_text": "coffee", "quantity_text": "3"},
                ]
            },
            "chai",
            2,
        ),
    ],
)
def test_parses_explicit_english_hindi_and_hinglish_items(
    monkeypatch, order_text, draft, product_name, quantity
) -> None:
    requests = install_model_response(
        monkeypatch, json.dumps(draft, ensure_ascii=False)
    )
    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "parsed"
    assert result.items[0].product_name == product_name
    assert result.items[0].quantity == quantity
    assert result.items[0].product_evidence in order_text
    assert result.items[0].quantity_evidence in order_text
    assert requests[0]["url"] == OLLAMA_API_URL
    request_body = requests[0]["body"]
    assert request_body["model"] == OLLAMA_MODEL
    assert request_body["stream"] is False
    assert request_body["options"] == {"temperature": 0}
    assert request_body["format"]["additionalProperties"] is False


@pytest.mark.parametrize(
    ("order_text", "draft"),
    [
        (
            "Please send two items.",
            {"items": [{"product_text": "tea", "quantity_text": "two"}]},
        ),
        (
            "Please send tea.",
            {"items": [{"product_text": "tea", "quantity_text": "two"}]},
        ),
        (
            "Please send 2 tea.",
            {"items": [{"product_text": "tea", "quantity_text": "a couple"}]},
        ),
        ("Please send 2 tea.", {"items": []}),
    ],
)
def test_does_not_emit_invented_or_ambiguous_order_details(
    monkeypatch, order_text, draft
) -> None:
    install_model_response(monkeypatch, json.dumps(draft))
    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "needs_clarification"
    assert result.items == []


@pytest.mark.parametrize(
    ("order_text", "draft"),
    [
        (
            "Bhai 2 Maggi aur Parle-G de do.",
            {
                "items": [
                    {"product_text": "Maggi", "quantity_text": "2"},
                    {"product_text": "Parle-G", "quantity_text": "do"},
                ]
            },
        ),
        (
            "भाई 2 मैगी और पारले-जी दे दो",
            {
                "items": [
                    {"product_text": "मैगी", "quantity_text": "2"},
                    {"product_text": "पारले-जी", "quantity_text": "दो"},
                ]
            },
        ),
        (
            "Please add 2 tea and coffee.",
            {
                "items": [
                    {"product_text": "tea", "quantity_text": "2"},
                    {"product_text": "coffee", "quantity_text": "2"},
                ]
            },
        ),
    ],
)
def test_does_not_treat_imperative_or_previous_clause_quantity_as_explicit(
    monkeypatch, order_text, draft
) -> None:
    install_model_response(monkeypatch, json.dumps(draft, ensure_ascii=False))

    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "needs_clarification"
    assert result.items == []


def test_keeps_numeric_quantity_associated_with_nearest_product() -> None:
    from apps.mcp_server.orders.order_parser import _associated_quantity_span

    order_text = "Add 2 tea and 3 coffee."
    tea_quantity = _associated_quantity_span(order_text, "tea", "2", ["coffee"])
    coffee_quantity = _associated_quantity_span(order_text, "coffee", "3", ["tea"])

    assert tea_quantity == (4, 5)
    assert coffee_quantity == (14, 15)


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"items":[{"product_text":"tea","quantity_text":"2","quantity":2}]}',
    ],
)
def test_malformed_model_responses_return_safe_clarification(
    monkeypatch, content
) -> None:
    install_model_response(monkeypatch, content)

    result = OllamaOrderParser().parse(OrderInput(order_text="Add 2 tea."))

    assert result.status == "needs_clarification"
    assert result.items == []
    assert "couldn't safely verify" in result.message


def test_non_utf8_model_response_returns_safe_clarification(monkeypatch) -> None:
    def invalid_response(*args: object, **kwargs: object) -> FakeResponse:
        _ = args, kwargs
        return FakeResponse(b"\xff")

    monkeypatch.setattr(
        "apps.mcp_server.orders.order_parser.urlopen",
        invalid_response,
    )

    result = OllamaOrderParser().parse(OrderInput(order_text="Add 2 tea."))

    assert result.status == "needs_clarification"
    assert result.items == []


def test_ollama_transport_errors_are_explicit(monkeypatch) -> None:
    def unavailable(*args: object, **kwargs: object) -> None:
        _ = args, kwargs
        raise URLError("connection refused")

    monkeypatch.setattr("apps.mcp_server.orders.order_parser.urlopen", unavailable)

    with pytest.raises(OrderParserUnavailableError, match="Local Ollama is unavailable"):
        OllamaOrderParser().parse(OrderInput(order_text="Add 2 tea."))


def test_parser_rejects_non_loopback_endpoints() -> None:
    with pytest.raises(ValueError, match="loopback"):
        OllamaOrderParser(api_url="http://example.com:11434/api/chat")


def test_order_schemas_reject_blank_text_and_partial_output() -> None:
    with pytest.raises(ValidationError):
        OrderInput(order_text="   ")
    with pytest.raises(ValidationError):
        OrderParseOutput(
            status="needs_clarification",
            items=[{
                "product_name": "tea",
                "quantity": 2,
                "product_evidence": "tea",
                "quantity_evidence": "2",
            }],
            message="clarify",
        )
