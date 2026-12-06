export interface Product {
  product_id: number
  name: string
  sku: string
  unit_price: number
  stock_quantity: number
  low_stock_threshold: number
  is_low_stock: boolean
  created_at: string
  updated_at: string
}

export interface ProductList {
  products: Product[]
  count: number
}

export interface ProductInput {
  name: string
  sku: string
  unit_price: number
  stock_quantity: number
  low_stock_threshold: number
}

export interface ProductChanges {
  product_id: number
  name?: string
  sku?: string
  unit_price?: number
  stock_quantity?: number
  low_stock_threshold?: number
}

export interface ServerInfo {
  application: string
  application_version: string
  python_version: string
  python_implementation: string
  runtime: string
  nitrostack_version: string
  status: string
}

export interface InventoryApi {
  listTools(): Promise<string[]>
  listProducts(): Promise<ProductList>
  getLowStockProducts(): Promise<ProductList>
  getProduct(productId: number): Promise<Product>
  createProduct(input: ProductInput): Promise<Product>
  updateProduct(input: ProductChanges): Promise<Product>
  deleteProduct(productId: number, confirmation: 'DELETE'): Promise<void>
  getServerInfo(): Promise<ServerInfo>
}
