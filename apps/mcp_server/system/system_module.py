from nitrostack import module
from apps.mcp_server.system.system_tools import SystemTools


@module(
    name="system",
    controllers=[SystemTools],
    providers=[],
    exports=[],
)
class SystemModule:
    pass
