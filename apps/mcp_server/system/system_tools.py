import platform
import sys
from importlib.metadata import version

from nitrostack import ExecutionContext, injectable, tool
from nitrostack.core.decorators import ToolAnnotations
from pydantic import BaseModel, Field

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.system.agent_trace_repository import AgentTraceRepository
from apps.mcp_server.system.agent_trace_service import AgentTraceService
from apps.mcp_server.system.auth_repository import AuthRepository
from apps.mcp_server.system.auth_service import AuthService


class ServerInfoInput(BaseModel):
    pass


class AgentRunLookupInput(BaseModel):
    run_id: str = Field(min_length=4, max_length=128)


@injectable(deps=[AuthService, AgentTraceService])
class SystemTools:
    def __init__(
        self,
        auth: AuthService | None = None,
        trace_service: AgentTraceService | None = None,
    ) -> None:
        self._auth = auth
        self._trace_service = trace_service

    def _get_auth(self) -> AuthService:
        if self._auth is None:
            self._auth = AuthService(AuthRepository(ProductRepository()))
        return self._auth

    def _get_trace_service(self) -> AgentTraceService:
        if self._trace_service is None:
            self._trace_service = AgentTraceService(
                AgentTraceRepository(ProductRepository())
            )
        return self._trace_service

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

    @tool(
        name="get_agent_run",
        description="Return persisted agent run and ordered execution steps for a run ID (owner-authorized).",
        input_schema=AgentRunLookupInput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def get_agent_run(
        self, input: AgentRunLookupInput, context: ExecutionContext
    ) -> dict:
        self._get_auth().authorize_mcp_owner(context)
        run = self._get_trace_service().get_run(input.run_id.strip())
        if run is None:
            raise ValueError(f"Agent run {input.run_id} not found")
        return run
