from nitrostack import module

from apps.mcp_server.inventory.inventory_module import InventoryModule
from apps.mcp_server.orders.order_repository import OrderRepository
from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_service import OrderService
from apps.mcp_server.orders.order_tools import OrderTools


@module(
    name="orders",
    imports=[InventoryModule],
    controllers=[OrderTools],
    providers=[OllamaOrderParser, OrderRepository, OrderService],
    exports=[OrderRepository],
)
class OrdersModule:
    pass
