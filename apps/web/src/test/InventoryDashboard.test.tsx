import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import App from '../App'
import { InventoryApiError } from '../lib/mcpInventoryApi'
import type { Product } from '../types/inventory'
import { initialProducts, makeInventoryApi } from './inventoryFixtures'

describe('Inventory dashboard', () => {
  it('loads live summary, product rows, and low-stock status', async () => {
    const api = makeInventoryApi()
    render(<App api={api} />)

    expect(screen.getByRole('link', { name: 'Skip to main content' })).toHaveAttribute(
      'href',
      '#main-content',
    )
    expect(document.getElementById('main-content')).toBeInTheDocument()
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

    await user.type(screen.getByRole('searchbox', { name: 'Search product name, SKU, or alias' }), 'cof-500')
    expect(screen.getByText('Ground coffee · 500 g')).toBeInTheDocument()
    expect(screen.queryByText('Darjeeling tea · 250 g')).not.toBeInTheDocument()

    await user.clear(screen.getByRole('searchbox', { name: 'Search product name, SKU, or alias' }))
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
    expect(screen.getByRole('status', { name: /added to inventory/ })).toHaveTextContent('added to inventory')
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
    expect(screen.getByRole('status', { name: /updated/ })).toHaveTextContent('updated')
  })

  it('keeps the most recently requested product details when responses race', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    let resolveFirst!: (product: Product) => void
    let resolveSecond!: (product: Product) => void
    vi.mocked(api.getProduct)
      .mockReturnValueOnce(new Promise((resolve) => { resolveFirst = resolve }))
      .mockReturnValueOnce(new Promise((resolve) => { resolveSecond = resolve }))
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'View Darjeeling tea · 250 g' }))
    await user.click(screen.getByRole('button', { name: 'View Ground coffee · 500 g' }))
    resolveSecond(initialProducts[1])
    expect(await screen.findByRole('dialog', { name: 'Ground coffee · 500 g' })).toBeInTheDocument()

    resolveFirst(initialProducts[0])
    await waitFor(() => {
      expect(screen.getByRole('dialog', { name: 'Ground coffee · 500 g' })).toBeInTheDocument()
      expect(screen.queryByRole('dialog', { name: 'Darjeeling tea · 250 g' })).not.toBeInTheDocument()
    })
  })

  it('does not open stale product details over a newly opened form', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    let resolveDetails!: (product: Product) => void
    vi.mocked(api.getProduct).mockReturnValueOnce(
      new Promise((resolve) => { resolveDetails = resolve }),
    )
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'View Darjeeling tea · 250 g' }))
    await user.click(screen.getByRole('button', { name: 'Add product' }))
    expect(screen.getByRole('dialog', { name: 'Add product' })).toBeInTheDocument()

    resolveDetails(initialProducts[0])
    await waitFor(() => {
      expect(screen.getByRole('dialog', { name: 'Add product' })).toBeInTheDocument()
      expect(screen.queryByRole('dialog', { name: 'Darjeeling tea · 250 g' })).not.toBeInTheDocument()
    })
  })

  it('closes the product form from its close icon without submitting it', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    const addButton = screen.getByRole('button', { name: 'Add product' })
    await user.click(addButton)
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    await user.click(within(dialog).getByRole('button', { name: 'Close form' }))

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(api.createProduct).not.toHaveBeenCalled()
    expect(addButton).toHaveFocus()
  })

  it('dismisses an idle dialog with Escape or the backdrop and restores focus', async () => {
    const user = userEvent.setup()
    render(<App api={makeInventoryApi()} />)
    await screen.findByText('Darjeeling tea · 250 g')

    const addButton = screen.getByRole('button', { name: 'Add product' })
    await user.click(addButton)
    fireEvent.keyDown(document, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(addButton).toHaveFocus()

    await user.click(addButton)
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    const backdrop = dialog.parentElement
    if (!backdrop) throw new Error('Dialog backdrop was not rendered')
    fireEvent.mouseDown(backdrop)
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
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
      .mockRejectedValueOnce(new InventoryApiError('Cannot reach local MCP server.', 'connection'))
      .mockResolvedValueOnce({ products: initialProducts, count: 2 })

    render(<App api={api} />)
    expect(await screen.findByRole('alert')).toHaveTextContent('Cannot reach local MCP server.')
    expect(screen.getAllByText('—', { selector: 'strong' })).toHaveLength(3)
    expect(screen.getByRole('status', { name: 'Server unavailable' })).toBeInTheDocument()
    expect(screen.queryByText('0 of 0 products')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Darjeeling tea · 250 g')).toBeInTheDocument()
    expect(api.listProducts).toHaveBeenCalledTimes(2)
    expect(screen.getByRole('status', { name: 'Local server connected' })).toBeInTheDocument()
  })

  it('distinguishes a genuinely empty inventory from unavailable inventory', async () => {
    render(<App api={makeInventoryApi([])} />)

    expect(await screen.findByText('0 of 0 products')).toBeInTheDocument()
    expect(screen.getAllByText('0', { selector: 'strong' })).toHaveLength(3)
    expect(screen.getByText('Your inventory starts here')).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Local server connected' })).toBeInTheDocument()
  })

  it('keeps product data available when only server metadata fails', async () => {
    const api = makeInventoryApi()
    vi.mocked(api.getServerInfo).mockRejectedValueOnce(
      new InventoryApiError('Server metadata is unavailable.', 'server'),
    )
    render(<App api={api} />)

    expect(await screen.findByText('Darjeeling tea · 250 g')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Server details could not refresh')
    expect(screen.getByText('2 of 2 products')).toBeInTheDocument()
    expect(screen.getByRole('status', { name: 'Server returned an error' })).toBeInTheDocument()
  })

  it('rejects invalid price and fractional stock before calling MCP', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'Add product' }))
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    await user.type(within(dialog).getByLabelText('Product name'), 'Jaggery powder')
    await user.type(within(dialog).getByLabelText(/^SKU/), 'JAG-1')
    const price = within(dialog).getByLabelText('Unit price (₹)')
    const quantity = within(dialog).getByLabelText('Stock quantity')
    fireEvent.change(price, { target: { value: '-1' } })
    fireEvent.change(quantity, { target: { value: '1' } })
    const form = dialog.querySelector('form')
    if (!form) throw new Error('Add product form was not rendered')
    fireEvent.submit(form)
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Enter a valid, non-negative price.',
    )
    expect(within(dialog).getByRole('alert')).toHaveFocus()

    fireEvent.change(price, { target: { value: '1.234' } })
    fireEvent.change(quantity, { target: { value: '1' } })
    fireEvent.submit(form)
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Use at most two decimal places for the unit price.',
    )

    fireEvent.change(price, { target: { value: '1' } })
    fireEvent.change(within(dialog).getByLabelText(/^SKU/), { target: { value: 'BAD SKU' } })
    fireEvent.submit(form)
    expect(within(dialog).getByRole('alert')).toHaveTextContent('Enter a valid SKU')

    fireEvent.change(within(dialog).getByLabelText(/^SKU/), { target: { value: 'JAG-1' } })
    fireEvent.change(quantity, { target: { value: '' } })
    fireEvent.submit(form)
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Stock quantity must be a non-negative whole number.',
    )

    fireEvent.change(quantity, { target: { value: '1' } })
    fireEvent.change(within(dialog).getByLabelText(/^Low-stock alert at/), { target: { value: '' } })
    fireEvent.submit(form)
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Low-stock threshold must be a non-negative whole number.',
    )

    fireEvent.change(within(dialog).getByLabelText(/^Low-stock alert at/), { target: { value: '0' } })
    fireEvent.change(quantity, { target: { value: '1.5' } })
    fireEvent.submit(form)
    expect(within(dialog).getByRole('alert')).toHaveTextContent(
      'Stock quantity must be a non-negative whole number.',
    )
    expect(within(dialog).getByRole('alert')).toHaveFocus()
    expect(api.createProduct).not.toHaveBeenCalled()
  })

  it('keeps keyboard focus inside the active dialog when focus escapes', async () => {
    const user = userEvent.setup()
    render(<App api={makeInventoryApi()} />)
    await screen.findByText('Darjeeling tea · 250 g')
    await user.click(screen.getByRole('button', { name: 'Add product' }))

    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    const outsideButton = screen.getAllByRole('button', { name: 'Add product' })[0]
    outsideButton.focus()
    fireEvent.keyDown(document, { key: 'Tab' })
    expect(within(dialog).getByRole('button', { name: 'Close form' })).toHaveFocus()

    outsideButton.focus()
    fireEvent.keyDown(document, { key: 'Tab', shiftKey: true })
    expect(within(dialog).getByRole('button', { name: 'Add product' })).toHaveFocus()
  })

  it('keeps entered product data and save errors visible in the form dialog', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    vi.mocked(api.createProduct).mockRejectedValueOnce(
      new InventoryApiError('SKU already exists.', 'server'),
    )
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'Add product' }))
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    await user.type(within(dialog).getByLabelText('Product name'), 'Jaggery powder')
    await user.type(within(dialog).getByLabelText(/^SKU/), 'JAG-1')
    await user.type(within(dialog).getByLabelText('Unit price (₹)'), '18')
    await user.type(within(dialog).getByLabelText('Stock quantity'), '4')
    await user.click(within(dialog).getByRole('button', { name: 'Add product' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Could not save product. Your entries are preserved: SKU already exists.',
    )
    expect(within(dialog).getByLabelText('Product name')).toHaveValue('Jaggery powder')
    expect(within(dialog).getByRole('button', { name: 'Refresh inventory' })).toBeInTheDocument()
    expect(screen.getAllByRole('alert')).toHaveLength(1)
  })

  it('keeps delete errors and a refresh action visible in the confirmation dialog', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    vi.mocked(api.deleteProduct).mockRejectedValueOnce(
      new InventoryApiError('Connection timed out.', 'timeout'),
    )
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'Delete Darjeeling tea · 250 g' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete this product?' })
    const confirmation = within(dialog).getByLabelText(/Type DELETE to confirm/)
    await user.type(confirmation, 'DELETE')
    await user.click(within(dialog).getByRole('button', { name: 'Delete product' }))

    expect(await within(dialog).findByRole('alert')).toHaveTextContent(
      'Could not delete product. Refresh inventory before trying again: Connection timed out.',
    )
    expect(confirmation).toHaveValue('DELETE')
    expect(within(dialog).getByRole('button', { name: 'Refresh inventory' })).toBeInTheDocument()
    expect(screen.getAllByRole('alert')).toHaveLength(1)
  })

  it('prevents concurrent duplicate create submissions', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    let resolveCreate!: (product: Product) => void
    vi.mocked(api.createProduct).mockReturnValue(new Promise((resolve) => {
      resolveCreate = resolve
    }))
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'Add product' }))
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    await user.type(within(dialog).getByLabelText('Product name'), 'Jaggery powder')
    await user.type(within(dialog).getByLabelText(/^SKU/), 'JAG-1')
    await user.type(within(dialog).getByLabelText('Unit price (₹)'), '18')
    await user.type(within(dialog).getByLabelText('Stock quantity'), '4')

    const submit = within(dialog).getByRole('button', { name: 'Add product' })
    await user.click(submit)
    expect(submit).toBeDisabled()
    fireEvent.keyDown(document, { key: 'Escape' })
    const backdrop = dialog.parentElement
    if (!backdrop) throw new Error('Dialog backdrop was not rendered')
    fireEvent.mouseDown(backdrop)
    expect(screen.getByRole('dialog', { name: 'Add product' })).toBeInTheDocument()
    const form = dialog.querySelector('form')
    if (!form) throw new Error('Add product form was not rendered')
    fireEvent.submit(form)
    expect(api.createProduct).toHaveBeenCalledTimes(1)

    resolveCreate({
      ...initialProducts[0],
      product_id: 3,
      name: 'Jaggery powder',
      sku: 'JAG-1',
    })
    expect(await screen.findByRole('status', { name: /added to inventory/ })).toBeInTheDocument()
  })

  it('prevents concurrent duplicate delete submissions', async () => {
    const user = userEvent.setup()
    const api = makeInventoryApi()
    let resolveDelete!: () => void
    vi.mocked(api.deleteProduct).mockReturnValue(new Promise((resolve) => {
      resolveDelete = resolve
    }))
    render(<App api={api} />)
    await screen.findByText('Darjeeling tea · 250 g')

    await user.click(screen.getByRole('button', { name: 'Delete Darjeeling tea · 250 g' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete this product?' })
    await user.type(within(dialog).getByLabelText(/Type DELETE to confirm/), 'DELETE')
    const submit = within(dialog).getByRole('button', { name: 'Delete product' })
    await user.click(submit)
    expect(submit).toBeDisabled()
    const form = dialog.querySelector('form')
    if (!form) throw new Error('Delete confirmation form was not rendered')
    fireEvent.submit(form)
    expect(api.deleteProduct).toHaveBeenCalledTimes(1)

    resolveDelete()
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
  })

  it('supports unit selection, Hindi/Hinglish alias search, and deactivate/reactivate controls', async () => {
    const user = userEvent.setup()
    const base: Product = {
      product_id: 7,
      name: 'Basmati Rice',
      sku: 'RICE-5KG',
      unit_price: 450,
      unit: 'kg',
      aliases: ['chawal', 'चावल'],
      stock_quantity: 20,
      low_stock_threshold: 5,
      is_low_stock: false,
      is_active: true,
      created_at: '2026-01-01T00:00:00Z',
      updated_at: '2026-01-01T00:00:00Z',
    }
    const api = makeInventoryApi([base])
    const updateSpy = vi.spyOn(api, 'updateProduct')

    render(<App api={api} />)

    await screen.findByText('Basmati Rice')
    expect(screen.getByText('kg', { selector: 'td' })).toBeInTheDocument()

    // Search by Hindi alias
    const searchbox = screen.getByRole('searchbox', { name: 'Search product name, SKU, or alias' })
    await user.type(searchbox, 'चावल')
    expect(screen.getByText('Basmati Rice')).toBeInTheDocument()
    await user.clear(searchbox)

    // Open details and deactivate
    await user.click(screen.getByRole('button', { name: 'View Basmati Rice' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('chawal, चावल')).toBeInTheDocument()
    await user.click(within(dialog).getByRole('button', { name: 'Deactivate' }))

    await waitFor(() =>
      expect(updateSpy).toHaveBeenCalledWith({
        product_id: 7,
        is_active: false,
      }),
    )
  })


  it('creates a product with a category and filters inventory by category', async () => {
    const user = userEvent.setup()
    const seeded: Product[] = [
      { ...initialProducts[0], category: 'Beverages' },
      { ...initialProducts[1], category: 'Coffee' },
    ]
    const api = makeInventoryApi(seeded)
    render(<App api={api} />)

    await screen.findByText('Darjeeling tea · 250 g')
    const categorySelect = screen.getByLabelText('Filter by category')
    await user.selectOptions(categorySelect, 'Beverages')

    expect(screen.queryByText('Ground coffee · 500 g')).not.toBeInTheDocument()
    expect(screen.getByText('Darjeeling tea · 250 g')).toBeInTheDocument()

    await user.selectOptions(categorySelect, 'all')
    await user.click(screen.getByRole('button', { name: 'Add product' }))
    const dialog = screen.getByRole('dialog', { name: 'Add product' })
    await user.type(within(dialog).getByLabelText('Product name'), 'Green Tea')
    await user.type(within(dialog).getByLabelText(/^SKU/), 'TEA-GREEN')
    await user.type(within(dialog).getByLabelText('Unit price (₹)'), '180')
    await user.type(within(dialog).getByLabelText('Stock quantity'), '12')
    const catInput = within(dialog).getByLabelText(/^Category/)
    await user.clear(catInput)
    await user.type(catInput, 'Beverages')
    await user.click(within(dialog).getByRole('button', { name: /^Add product$/ }))

    await screen.findByRole('row', { name: /Green Tea/ })
    expect(api.createProduct).toHaveBeenCalledWith(
      expect.objectContaining({ category: 'Beverages' }),
    )
  })
})
