import asyncio

from nitrostack import ExecutionContext, injectable, tool
from nitrostack.core.decorators import ToolAnnotations

from apps.mcp_server.billing.payment_schemas import (
    CreateSimulatedPaymentInput,
    MarkPaymentInput,
    PaymentSessionOutput,
)
from apps.mcp_server.billing.payment_service import PaymentSimulationService

@injectable(deps=[PaymentSimulationService])
class BillingTools:
    def __init__(self, payments: PaymentSimulationService) -> None:
        self.payments = payments

    @tool(
        name="create_simulated_upi_payment",
        description=(
            "Create an internal payment simulation session for a confirmed order. "
            "The amount is read from SQLite; this tool does not contact UPI or move money. "
            "Requires a UUID idempotency key."
        ),
        input_schema=CreateSimulatedPaymentInput,
        output_schema=PaymentSessionOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def create_simulated_upi_payment(
        self, input: CreateSimulatedPaymentInput, context: ExecutionContext
    ) -> dict:
        context.logger.info(f"Creating payment simulation for order {input.order_id}")
        result = await asyncio.to_thread(
            lambda: self.payments.create_session(
                order_id=input.order_id,
                idempotency_key=input.idempotency_key,
                actor_type="mcp",
                actor_id="billing_tools",
            )
        )
        return result.model_dump(mode="json")

    @tool(
        name="mark_payment_paid",
        description=(
            "Mark a payment PAID_SIMULATED only in authorized demo mode and with its "
            "single-use simulation action token. Does not change order or stock state."
        ),
        input_schema=MarkPaymentInput,
        output_schema=PaymentSessionOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=False,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def mark_payment_paid(
        self, input: MarkPaymentInput, context: ExecutionContext
    ) -> dict:
        context.logger.info(f"Recording simulated payment success {input.payment_id}")
        result = await asyncio.to_thread(
            lambda: self.payments.complete_session(
                payment_id=input.payment_id,
                action="success",
                simulation_action_token=input.simulation_action_token,
                actor_type="mcp",
                actor_id="billing_tools",
            )
        )
        return result.model_dump(mode="json")

    @tool(
        name="mark_payment_failed",
        description=(
            "Mark a payment PAYMENT_FAILED only in authorized demo mode and with its "
            "single-use simulation action token. Does not change order or stock state."
        ),
        input_schema=MarkPaymentInput,
        output_schema=PaymentSessionOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=False,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def mark_payment_failed(
        self, input: MarkPaymentInput, context: ExecutionContext
    ) -> dict:
        context.logger.info(f"Recording simulated payment failure {input.payment_id}")
        result = await asyncio.to_thread(
            lambda: self.payments.complete_session(
                payment_id=input.payment_id,
                action="failure",
                simulation_action_token=input.simulation_action_token,
                actor_type="mcp",
                actor_id="billing_tools",
            )
        )
        return result.model_dump(mode="json")
