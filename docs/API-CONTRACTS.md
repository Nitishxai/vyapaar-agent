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

## Order drafts and stock reservations

`create_order_draft` accepts `order_text` and a UUID `idempotency_key`. The
backend invokes the existing local parser, matches each product name exactly
(case-insensitive, normalized whitespace) against the catalogue, and reads all
prices from SQLite. Client-supplied prices are not accepted. Unknown or
non-unique product names return `needs_clarification` without saving an order.
The same creation key and request returns the same saved draft; reusing the key
with different text is rejected.

Each persisted line stores the product ID and name snapshot, the explicitly
parsed unit (or `null`), quantity, unit price in integer paise, and line total
in integer paise. The order total is also integer paise. Price conversion is
validated; quantities and paise amounts are limited to JavaScript's safe
integer range so every persisted value can be represented exactly by browser
clients. Values outside that range are rejected. Editing the catalogue later
does not change an existing order snapshot.

`confirm_order` requires `confirmation: "CONFIRM"` and a UUID idempotency key.
Within a SQLite `BEGIN IMMEDIATE` transaction it checks all product quantities
against stock remaining after active reservations, then creates all
reservations and changes the order from `draft` to `confirmed`. Any unavailable
product aborts the whole operation. Repeating the same confirmation key
returns the existing result; a different key cannot reserve the same order
again. Confirmation does not decrement `products.stock_quantity`.

`release_order_reservation` requires `confirmation: "RELEASE"` and a UUID key.
It can cancel a confirmed order and remove its reservations atomically only
when no payment is pending or simulated-successful. The same key is safe to
repeat.

Order data is stored in additive `orders`, `order_items`, and
`stock_reservations` tables in the same SQLite database. Existing product rows
are not rewritten. Product stock cannot be reduced below active reservations,
and products with active reservations cannot be deleted. Order quantities and
units are never converted; since the existing catalogue stores stock as integer
counts without a unit field, shops must maintain stock in the same unit used
for their product prices and customer requests.

## Simulated payments

The local FastAPI payment routes are mounted at `/api` in the existing
NitroStack server process. `POST /api/payments/simulated` accepts only
`order_id` and a UUID `idempotency_key`; it reads `amount_paise` from the
confirmed SQLite order and does not accept a client-supplied amount. It creates
a `PENDING` session with a unique `SIM-` reference and a short expiry. Repeating
the same order and idempotency key returns the same session.

`GET /api/payments/simulated/{id}` returns the session state. The action route
is `POST /api/payments/simulated/{id}/complete` and accepts `order_id`, an
explicit `action` of `success` or `failure`, and the one-time
`simulation_action_token` returned at session creation. Success produces
`PAID_SIMULATED`; failure produces `PAYMENT_FAILED`; expired sessions become
`EXPIRED`. Invalid associations, tokens, disabled demo mode, and repeated
finalization return stable error codes in an `error` object with a request ID.

Set `VYAPAAR_DEMO_MODE=true` in the local server environment to enable
simulation actions; the default is `false`. Session duration defaults to 300
seconds and can be set from 1 to 86,400 with `VYAPAAR_PAYMENT_TTL_SECONDS`. The browser never
sets payment status. Action tokens are stored only as hashes, are not written to
audit records or logs, and are cleared after finalization. Session state and
its corresponding audit event are committed in the same SQLite transaction.

Payment simulation does not alter the order state, inventory quantities, or
stock reservations. F08 owns stock finalization. A simulated-success payment
prevents the F06 reservation-release operation; failed or expired sessions do
not deduct stock.


## Agent Trace and Live Events (F11)

All endpoints require an authenticated owner session cookie (`vyapaar_owner_session`).

- `GET /api/agent/runs?limit=50&status=` — List persisted `agent_runs` ordered by `started_at DESC`.
- `GET /api/agent/runs/{run_id}` — Return run metadata and ordered `agent_steps`.
- `GET /api/events?since_seq=0` — Server-Sent Events (`text/event-stream`) streaming `agent.run.started`, `agent.step.started`, `agent.step.completed`, `agent.run.completed`, `agent.run.failed`, `order.updated`, `inventory.updated`, `payment.simulated`, and `invoice.generated`. Supports `Last-Event-ID` / `since_seq` SQLite replay without duplicates and closes on session expiry or revocation.

## Supplier Reorder & Approvals (F12)

- `GET /api/dashboard/approvals` — Owner-authorized. Returns low-stock reorder recommendations and persisted `supplier_reorders` (marking expired pending drafts).
- `POST /api/dashboard/approvals` — Owner-authorized + `X-CSRF-Token`. Creates a `pending_approval` purchase order draft with idempotency key and duplicate-pending protection. Never auto-purchases or sends external messages.
- `POST /api/dashboard/approvals/{reorder_id}/decide` — Owner-authorized + `X-CSRF-Token`. Atomically transitions a non-expired `pending_approval` draft to `approved` or `rejected`.

## Customer Udhaar & Credit Ledger (F13)

- `GET /api/dashboard/customers?overdue_only=false` — Owner-authorized. Lists Udhaar customers, credit limits, integer-paise balances, and overdue flags.
- `POST /api/dashboard/customers` — Owner-authorized + `X-CSRF-Token`. Registers an Udhaar customer with a non-negative integer-paise credit limit.
- `GET /api/dashboard/ledger?customer_id=&limit=100` — Owner-authorized. Lists Udhaar ledger entries.
- `POST /api/dashboard/ledger/credit` — Owner-authorized + `X-CSRF-Token`. Records an owner-approved credit debit within the customer's credit limit.
- `POST /api/dashboard/ledger/repayment` — Owner-authorized + `X-CSRF-Token`. Records a partial or full repayment (`<= outstanding_paise`) and reconciles open debits.

## Daily Business Summary & Business Intelligence (F14)

- `GET /api/dashboard/business-summary` — Owner-authorized. Computes deterministic SQLite + integer-paise metrics across orders, simulated payments, inventory valuation, pending approvals, Udhaar balances, and 7-day daily breakdown.
- `POST /api/dashboard/business-summary/explain` — Owner-authorized + `X-CSRF-Token`. Optionally asks local Ollama (`llama3.2:3b` at `127.0.0.1:11434`) to summarize the computed metrics, falling back gracefully when Ollama is unavailable.
