from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class InvoiceRequestInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_id: int = Field(strict=True, gt=0)
    simulated_reference: str = Field(min_length=8, max_length=64)
    payment_idempotency_key: UUID


class InvoiceLineItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: int = Field(strict=True, gt=0)
    product_name: str
    unit: str | None
    quantity: int = Field(strict=True, gt=0)
    unit_price_paise: int = Field(strict=True, ge=0)
    line_total_paise: int = Field(strict=True, ge=0)


class InvoiceMetadataOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_id: int = Field(strict=True, gt=0)
    invoice_number: str
    order_id: int = Field(strict=True, gt=0)
    payment_id: int = Field(strict=True, gt=0)
    subtotal_paise: int = Field(strict=True, ge=0)
    tax_paise: int = Field(strict=True, ge=0)
    total_paise: int = Field(strict=True, ge=0)
    shop_name: str
    customer_name: str
    payment_status: Literal["PAID_SIMULATED"]
    payment_reference: str
    created_at: str
    invoice_access_token: str | None = None
    token_expires_at: str | None = None


class InvoiceRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invoice_id: int = Field(strict=True, gt=0)
    invoice_number: str
    order_id: int = Field(strict=True, gt=0)
    payment_id: int = Field(strict=True, gt=0)
    subtotal_paise: int = Field(strict=True, ge=0)
    tax_paise: int = Field(strict=True, ge=0)
    total_paise: int = Field(strict=True, ge=0)
    shop_name: str
    shop_details: str
    customer_name: str
    customer_details: str
    payment_status: Literal["PAID_SIMULATED"]
    payment_reference: str
    created_at: str
    items: list[InvoiceLineItem]
