# MCP tools

The server is built with NitroStack 0.5.0. Tools accept
top-level JSON fields and return JSON matching their documented Pydantic output
schema.

| Tool | Input | Result | MCP annotation |
| --- | --- | --- | --- |
| `create_product` | `name`, `sku`, `unit_price`, `stock_quantity`, optional `low_stock_threshold` | Product | Write |
| `get_product` | `product_id` | Product | Read-only |
| `list_products` | Empty object | `{products, count}` | Read-only |
| `get_low_stock_products` | Empty object | `{products, count}` | Read-only |
| `update_product` | `product_id` and one or more product fields | Product | Write |
| `delete_product` | `product_id`, `confirmation: "DELETE"` | `{deleted, product_id}` | Destructive write |
| `get_server_info` | Empty object | Server/runtime information | Read-only |
| `parse_customer_order` | `order_text` | Explicitly evidenced item names, quantities and supported units, or clarification | Read-only |
| `create_order_draft` | `order_text`, UUID `idempotency_key` | Persisted catalogue-priced draft or clarification | Idempotent write |
| `get_order` | `order_id` | Persisted order and immutable line snapshots | Read-only |
| `confirm_order` | `order_id`, `confirmation: "CONFIRM"`, UUID `idempotency_key` | Confirmed order with stock reservation | Idempotent write |
| `release_order_reservation` | `order_id`, `confirmation: "RELEASE"`, UUID `idempotency_key` | Cancelled order with reservation released | Destructive idempotent write |
| `create_simulated_upi_payment` | `order_id`, UUID `idempotency_key` | Pending internal simulation session with database-priced amount | Idempotent write |
| `mark_payment_paid` | `payment_id`, `simulation_action_token` | `PAID_SIMULATED` session | Single-use guarded write |
| `mark_payment_failed` | `payment_id`, `simulation_action_token` | `PAYMENT_FAILED` session | Single-use guarded write |

Product fields are `product_id`, `name`, `sku`, `unit_price`,
`stock_quantity`, `low_stock_threshold`, `is_low_stock`, `created_at`, and
`updated_at`. `is_low_stock` is true when
`stock_quantity <= low_stock_threshold`. SKU uniqueness is case-insensitive;
the stored value is uppercase. Stock quantities and thresholds are non-negative
integers, and unit prices are finite non-negative numbers.

Missing products and duplicate SKUs are reported as MCP tool errors. Updating
a product requires at least one non-null field other than `product_id`.
Permanent deletion requires the explicit `confirmation: "DELETE"` value.
Database constraint violations are not silently ignored.

`parse_customer_order` is served by the Orders module and calls only the local
Ollama endpoint at `127.0.0.1:11434` using `llama3.2:3b`. It does not write to
the inventory database. Each returned product phrase, quantity phrase and
stated unit phrase must be present in the input text and associated with the
same item. Quantities must be explicit numeric values or supported English,
Hindi, or Hinglish number words. Supported units are `kg`, `g`, `litre`, `ml`,
`piece`, and `pack`; regular English plurals of `litre`, `piece`, and `pack`
normalize to their canonical unit while preserving original evidence. A unit
is `null` when none was stated. Unsupported, missing-from-evidence, or
ambiguous units return `needs_clarification`; units and quantities are never
converted. Malformed or ambiguous model output returns
`needs_clarification` with no partial items. The tool returns an error when
local Ollama cannot be reached.

`create_order_draft` invokes that parser on the server, matches product names
exactly against SQLite, and snapshots catalogue prices as integer paise. It
does not accept a client price. Unknown or ambiguous catalogue names return
clarification without persisting an order. Order creation and confirmation use UUID idempotency keys. Payment session
creation is idempotent by UUID key; payment decisions use a server-issued,
single-use action token and reject replay.

The order states are `draft`, `confirmed`, `paid`, and `cancelled`. Confirming
requires explicit customer approval, checks stock and creates reservations in
one `BEGIN IMMEDIATE` transaction, but does not reduce inventory. A reservation
cannot be released while a payment is pending or has `PAID_SIMULATED` status.
F07 payment success only updates the simulated payment session; it does not
change the order state, consume reservations, or deduct inventory. F08 owns
those finalization operations. The web chat uses server-priced order snapshots,
requires explicit customer approval, and then opens a clearly labelled
simulation-only payment screen.

The Billing tools and REST routes call the same `PaymentSimulationService`.
They create only internal simulations; no UPI, bank, payment gateway, or real
money transfer is involved. `mark_payment_paid` and `mark_payment_failed` are
available only while server-side `VYAPAAR_DEMO_MODE=true`.


### `get_agent_run` (F11)

- **Authorization:** Requires authenticated owner session (`Authorization: Bearer <token>` or session cookie + `X-CSRF-Token`).
- **Input:** `{ "run_id": "<run_id>" }`
- **Output:** Persisted `agent_runs` record and ordered `agent_steps` list with safely redacted summaries (no raw customer messages, secrets, or tokens).
