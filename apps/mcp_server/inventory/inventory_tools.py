import asyncio
import logging
import sqlite3
from collections.abc import Callable
from typing import TypeVar

from nitrostack import ExecutionContext, injectable, tool
from nitrostack.core.decorators import ToolAnnotations

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import (
    CheckStockInput,
    CheckStockOutput,
    ConfirmStockDeductionInput,
    ConfirmStockDeductionOutput,
    DeleteProductInput,
    DeleteProductOutput,
    ProductCreateInput,
    ProductListInput,
    ProductListOutput,
    ProductLookupInput,
    ProductOutput,
    ProductUpdateInput,
    SearchItemInput,
    SearchItemOutput,
)
from apps.mcp_server.inventory.stock_finalization_service import (
    StockFinalizationService,
)
from apps.mcp_server.system.agent_trace_service import AgentTraceService
from apps.mcp_server.system.auth_service import AuthService

logger = logging.getLogger(__name__)
Result = TypeVar("Result")


def _run_database_operation(operation: Callable[[], Result]) -> Result:
    try:
        return operation()
    except sqlite3.Error as error:
        logger.exception("Inventory database operation failed")
        raise RuntimeError(
            "The inventory database operation failed. Check local database access and retry."
        ) from error


@injectable(deps=[ProductRepository, StockFinalizationService, AuthService, AgentTraceService])
class InventoryTools:
    def __init__(
        self,
        products: ProductRepository,
        finalization: StockFinalizationService,
        auth: AuthService,
        trace_service: AgentTraceService | None = None,
    ) -> None:
        self.products = products
        self.finalization = finalization
        self.auth = auth
        self._trace_service = trace_service

    def _trace(self) -> AgentTraceService:
        if self._trace_service is None:
            self._trace_service = AgentTraceService.resolve_for_db(
                self.products.database_path
            )
        return self._trace_service

    @tool(
        name="create_product",
        description="Create a product with a unique SKU and non-negative stock quantity.",
        input_schema=ProductCreateInput,
        output_schema=ProductOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=False,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def create_product(
        self, input: ProductCreateInput, context: ExecutionContext
    ) -> dict:
        self.auth.authorize_mcp_owner(context)
        context.logger.info(f"Creating inventory product with SKU {input.sku}")
        trace = self._trace()
        with trace.trace_run(
            trigger_source="mcp_tool",
            operation_name="create_product",
            actor_type="mcp",
            actor_id="inventory_tools",
            correlation_id=getattr(context, "request_id", None),
        ):
            with trace.trace_step(
                step_name="persist_product",
                component="inventory",
            ) as step_summary:
                product = _run_database_operation(lambda: self.products.create(input))
                step_summary["product_id"] = product.product_id
            trace.emit_business_event(
                event_type="inventory.updated",
                entity_type="product",
                entity_id=product.product_id,
                payload={"product_id": product.product_id, "action": "created", "stock_quantity": product.stock_quantity},
            )
        return product.model_dump(mode="json")

    @tool(
        name="get_product",
        description="Get one product by its product ID.",
        input_schema=ProductLookupInput,
        output_schema=ProductOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def get_product(self, input: ProductLookupInput, context: ExecutionContext) -> dict:
        product = _run_database_operation(lambda: self.products.get(input.product_id))
        if product is None:
            raise ValueError(f"Product {input.product_id} not found")
        return product.model_dump(mode="json")

    @tool(
        name="list_products",
        description="List all inventory products.",
        input_schema=ProductListInput,
        output_schema=ProductListOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def list_products(self, input: ProductListInput, context: ExecutionContext) -> dict:
        products = _run_database_operation(
            self.products.list_products
            if input.category is None
            else (lambda: self.products.list_products(category=input.category))
        )
        return ProductListOutput(
            products=products, count=len(products)
        ).model_dump(mode="json")

    @tool(
        name="get_low_stock_products",
        description="List products whose stock quantity is at or below their low-stock threshold.",
        input_schema=ProductListInput,
        output_schema=ProductListOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def get_low_stock_products(
        self, input: ProductListInput, context: ExecutionContext
    ) -> dict:
        products = _run_database_operation(
            lambda: self.products.list_products(low_stock_only=True)
        )
        return ProductListOutput(
            products=products, count=len(products)
        ).model_dump(mode="json")

    @tool(
        name="search_item",
        description="Search inventory products by name, SKU, or Hindi/English/Hinglish aliases.",
        input_schema=SearchItemInput,
        output_schema=SearchItemOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def search_item(
        self, input: SearchItemInput, context: ExecutionContext
    ) -> dict:
        products = _run_database_operation(
            lambda: self.products.search_products(
                input.query, include_inactive=input.include_inactive
            )
        )
        return SearchItemOutput(
            query=input.query, products=products, count=len(products)
        ).model_dump(mode="json")

    @tool(
        name="check_stock",
        description="Check current stock, unit compatibility, and low-stock status for a product.",
        input_schema=CheckStockInput,
        output_schema=CheckStockOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=True,
            read_only_hint=True,
            open_world_hint=False,
        ),
    )
    async def check_stock(
        self, input: CheckStockInput, context: ExecutionContext
    ) -> dict:
        result = _run_database_operation(lambda: self.products.check_stock(input))
        return result.model_dump(mode="json")

    @tool(
        name="update_product",
        description="Update product details or stock; stock and threshold must remain non-negative.",
        input_schema=ProductUpdateInput,
        output_schema=ProductOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=False,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def update_product(
        self, input: ProductUpdateInput, context: ExecutionContext
    ) -> dict:
        self.auth.authorize_mcp_owner(context)
        trace = self._trace()
        with trace.trace_run(
            trigger_source="mcp_tool",
            operation_name="update_product",
            actor_type="mcp",
            actor_id="inventory_tools",
            correlation_id=getattr(context, "request_id", None),
            metadata={"product_id": input.product_id},
        ):
            with trace.trace_step(
                step_name="update_product",
                component="inventory",
                summary={"product_id": input.product_id},
            ):
                product = _run_database_operation(lambda: self.products.update(input))
                if product is None:
                    raise ValueError(f"Product {input.product_id} not found")
            trace.emit_business_event(
                event_type="inventory.updated",
                entity_type="product",
                entity_id=product.product_id,
                payload={"product_id": product.product_id, "action": "updated", "stock_quantity": product.stock_quantity},
            )
        return product.model_dump(mode="json")

    @tool(
        name="delete_product",
        description="Permanently delete a product by its product ID.",
        input_schema=DeleteProductInput,
        output_schema=DeleteProductOutput,
        annotations=ToolAnnotations(
            destructive_hint=True,
            idempotent_hint=False,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def delete_product(
        self, input: DeleteProductInput, context: ExecutionContext
    ) -> dict:
        self.auth.authorize_mcp_owner(context)
        trace = self._trace()
        with trace.trace_run(
            trigger_source="mcp_tool",
            operation_name="delete_product",
            actor_type="mcp",
            actor_id="inventory_tools",
            correlation_id=getattr(context, "request_id", None),
            metadata={"product_id": input.product_id},
        ):
            with trace.trace_step(
                step_name="delete_product",
                component="inventory",
                summary={"product_id": input.product_id},
            ):
                found, deactivated = _run_database_operation(
                    lambda: self.products.delete_or_deactivate(input.product_id)
                )
                if not found:
                    raise ValueError(f"Product {input.product_id} not found")
            trace.emit_business_event(
                event_type="inventory.updated",
                entity_type="product",
                entity_id=input.product_id,
                payload={"product_id": input.product_id, "action": "deactivated" if deactivated else "deleted"},
            )
        return DeleteProductOutput(
            deleted=True, product_id=input.product_id, deactivated=deactivated
        ).model_dump(mode="json")

    @tool(
        name="confirm_stock_deduction",
        description=(
            "Atomically finalize stock deduction for a confirmed order with a "
            "PAID_SIMULATED payment. Deducts reserved stock, records stock movement, "
            "consumes reservations, and transitions the order to paid."
        ),
        input_schema=ConfirmStockDeductionInput,
        output_schema=ConfirmStockDeductionOutput,
        annotations=ToolAnnotations(
            destructive_hint=False,
            idempotent_hint=False,
            read_only_hint=False,
            open_world_hint=False,
        ),
    )
    async def confirm_stock_deduction(
        self, input: ConfirmStockDeductionInput, context: ExecutionContext
    ) -> dict:
        context.logger.info(
            f"Finalizing stock deduction for order {input.order_id} "
            f"and payment {input.payment_id}"
        )
        def _run() -> object:
            with self._trace().trace_run(
                trigger_source="mcp_tool",
                operation_name="confirm_stock_deduction",
                actor_type="mcp",
                actor_id="inventory_tools",
                correlation_id=getattr(context, "request_id", None),
                metadata={"order_id": input.order_id, "payment_id": input.payment_id},
            ):
                return self.finalization.confirm_stock_deduction(
                    order_id=input.order_id,
                    payment_id=input.payment_id,
                    actor_type="mcp",
                    actor_id="inventory_tools",
                )

        result = await asyncio.to_thread(_run)
        return result.model_dump(mode="json")
