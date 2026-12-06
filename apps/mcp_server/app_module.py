from nitrostack import module

from apps.mcp_server.billing.billing_module import BillingModule
from apps.mcp_server.inventory.inventory_module import InventoryModule
from apps.mcp_server.orders.order_module import OrdersModule
from apps.mcp_server.system.system_module import SystemModule


@module(
    name="vyapaar",
    imports=[SystemModule, InventoryModule, OrdersModule, BillingModule],
    providers=[],
    exports=[],
)
class AppModule:
    pass
