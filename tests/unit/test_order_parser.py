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
    ("order_text", "draft", "product_name", "quantity", "unit", "unit_evidence"),
    [
        (
            "Please add 2 packs of tea.",
            {
                "items": [
                    {
                        "product_text": "tea",
                        "quantity_text": "2",
                        "unit_text": "packs",
                    }
                ]
            },
            "tea",
            2,
            "pack",
            "packs",
        ),
        (
            "मुझे दो चाय चाहिए",
            {
                "items": [
                    {
                        "product_text": "चाय",
                        "quantity_text": "दो",
                        "unit_text": None,
                    }
                ]
            },
            "चाय",
            2,
            None,
            None,
        ),
        (
            "Mujhe do chai aur 3 coffee chahiye",
            {
                "items": [
                    {
                        "product_text": "chai",
                        "quantity_text": "do",
                        "unit_text": None,
                    },
                    {
                        "product_text": "coffee",
                        "quantity_text": "3",
                        "unit_text": None,
                    },
                ]
            },
            "chai",
            2,
            None,
            None,
        ),
    ],
)
def test_parses_explicit_english_hindi_and_hinglish_items(
    monkeypatch, order_text, draft, product_name, quantity, unit, unit_evidence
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
    assert result.items[0].unit == unit
    assert result.items[0].unit_evidence == unit_evidence
    assert requests[0]["url"] == OLLAMA_API_URL
    request_body = requests[0]["body"]
    assert request_body["model"] == OLLAMA_MODEL
    assert request_body["stream"] is False
    assert request_body["options"] == {"temperature": 0}
    assert request_body["format"]["additionalProperties"] is False


def test_parses_t01_unit_and_does_not_invent_missing_unit(monkeypatch) -> None:
    order_text = "2 kg chawal aur 1 Maggi"
    draft = {
        "items": [
            {"product_text": "chawal", "quantity_text": "2", "unit_text": "kg"},
            {"product_text": "Maggi", "quantity_text": "1", "unit_text": None},
        ]
    }
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "parsed"
    assert [item.model_dump(mode="json") for item in result.items] == [
        {
            "product_name": "chawal",
            "quantity": 2,
            "product_evidence": "chawal",
            "quantity_evidence": "2",
            "unit": "kg",
            "unit_evidence": "kg",
        },
        {
            "product_name": "Maggi",
            "quantity": 1,
            "product_evidence": "Maggi",
            "quantity_evidence": "1",
            "unit": None,
            "unit_evidence": None,
        },
    ]


def test_accepts_a_valid_unitless_product(monkeypatch) -> None:
    draft = {
        "items": [
            {"product_text": "eggs", "quantity_text": "2", "unit_text": None}
        ]
    }
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(OrderInput(order_text="Add 2 eggs."))

    assert result.status == "parsed"
    assert result.items[0].product_name == "eggs"
    assert result.items[0].unit is None
    assert result.items[0].unit_evidence is None


def test_rejects_unsupported_unit_after_product_when_model_omits_it(
    monkeypatch,
) -> None:
    draft = {
        "items": [
            {"product_text": "eggs", "quantity_text": "2", "unit_text": None}
        ]
    }
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(
        OrderInput(order_text="Add 2 eggs dozen.")
    )

    assert result.status == "needs_clarification"
    assert result.items == []


def test_rejects_model_omission_of_explicit_multi_product_clause(monkeypatch) -> None:
    draft = {
        "items": [
            {"product_text": "tea", "quantity_text": "2", "unit_text": None}
        ]
    }
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(
        OrderInput(order_text="Add 2 tea and 3 coffee.")
    )

    assert result.status == "needs_clarification"
    assert result.items == []


def test_accepts_all_items_in_unitless_multi_product_order(monkeypatch) -> None:
    draft = {
        "items": [
            {"product_text": "tea", "quantity_text": "2", "unit_text": None},
            {"product_text": "coffee", "quantity_text": "3", "unit_text": None},
        ]
    }
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(
        OrderInput(order_text="Add 2 tea and 3 coffee.")
    )

    assert result.status == "parsed"
    assert [(item.product_name, item.quantity) for item in result.items] == [
        ("tea", 2),
        ("coffee", 3),
    ]
    assert all(item.unit is None for item in result.items)


def test_rejects_omitted_hindi_quantity_clause(monkeypatch) -> None:
    draft = {
        "items": [
            {"product_text": "chai", "quantity_text": "do", "unit_text": None}
        ]
    }
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(
        OrderInput(order_text="Mujhe do chai aur teen coffee chahiye.")
    )

    assert result.status == "needs_clarification"
    assert result.items == []


@pytest.mark.parametrize(
    ("order_text", "draft", "unit", "unit_evidence"),
    [
        (
            "Add 2 kg rice.",
            {
                "items": [
                    {
                        "product_text": "rice",
                        "quantity_text": "2",
                        "unit_text": "kg",
                    }
                ]
            },
            "kg",
            "kg",
        ),
        (
            "Add 2 rice kg.",
            {
                "items": [
                    {
                        "product_text": "rice",
                        "quantity_text": "2",
                        "unit_text": "kg",
                    }
                ]
            },
            "kg",
            "kg",
        ),
        (
            "मुझे 2 kg चावल चाहिए",
            {
                "items": [
                    {
                        "product_text": "चावल",
                        "quantity_text": "2",
                        "unit_text": "kg",
                    }
                ]
            },
            "kg",
            "kg",
        ),
        (
            "Bhai 1 pack Maggi de do",
            {
                "items": [
                    {
                        "product_text": "Maggi",
                        "quantity_text": "1",
                        "unit_text": "pack",
                    }
                ]
            },
            "pack",
            "pack",
        ),
        (
            "Add 3 pieces of soap.",
            {
                "items": [
                    {
                        "product_text": "soap",
                        "quantity_text": "3",
                        "unit_text": "pieces",
                    }
                ]
            },
            "piece",
            "pieces",
        ),
    ],
)
def test_parses_only_frozen_units_in_english_hindi_and_hinglish(
    monkeypatch, order_text, draft, unit, unit_evidence
) -> None:
    install_model_response(monkeypatch, json.dumps(draft, ensure_ascii=False))

    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "parsed"
    assert result.items[0].unit == unit
    assert result.items[0].unit_evidence == unit_evidence
    assert result.items[0].unit_evidence in order_text


def test_preserves_exact_product_quantity_and_unit_evidence(monkeypatch) -> None:
    order_text = "Add 2 KG Tea."
    draft = {
        "items": [
            {"product_text": "tea", "quantity_text": "2", "unit_text": "KG"}
        ]
    }
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "parsed"
    item = result.items[0]
    assert item.product_evidence == "Tea"
    assert item.quantity_evidence == "2"
    assert item.unit == "kg"
    assert item.unit_evidence == "KG"


@pytest.mark.parametrize(
    ("order_text", "draft"),
    [
        (
            "Please send two items.",
            {
                "items": [
                    {
                        "product_text": "tea",
                        "quantity_text": "two",
                        "unit_text": None,
                    }
                ]
            },
        ),
        (
            "Please send tea.",
            {
                "items": [
                    {
                        "product_text": "tea",
                        "quantity_text": "two",
                        "unit_text": None,
                    }
                ]
            },
        ),
        (
            "Please send 2 tea.",
            {
                "items": [
                    {
                        "product_text": "tea",
                        "quantity_text": "a couple",
                        "unit_text": None,
                    }
                ]
            },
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
                    {
                        "product_text": "Maggi",
                        "quantity_text": "2",
                        "unit_text": None,
                    },
                    {
                        "product_text": "Parle-G",
                        "quantity_text": "do",
                        "unit_text": None,
                    },
                ]
            },
        ),
        (
            "भाई 2 मैगी और पारले-जी दे दो",
            {
                "items": [
                    {
                        "product_text": "मैगी",
                        "quantity_text": "2",
                        "unit_text": None,
                    },
                    {
                        "product_text": "पारले-जी",
                        "quantity_text": "दो",
                        "unit_text": None,
                    },
                ]
            },
        ),
        (
            "Please add 2 tea and coffee.",
            {
                "items": [
                    {"product_text": "tea", "quantity_text": "2", "unit_text": None},
                    {
                        "product_text": "coffee",
                        "quantity_text": "2",
                        "unit_text": None,
                    },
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
    ("order_text", "draft"),
    [
        (
            "Add 2 crates eggs.",
            {
                "items": [
                    {
                        "product_text": "eggs",
                        "quantity_text": "2",
                        "unit_text": "crates",
                    }
                ]
            },
        ),
        (
            "Add 2 oz almonds.",
            {
                "items": [
                    {
                        "product_text": "almonds",
                        "quantity_text": "2",
                        "unit_text": "oz",
                    }
                ]
            },
        ),
        (
            "Add 2 kg g rice.",
            {
                "items": [
                    {
                        "product_text": "rice",
                        "quantity_text": "2",
                        "unit_text": "kg",
                    }
                ]
            },
        ),
        (
            "Add 2 dozen eggs.",
            {
                "items": [
                    {
                        "product_text": "eggs",
                        "quantity_text": "2",
                        "unit_text": None,
                    }
                ]
            },
        ),
    ],
)
def test_rejects_unsupported_or_ambiguous_units(monkeypatch, order_text, draft) -> None:
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "needs_clarification"
    assert result.items == []


@pytest.mark.parametrize(
    ("order_text", "draft"),
    [
        (
            "Add 2 tea.",
            {
                "items": [
                    {
                        "product_text": "tea",
                        "quantity_text": "2",
                        "unit_text": "pack",
                    }
                ]
            },
        ),
        (
            "Add 2 kg rice.",
            {
                "items": [
                    {
                        "product_text": "rice",
                        "quantity_text": "2",
                        "unit_text": None,
                    }
                ]
            },
        ),
        (
            "Add 2 kg rice.",
            {
                "items": [
                    {
                        "product_text": "rice",
                        "quantity_text": "2000",
                        "unit_text": "g",
                    }
                ]
            },
        ),
        (
            "Add 2 kg rice and 1 pack soap.",
            {
                "items": [
                    {
                        "product_text": "rice",
                        "quantity_text": "2",
                        "unit_text": "pack",
                    },
                    {
                        "product_text": "soap",
                        "quantity_text": "1",
                        "unit_text": "kg",
                    },
                ]
            },
        ),
    ],
)
def test_rejects_invented_missing_converted_or_misassociated_units(
    monkeypatch, order_text, draft
) -> None:
    install_model_response(monkeypatch, json.dumps(draft))

    result = OllamaOrderParser().parse(OrderInput(order_text=order_text))

    assert result.status == "needs_clarification"
    assert result.items == []


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        '{"items":[{"product_text":"tea","quantity_text":"2","unit_text":null,"quantity":2}]}',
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
                "unit": None,
                "unit_evidence": None,
            }],
            message="clarify",
        )


def test_parser_accepts_dedo_suffix_and_recovers_verbatim_spelling_variant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_model_response(
        monkeypatch,
        json.dumps(
            {
                "items": [
                    {
                        "product_text": "Maggi",
                        "quantity_text": "2",
                        "unit_text": "de do",
                    }
                ]
            }
        ),
    )
    parsed = OllamaOrderParser().parse(OrderInput(order_text="2 maagi dedo"))
    assert parsed.status == "parsed"
    assert len(parsed.items) == 1
    assert parsed.items[0].product_name == "maagi"
    assert parsed.items[0].quantity == 2
    assert parsed.items[0].unit is None


def test_parser_rejects_request_verb_as_product_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_model_response(
        monkeypatch,
        json.dumps(
            {
                "items": [
                    {
                        "product_text": "dedo",
                        "quantity_text": "2",
                        "unit_text": None,
                    }
                ]
            }
        ),
    )
    parsed = OllamaOrderParser().parse(OrderInput(order_text="2 unknownproduct dedo"))
    assert parsed.status == "needs_clarification"
    assert parsed.items == []
