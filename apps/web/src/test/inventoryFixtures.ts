import type { InventoryApi, Product, ProductInput, ServerInfo } from '../types/inventory'
import { vi } from 'vitest'

export function makeProduct(
  overrides: Partial<Product> & Pick<Product, 'product_id' | 'name' | 'sku'>,
): Product {
  return {
    unit_price: 340,
    stock_quantity: 12,
    low_stock_threshold: 15,
    is_low_stock: true,
    created_at: '2026-01-15T10:00:00+00:00',
    updated_at: '2026-01-15T10:00:00+00:00',
    ...overrides,
  }
}

export const initialProducts = [
  makeProduct({
    product_id: 1,
    name: 'Darjeeling tea · 250 g',
    sku: 'TEA-250',
    unit_price: 340,
    stock_quantity: 12,
    low_stock_threshold: 15,
    is_low_stock: true,
  }),
  makeProduct({
    product_id: 2,
    name: 'Ground coffee · 500 g',
    sku: 'COF-500',
    unit_price: 520,
    stock_quantity: 46,
    low_stock_threshold: 10,
    is_low_stock: false,
  }),
]

const serverInfo: ServerInfo = {
  application: 'Vyapaar Agent',
  application_version: '0.1.0',
  python_version: '3.12.10',
  python_implementation: 'CPython',
  runtime: 'win32',
  nitrostack_version: '0.5.0',
  status: 'running',
}

export function makeInventoryApi(
  seed: Product[] = initialProducts.map((product) => ({ ...product })),
): InventoryApi {
  const products = [...seed]

  return {
    listTools: vi.fn().mockResolvedValue([
      'create_product',
      'get_product',
      'list_products',
      'update_product',
      'delete_product',
      'get_low_stock_products',
      'get_server_info',
    ]),
    listProducts: vi.fn().mockImplementation(async () => ({
      products: products.map((product) => ({ ...product })),
      count: products.length,
    })),
    getLowStockProducts: vi.fn().mockImplementation(async () => {
      const low = products.filter((product) => product.stock_quantity <= product.low_stock_threshold)
      return { products: low.map((product) => ({ ...product })), count: low.length }
    }),
    getProduct: vi.fn().mockImplementation(async (productId: number) => {
      const found = products.find((product) => product.product_id === productId)
      if (!found) throw new Error(`Product ${productId} not found`)
      return { ...found }
    }),
    createProduct: vi.fn().mockImplementation(async (input: ProductInput) => {
      const now = new Date().toISOString()
      const created = makeProduct({
        ...input,
        product_id: Math.max(0, ...products.map((product) => product.product_id)) + 1,
        is_low_stock: input.stock_quantity <= input.low_stock_threshold,
        created_at: now,
        updated_at: now,
      })
      products.push(created)
      return { ...created }
    }),
    updateProduct: vi.fn().mockImplementation(async (input) => {
      const index = products.findIndex((product) => product.product_id === input.product_id)
      if (index < 0) throw new Error(`Product ${input.product_id} not found`)
      const updated = {
        ...products[index],
        ...input,
        is_low_stock:
          (input.stock_quantity ?? products[index].stock_quantity) <=
          (input.low_stock_threshold ?? products[index].low_stock_threshold),
        updated_at: new Date().toISOString(),
      }
      products[index] = updated
      return { ...updated }
    }),
    deleteProduct: vi.fn().mockImplementation(async (productId: number) => {
      const index = products.findIndex((product) => product.product_id === productId)
      if (index < 0) throw new Error(`Product ${productId} not found`)
      products.splice(index, 1)
    }),
    getServerInfo: vi.fn().mockResolvedValue(serverInfo),
  }
}
