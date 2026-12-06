from nitrostack import module

from apps.mcp_server.billing.payment_repository import PaymentRepository
from apps.mcp_server.billing.payment_service import PaymentSimulationService
from apps.mcp_server.billing.payment_tools import BillingTools
from apps.mcp_server.orders.order_module import OrdersModule


@module(
    name="billing",
    imports=[OrdersModule],
    controllers=[BillingTools],
    providers=[PaymentRepository, PaymentSimulationService],
    exports=[PaymentSimulationService],
)
class BillingModule:
    pass
