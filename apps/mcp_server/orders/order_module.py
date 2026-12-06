from nitrostack import module

from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_tools import OrderTools


@module(
    name="orders",
    controllers=[OrderTools],
    providers=[OllamaOrderParser],
    exports=[],
)
class OrdersModule:
    pass
