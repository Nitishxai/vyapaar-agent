import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import App from '../App'
import { initialProducts, makeInventoryApi } from './inventoryFixtures'

describe('Inventory dashboard', () => {
  it('loads live summary, product rows, and low-stock status', async () => {
    const api = makeInventoryApi()
    render(<App api={api} />)

    expect(await screen.findByText('Darjeeling tea · 250 g')).toBeInTheDocument()
    expect(screen.getByText('Ground coffee · 500 g')).toBeInTheDocument()
    expect(screen.getAllByText('Low stock', { selector: 'span' })).toHaveLength(2)
    expect(screen.getByText('In stock', { selector: 'span' })).toBeInTheDocument()
    expect(screen.getByText('58')).toBeInTheDocument()
    expect(api.getServerInfo).toHaveBeenCalledOnce()
    expect(api.listProducts).toHaveBeenCalledOnce()
    expect(api.getLowStockProducts).toHaveBeenCalledOnce()
  })

  it('searches by product name or SKU and filters low-stock results', async () => {
    const user = userEvent.setup()
    render(<App api={makeInventoryApi()} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.type(screen.getByRole('searchbox', { name: 'Search product name or SKU' }), 'cof-500')
    expect(screen.getByText('Ground coffee · 500 g')).toBeInTheDocument()
    expect(screen.queryByText('Darjeeling tea · 250 g')).not.toBeInTheDocument()

    await user.clear(screen.getByRole('searchbox', { name: 'Search product name or SKU' }))
    await user.click(screen.getByRole('button', { name: 'Filter to low-stock products' }))
    expect(screen.getByText('Darjeeling tea · 250 g')).toBeInTheDocument()
    expect(screen.queryByText('Ground coffee · 500 g')).not.toBeInTheDocument()
  })

  it('creates a product with numeric quantities and updates the dashboard', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'Add product' }))
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    await user.type(within(dialog).getByLabelText('Product name'), 'Jaggery powder · 1 kg')
    await user.type(within(dialog).getByLabelText(/^SKU/), 'jag-1k')
    await user.type(within(dialog).getByLabelText('Unit price (₹)'), '180')
    await user.type(within(dialog).getByLabelText('Stock quantity'), '4')
    await user.clear(within(dialog).getByLabelText(/^Low-stock alert at/))
    await user.type(within(dialog).getByLabelText(/^Low-stock alert at/), '5')
    await user.click(within(dialog).getByRole('button', { name: 'Add product' }))

    const createdRow = await screen.findByRole('row', { name: /Jaggery powder · 1 kg/ })
    expect(within(createdRow).getByText('Jaggery powder · 1 kg')).toBeInTheDocument()
    expect(api.createProduct).toHaveBeenCalledWith({
      name: 'Jaggery powder · 1 kg',
      sku: 'JAG-1K',
      unit_price: 180,
      stock_quantity: 4,
      low_stock_threshold: 5,
    })
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('added to inventory')
  })

  it('loads product details and updates stock through the edit form', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    render(<App api={api} />)
    await user.click(await screen.findByRole('button', { name: 'View Darjeeling tea · 250 g' }))

    const details = await screen.findByRole('dialog', { name: 'Darjeeling tea · 250 g' })
    expect(within(details).getByText('TEA-250')).toBeInTheDocument()
    expect(api.getProduct).toHaveBeenCalledWith(1)

    await user.click(within(details).getByRole('button', { name: 'Edit product' }))
    const edit = screen.getByRole('dialog', { name: 'Edit product' })
    const stockField = within(edit).getByLabelText('Stock quantity')
    await user.clear(stockField)
    await user.type(stockField, '18')
    await user.click(within(edit).getByRole('button', { name: 'Save changes' }))

    await waitFor(() => expect(api.updateProduct).toHaveBeenCalledWith({
      product_id: 1,
      name: 'Darjeeling tea · 250 g',
      sku: 'TEA-250',
      unit_price: 340,
      stock_quantity: 18,
      low_stock_threshold: 15,
    }))
    expect(await screen.findByText('18', { selector: 'td' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('updated')
  })

  it('requires the exact DELETE confirmation before calling the delete tool', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'Delete Darjeeling tea · 250 g' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete this product?' })
    const deleteButton = within(dialog).getByRole('button', { name: 'Delete product' })
    expect(deleteButton).toBeDisabled()

    await user.type(within(dialog).getByLabelText(/Type DELETE to confirm/), 'delete')
    expect(deleteButton).toBeDisabled()
    expect(api.deleteProduct).not.toHaveBeenCalled()

    await user.clear(within(dialog).getByLabelText(/Type DELETE to confirm/))
    await user.type(within(dialog).getByLabelText(/Type DELETE to confirm/), 'DELETE')
    expect(deleteButton).toBeEnabled()
    await user.click(deleteButton)

    await waitFor(() => expect(api.deleteProduct).toHaveBeenCalledWith(1, 'DELETE'))
    expect(await screen.findByText('1 of 1 products')).toBeInTheDocument()
    expect(screen.queryByText('Darjeeling tea · 250 g')).not.toBeInTheDocument()
  })

  it('surfaces connection failures and offers a retry', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    vi.mocked(api.listProducts)
      .mockRejectedValueOnce(new Error('Cannot reach local MCP server.'))
      .mockResolvedValueOnce({ products: initialProducts, count: 2 })

    render(<App api={api} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach local MCP server.')
    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Darjeeling tea · 250 g')).toBeInTheDocument()
    expect(api.listProducts).toHaveBeenCalledTimes(2)
  })
})
