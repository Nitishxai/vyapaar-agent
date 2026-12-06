from nitrostack import module

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_tools import InventoryTools


@module(
    name="inventory",
    controllers=[InventoryTools],
    providers=[ProductRepository],
    exports=[ProductRepository],
)
class InventoryModule:
    pass
