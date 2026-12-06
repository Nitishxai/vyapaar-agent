import platform
import sys
from importlib.metadata import version

from nitrostack import injectable, tool
from nitrostack.core.decorators import ToolAnnotations
from pydantic import BaseModel


class ServerInfoInput(BaseModel):
    pass


@injectable()
class SystemTools:

    @tool(
        name="get_server_info",
        description="Return actual Vyapaar Agent server and runtime information.",
        input_schema=ServerInfoInput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def get_server_info(self, input: ServerInfoInput, context) -> dict:
        result = {
            "application": "Vyapaar Agent",
            "application_version": "0.1.0",
            "python_version": platform.python_version(),
            "python_implementation": platform.python_implementation(),
            "runtime": sys.platform,
            "nitrostack_version": version("nitrostack"),
            "status": "running",
        }

        context.logger.info("Server information requested")
        return result
