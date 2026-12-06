import asyncio

from nitrostack import ExecutionContext, injectable, tool
from nitrostack.core.decorators import ToolAnnotations

from apps.mcp_server.orders.order_parser import OllamaOrderParser
from apps.mcp_server.orders.order_schemas import OrderInput, OrderParseOutput


@injectable(deps=[OllamaOrderParser])
class OrderTools:
    def __init__(self, parser: OllamaOrderParser) -> None:
        self.parser = parser

    @tool(
        name="parse_customer_order",
        description=(
            "Extract explicitly stated products, quantities, and supported units "
            "from a customer order in Hindi, Hinglish, or English. Uses local Ollama only."
        ),
        input_schema=OrderInput,
        output_schema=OrderParseOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def parse_customer_order(
        self, input: OrderInput, context: ExecutionContext
    ) -> dict:
        context.logger.info("Parsing customer order with local Ollama")
        result = await asyncio.to_thread(self.parser.parse, input)
        return result.model_dump(mode="json")
