from datetime import datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    unit_price: float = Field(
        strict=True, ge=0, allow_inf_nan=False, description="Price per unit"
    )
    stock_quantity: int = Field(strict=True, ge=0, description="Available stock quantity")
    low_stock_threshold: int = Field(
        default=0, strict=True, ge=0, description="Alert when stock is at or below this value"
    )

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
    def validate_unit_price_precision(cls, value: float) -> float:
        return _validate_price_precision(value)


class ProductLookupInput(InventoryInput):
    product_id: int = Field(strict=True, gt=0, description="Product ID")


class DeleteProductInput(ProductLookupInput):
    confirmation: Literal["DELETE"] = Field(
        description="Required confirmation before permanently deleting the product"
    )


class ProductListInput(InventoryInput):
    pass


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
    stock_quantity: int | None = Field(default=None, strict=True, ge=0)
    low_stock_threshold: int | None = Field(default=None, strict=True, ge=0)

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
        return self


class ProductOutput(BaseModel):
    product_id: int
    name: str
    sku: str
    unit_price: float
    stock_quantity: int
    low_stock_threshold: int
    is_low_stock: bool
    created_at: datetime
    updated_at: datetime


class ProductListOutput(BaseModel):
    products: list[ProductOutput]
    count: int


class DeleteProductOutput(BaseModel):
    deleted: bool
    product_id: int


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
