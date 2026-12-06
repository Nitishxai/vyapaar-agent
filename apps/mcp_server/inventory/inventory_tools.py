from nitrostack import ExecutionContext, injectable, tool
from nitrostack.core.decorators import ToolAnnotations

from apps.mcp_server.inventory.inventory_repository import ProductRepository
from apps.mcp_server.inventory.inventory_schemas import (
    DeleteProductInput,
    DeleteProductOutput,
    ProductCreateInput,
    ProductListInput,
    ProductListOutput,
    ProductLookupInput,
    ProductOutput,
    ProductUpdateInput,
)


@injectable(deps=[ProductRepository])
class InventoryTools:
    def __init__(self, products: ProductRepository) -> None:
        self.products = products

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
        context.logger.info(f"Creating inventory product with SKU {input.sku}")
        return self.products.create(input).model_dump(mode="json")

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
        product = self.products.get(input.product_id)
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
        products = self.products.list_products()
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
        products = self.products.list_products(low_stock_only=True)
        return ProductListOutput(
            products=products, count=len(products)
        ).model_dump(mode="json")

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
        product = self.products.update(input)
        if product is None:
            raise ValueError(f"Product {input.product_id} not found")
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
        if not self.products.delete(input.product_id):
            raise ValueError(f"Product {input.product_id} not found")
        return DeleteProductOutput(
            deleted=True, product_id=input.product_id
        ).model_dump(mode="json")
