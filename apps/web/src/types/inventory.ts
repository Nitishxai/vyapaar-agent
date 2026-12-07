export type CanonicalUnit = 'kg' | 'gram' | 'litre' | 'ml' | 'piece' | 'pack' | 'dozen'

export interface Product {
  product_id: number
  name: string
  sku: string
  unit_price: number
  unit?: CanonicalUnit
  category?: string
  aliases?: string[]
  stock_quantity: number
  low_stock_threshold: number
  is_low_stock: boolean
  is_active?: boolean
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
  unit?: CanonicalUnit
  category?: string
  aliases?: string[]
  stock_quantity: number
  low_stock_threshold: number
  is_active?: boolean
}

export interface ProductChanges {
  product_id: number
  name?: string
  sku?: string
  unit_price?: number
  unit?: CanonicalUnit
  category?: string
  aliases?: string[]
  stock_quantity?: number
  low_stock_threshold?: number
  is_active?: boolean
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
  searchItems?(query: string, includeInactive?: boolean): Promise<ProductList>
  getServerInfo(): Promise<ServerInfo>
}
