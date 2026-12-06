# Inventory contracts

Inventory is exposed through MCP tools rather than HTTP routes.

## Product creation

`create_product` accepts:

```json
{
  "name": "Tea",
  "sku": "TEA-001",
  "unit_price": 5.5,
  "stock_quantity": 12,
  "low_stock_threshold": 3
}
```

`low_stock_threshold` defaults to `0`. Names must not be blank, SKUs must be
1–64 ASCII letters, digits, dots, underscores, or hyphens (starting with a
letter or digit), prices must be finite, non-negative, and have at most two
decimal places. Values with additional precision are rejected rather than
silently rounded. Stock and threshold values must be non-negative integers.

## Product updates

`update_product` requires a positive `product_id` and at least one of `name`,
`sku`, `unit_price`, `stock_quantity`, or `low_stock_threshold`. Null updates
are rejected. SKU collisions are reported as tool errors.

`delete_product` requires a positive `product_id` and the literal
`confirmation: "DELETE"` before permanently removing a product.

## Persistence

SQLite stores products in a `products` table with a unique, case-insensitive
SKU constraint and database checks for non-negative prices, quantities, and
thresholds. The default database is `data/inventory.sqlite3`; set
`VYAPAAR_INVENTORY_DB_PATH` to override its location. Product IDs are
database-generated integers.

## Customer order parsing

`parse_customer_order` accepts `order_text` containing up to 4,000 characters
of Hindi, Hinglish, or English. It uses local Ollama (`llama3.2:3b`) at
`http://127.0.0.1:11434/api/chat`; it does not call cloud AI or modify the
inventory database.

A parsed response has `status: "parsed"` and item entries containing
`product_name`, positive integer `quantity`, `product_evidence`, and
`quantity_evidence`, `unit`, and `unit_evidence`. Product, quantity, and unit
evidence are copied verbatim from the original text. `unit` is one of `kg`,
`g`, `litre`, `ml`, `piece`, or `pack`, or `null` when the customer stated no
unit. The regular English plurals `litres`, `pieces`, and `packs` are preserved
as evidence and normalized to their singular canonical unit. No unit is
inferred, and quantities or units are not converted. Arabic-digit quantities
and supported number words through twenty are normalized deterministically.
If any product or quantity is absent, ambiguous, unsupported, or not verbatim
in the input, or a stated unit is unsupported or ambiguous, the response has
`status: "needs_clarification"` and an empty `items` list. Malformed AI output
is handled the same way; an unavailable Ollama service is reported as an MCP
tool error. Parsed values are suggestions to verify, not inventory records or
committed orders.
