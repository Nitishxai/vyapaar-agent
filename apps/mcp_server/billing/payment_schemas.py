from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

PaymentStatus = Literal["PENDING", "PAID_SIMULATED", "PAYMENT_FAILED", "EXPIRED"]
PaymentAction = Literal["success", "failure"]


class CreateSimulatedPaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: int = Field(strict=True, gt=0)
    idempotency_key: UUID


class PaymentIdInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    payment_id: int = Field(strict=True, gt=0)


class MarkPaymentInput(PaymentIdInput):
    simulation_action_token: str = Field(min_length=32, max_length=128)


class CompleteSimulatedPaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: int = Field(strict=True, gt=0)
    action: PaymentAction
    simulation_action_token: str = Field(min_length=32, max_length=128)


class PaymentSessionOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: int = Field(strict=True, gt=0)
    order_id: int = Field(strict=True, gt=0)
    amount_paise: int = Field(strict=True, ge=0, le=9_007_199_254_740_991)
    status: PaymentStatus
    simulated_reference: str
    created_at: str
    expires_at: str
    decided_at: str | None
    demo_mode_active: bool
    simulation_action_token: str | None
