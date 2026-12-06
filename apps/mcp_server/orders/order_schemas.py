import re
from typing import Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

OrderUnit = Literal["kg", "g", "litre", "ml", "piece", "pack"]


class OrderInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_text: str = Field(
        min_length=3,
        max_length=4000,
        description="Customer order text in English, Hindi, or Hinglish",
    )

    @field_validator("order_text")
    @classmethod
    def normalize_order_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("order_text must not be blank")
        return normalized


class OrderItemDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_text: str = Field(
        min_length=1,
        max_length=200,
        description="Verbatim product phrase copied from the customer's text",
    )
    quantity_text: str = Field(
        min_length=1,
        max_length=40,
        description=(
            "Verbatim quantity word or number in the same order clause as the product"
        ),
    )
    unit_text: str | None = Field(
        max_length=32,
        description=(
            "Verbatim explicitly stated unit, or null when the customer stated none"
        ),
    )


class OrderDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[OrderItemDraft] = Field(max_length=100)


class ParsedOrderItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_name: str = Field(min_length=1, max_length=200)
    quantity: int = Field(strict=True, gt=0)
    product_evidence: str = Field(min_length=1, max_length=200)
    quantity_evidence: str = Field(min_length=1, max_length=40)
    unit: OrderUnit | None
    unit_evidence: str | None = Field(max_length=32)

    @model_validator(mode="after")
    def require_unit_evidence_consistency(self) -> Self:
        if (self.unit is None) != (self.unit_evidence is None):
            raise ValueError("unit and unit_evidence must both be present or null")
        return self


class OrderParseOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["parsed", "needs_clarification"]
    items: list[ParsedOrderItem] = Field(max_length=100)
    message: str = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def require_items_for_parsed_orders(self) -> Self:
        if self.status == "parsed" and not self.items:
            raise ValueError("parsed orders must contain at least one item")
        if self.status == "needs_clarification" and self.items:
            raise ValueError("uncertain orders must not return partial items")
        return self


OrderStatus = Literal["draft", "confirmed", "paid", "cancelled"]
UnresolvedProductReason = Literal["unknown", "ambiguous"]


class CreateOrderDraftInput(OrderInput):
    idempotency_key: UUID


class OrderIdInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: int = Field(strict=True, gt=0)


class ConfirmOrderInput(OrderIdInput):
    confirmation: Literal["CONFIRM"]
    idempotency_key: UUID


class ReleaseOrderReservationInput(OrderIdInput):
    confirmation: Literal["RELEASE"]
    idempotency_key: UUID


class SimulatePaymentSuccessInput(OrderIdInput):
    idempotency_key: UUID


class OrderItemOutput(BaseModel):
    product_id: int
    product_name: str
    unit: OrderUnit | None
    quantity: int
    unit_price_paise: int
    line_total_paise: int


class OrderOutput(BaseModel):
    order_id: int
    status: OrderStatus
    total_paise: int
    items: list[OrderItemOutput]
    created_at: str
    updated_at: str


class UnresolvedProductOutput(BaseModel):
    product_name: str
    reason: UnresolvedProductReason


class OrderDraftResult(BaseModel):
    status: Literal["draft", "needs_clarification"]
    order: OrderOutput | None
    unresolved_items: list[UnresolvedProductOutput]
    message: str
    replayed: bool = False

    @model_validator(mode="after")
    def require_order_for_draft_only(self) -> Self:
        if (self.status == "draft") != (self.order is not None):
            raise ValueError("draft results require an order; clarification results do not")
        if self.status == "needs_clarification" and not self.message.strip():
            raise ValueError("clarification results require a message")
        return self


class OrderActionOutput(BaseModel):
    order: OrderOutput
    replayed: bool


QUANTITY_WORDS: dict[str, int] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "शून्य": 0,
    "एक": 1,
    "दो": 2,
    "तीन": 3,
    "चार": 4,
    "पांच": 5,
    "पाँच": 5,
    "छह": 6,
    "छः": 6,
    "सात": 7,
    "आठ": 8,
    "नौ": 9,
    "दस": 10,
    "ग्यारह": 11,
    "बारह": 12,
    "तेरह": 13,
    "चौदह": 14,
    "पंद्रह": 15,
    "पन्द्रह": 15,
    "सोलह": 16,
    "सत्रह": 17,
    "अठारह": 18,
    "उन्नीस": 19,
    "बीस": 20,
    "ek": 1,
    "do": 2,
    "teen": 3,
    "char": 4,
    "chaar": 4,
    "panch": 5,
    "paanch": 5,
    "cheh": 6,
    "chhe": 6,
    "saat": 7,
    "aath": 8,
    "nau": 9,
    "nao": 9,
    "das": 10,
    "gyarah": 11,
    "gyaarah": 11,
    "barah": 12,
    "baara": 12,
    "terah": 13,
    "chaudah": 14,
    "pandrah": 15,
    "pandra": 15,
    "solah": 16,
    "satrah": 17,
    "atharah": 18,
    "unnis": 19,
    "bees": 20,
}


def parse_explicit_quantity(quantity_text: str) -> int | None:
    normalized = quantity_text.strip().casefold()
    if re.fullmatch(r"\d+(?:,\d{3})*", normalized):
        return int(normalized.replace(",", ""))
    return QUANTITY_WORDS.get(normalized)
