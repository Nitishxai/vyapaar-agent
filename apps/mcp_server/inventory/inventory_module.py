from nitrostack import module

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_tools import InventoryTools
from apps.mcp_server.inventory.stock_finalization_repository import (
    StockFinalizationRepository,
)
from apps.mcp_server.inventory.stock_finalization_service import (
    StockFinalizationService,
)
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import AuthService


@module(
    name="inventory",
    controllers=[InventoryTools],
    providers=[
        ProductRepository,
        StockFinalizationRepository,
        StockFinalizationService,
        AuthRepository,
        AuthService,
    ],
    exports=[ProductRepository, StockFinalizationService, AuthService],
)
class InventoryModule:
    pass
