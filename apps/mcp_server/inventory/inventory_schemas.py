import unicodedata
from datetime import datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from apps.mcp_server.system.migrations import price_to_paise

CanonicalUnit = Literal["kg", "gram", "litre", "ml", "piece", "pack", "dozen"]

UNIT_ALIASES: dict[str, CanonicalUnit] = {
    "kg": "kg",
    "kilo": "kg",
    "kilos": "kg",
    "kilogram": "kg",
    "kilograms": "kg",
    "kgs": "kg",
    "किलो": "kg",
    "किग्रा": "kg",
    "gram": "gram",
    "grams": "gram",
    "g": "gram",
    "gm": "gram",
    "gms": "gram",
    "ग्राम": "gram",
    "litre": "litre",
    "litres": "litre",
    "liter": "litre",
    "liters": "litre",
    "l": "litre",
    "ltr": "litre",
    "ltrs": "litre",
    "लीटर": "litre",
    "ml": "ml",
    "millilitre": "ml",
    "millilitres": "ml",
    "milliliter": "ml",
    "milliliters": "ml",
    "मिली": "ml",
    "piece": "piece",
    "pieces": "piece",
    "pc": "piece",
    "pcs": "piece",
    "unit": "piece",
    "units": "piece",
    "पीस": "piece",
    "नग": "piece",
    "pack": "pack",
    "packs": "pack",
    "packet": "pack",
    "packets": "pack",
    "pkt": "pack",
    "pkts": "pack",
    "पैकेट": "pack",
    "dozen": "dozen",
    "dozens": "dozen",
    "dz": "dozen",
    "दर्जन": "dozen",
}


def normalize_unit(value: object) -> CanonicalUnit:
    if not isinstance(value, str):
        raise ValueError("unit must be one of: kg, gram, litre, ml, piece, pack, dozen")
    key = " ".join(unicodedata.normalize("NFKC", value).strip().casefold().split())
    canonical = UNIT_ALIASES.get(key)
    if canonical is None:
        raise ValueError("unit must be one of: kg, gram, litre, ml, piece, pack, dozen")
    return canonical


def are_units_compatible(requested_unit: str | None, product_unit: str) -> bool:
    if requested_unit is None:
        return True
    try:
        return normalize_unit(requested_unit) == normalize_unit(product_unit)
    except ValueError:
        return False


def normalize_category(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("category must be a string")
    cleaned = " ".join(unicodedata.normalize("NFKC", value).strip().split())
    if not cleaned:
        raise ValueError("category must not be blank")
    if len(cleaned) > 60:
        raise ValueError("category must be at most 60 characters")
    if "<" in cleaned or ">" in cleaned or any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("category must not contain HTML tags or control characters")
    return cleaned


def normalize_aliases(value: object) -> list[str]:
    if not isinstance(value, list):
        raise ValueError("aliases must be a list of strings")
    if len(value) > 50:
        raise ValueError("at most 50 aliases are allowed per product")
    result: list[str] = []
    seen: set[str] = set()
    for raw in value:
        if not isinstance(raw, str):
            raise ValueError("each alias must be a string")
        cleaned = " ".join(unicodedata.normalize("NFKC", raw).strip().split())
        if not cleaned:
            continue
        if len(cleaned) > 100:
            raise ValueError("each alias must be at most 100 characters")
        if "<" in cleaned or ">" in cleaned or any(ord(ch) < 32 for ch in cleaned):
            raise ValueError("aliases must not contain HTML tags or control characters")
        folded = cleaned.casefold()
        if folded not in seen:
            seen.add(folded)
            result.append(cleaned)
    return result


def _validate_price_precision(value: float) -> float:
    if Decimal(str(value)).as_tuple().exponent < -2:
        raise ValueError("unit_price must have at most two decimal places")
    return value


class InventoryInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProductCreateInput(InventoryInput):
    name: str = Field(min_length=1, max_length=200, description="Product name")
    sku: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$",
        description="Unique product SKU",
    )
    unit_price: float | None = Field(
        default=None, strict=True, ge=0, allow_inf_nan=False, description="Price per unit"
    )
    price_paise: int | None = Field(
        default=None, strict=True, ge=0, description="Authoritative unit price in integer paise"
    )
    stock_quantity: int = Field(strict=True, ge=0, description="Available stock quantity")
    low_stock_threshold: int = Field(
        default=0, strict=True, ge=0, description="Alert when stock is at or below this value"
    )
    unit: CanonicalUnit = Field(
        default="piece",
        description="Canonical inventory unit (kg, gram, litre, ml, piece, pack, dozen)",
    )
    category: str = Field(
        default="general",
        description="Product category (defaults to general)",
    )
    aliases: list[str] = Field(
        default_factory=list,
        description="Alternative names in English, Hindi, or Hinglish",
    )
    is_active: bool = Field(
        default=True,
        strict=True,
        description="Whether the product is active and available for new orders",
    )

    @field_validator("unit", mode="before")
    @classmethod
    def validate_unit(cls, value: object) -> CanonicalUnit:
        return normalize_unit("piece" if value is None else value)

    @field_validator("category", mode="before")
    @classmethod
    def validate_category(cls, value: object) -> str:
        return "general" if value is None else normalize_category(value)

    @field_validator("aliases")
    @classmethod
    def validate_aliases(cls, value: list[str]) -> list[str]:
        return normalize_aliases(value)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("name must not be blank")
        return normalized

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str) -> str:
        return value.strip().upper()

    @field_validator("unit_price")
    @classmethod
    def validate_unit_price_precision(cls, value: float | None) -> float | None:
        return _validate_price_precision(value) if value is not None else None

    @model_validator(mode="after")
    def validate_price_fields(self) -> Self:
        if self.unit_price is None and self.price_paise is None:
            raise ValueError("either unit_price or price_paise must be provided")
        if self.unit_price is not None and self.price_paise is not None:
            if price_to_paise(self.unit_price) != self.price_paise:
                raise ValueError("unit_price and price_paise do not match")
        return self


class ProductLookupInput(InventoryInput):
    product_id: int = Field(strict=True, gt=0, description="Product ID")


class DeleteProductInput(ProductLookupInput):
    confirmation: Literal["DELETE"] = Field(
        description="Required confirmation before permanently deleting the product"
    )


class ProductListInput(InventoryInput):
    category: str | None = Field(default=None, description="Optional category filter")

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str | None) -> str | None:
        return normalize_category(value) if value is not None else None


class ProductUpdateInput(ProductLookupInput):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    sku: str | None = Field(
        default=None,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$",
    )
    unit_price: float | None = Field(
        default=None, strict=True, ge=0, allow_inf_nan=False
    )
    price_paise: int | None = Field(default=None, strict=True, ge=0)
    stock_quantity: int | None = Field(default=None, strict=True, ge=0)
    low_stock_threshold: int | None = Field(default=None, strict=True, ge=0)
    unit: CanonicalUnit | None = Field(default=None)
    category: str | None = Field(default=None)
    aliases: list[str] | None = Field(default=None)
    is_active: bool | None = Field(default=None, strict=True)

    @field_validator("unit", mode="before")
    @classmethod
    def validate_unit(cls, value: object) -> CanonicalUnit | None:
        return normalize_unit(value) if value is not None else None

    @field_validator("category")
    @classmethod
    def validate_category(cls, value: str | None) -> str | None:
        return normalize_category(value) if value is not None else None

    @field_validator("aliases")
    @classmethod
    def validate_aliases(cls, value: list[str] | None) -> list[str] | None:
        return normalize_aliases(value) if value is not None else None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("name must not be blank")
        return normalized

    @field_validator("sku")
    @classmethod
    def normalize_sku(cls, value: str | None) -> str | None:
        return value.strip().upper() if value is not None else None

    @field_validator("unit_price")
    @classmethod
    def validate_unit_price_precision(cls, value: float | None) -> float | None:
        return _validate_price_precision(value) if value is not None else None

    @model_validator(mode="after")
    def require_updates(self) -> Self:
        changed_fields = self.model_fields_set - {"product_id"}
        if not changed_fields:
            raise ValueError("at least one product field must be provided")
        if any(getattr(self, field) is None for field in changed_fields):
            raise ValueError("product fields cannot be null")
        if self.unit_price is not None and self.price_paise is not None:
            if price_to_paise(self.unit_price) != self.price_paise:
                raise ValueError("unit_price and price_paise do not match")
        return self


class ProductOutput(BaseModel):
    product_id: int
    name: str
    sku: str
    unit_price: float
    price_paise: int
    unit: CanonicalUnit = "piece"
    category: str = "general"
    aliases: list[str] = Field(default_factory=list)
    stock_quantity: int
    low_stock_threshold: int
    is_low_stock: bool
    is_active: bool = True
    created_at: datetime
    updated_at: datetime


class ProductListOutput(BaseModel):
    products: list[ProductOutput]
    count: int


class DeleteProductOutput(BaseModel):
    deleted: bool
    product_id: int
    deactivated: bool = False


class SearchItemInput(InventoryInput):
    query: str = Field(min_length=1, max_length=200, description="Name, SKU, or alias query")
    include_inactive: bool = Field(default=False, strict=True)

    @field_validator("query")
    @classmethod
    def normalize_query(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("query must not be blank")
        return cleaned


class SearchItemOutput(BaseModel):
    query: str
    products: list[ProductOutput]
    count: int


class CheckStockInput(InventoryInput):
    product_id: int | None = Field(default=None, strict=True, gt=0)
    sku: str | None = Field(default=None, min_length=1, max_length=64)
    query: str | None = Field(default=None, min_length=1, max_length=200)
    requested_quantity: int | None = Field(default=None, strict=True, gt=0)
    requested_unit: str | None = Field(default=None, min_length=1, max_length=32)

    @model_validator(mode="after")
    def require_identifier(self) -> Self:
        if self.product_id is None and not (self.sku and self.sku.strip()) and not (self.query and self.query.strip()):
            raise ValueError("one of product_id, sku, or query must be provided")
        return self


class CheckStockOutput(BaseModel):
    product_id: int
    name: str
    sku: str
    unit: CanonicalUnit
    stock_quantity: int
    reserved_quantity: int
    available_quantity: int
    low_stock_threshold: int
    is_low_stock: bool
    is_active: bool
    unit_compatible: bool
    sufficient_stock: bool
    message: str


class ConfirmStockDeductionInput(InventoryInput):
    order_id: int = Field(strict=True, gt=0, description="Order ID to finalize")
    payment_id: int = Field(strict=True, gt=0, description="Simulated payment ID")


class StockMovementOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    movement_id: int = Field(strict=True, gt=0)
    product_id: int = Field(strict=True, gt=0)
    quantity_deducted: int = Field(strict=True, gt=0)
    remaining_stock: int = Field(strict=True, ge=0)


class ConfirmStockDeductionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: int = Field(strict=True, gt=0)
    payment_id: int = Field(strict=True, gt=0)
    order_status: Literal["paid"]
    payment_status: Literal["PAID_SIMULATED"]
    movements: list[StockMovementOutput]
    finalized_at: str
