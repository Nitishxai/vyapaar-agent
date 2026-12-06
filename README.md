# Vyapaar Agent

AI-powered retail operations agent built with NitroStack MCP and local Ollama.

## Inventory management

The MCP server exposes product creation, lookup, listing, updates, deletion, and
low-stock queries. Product records are persisted in SQLite at
`data/inventory.sqlite3` by default. Set `VYAPAAR_INVENTORY_DB_PATH` to use a
different database file.

Stock quantities and low-stock thresholds must be non-negative integers. A
product is considered low stock when its quantity is less than or equal to its
threshold. Unit prices must be non-negative and have at most two decimal
places; additional precision is rejected rather than silently rounded. SKUs
are unique, case-insensitive, and stored uppercase.

## Run

Python 3.12 and NitroStack 0.5.0 are required. Install the project and its
development dependencies, then run the MCP server:

```powershell
python -m pip install -e ".[dev]"
$env:MCP_TRANSPORT_TYPE = "http"
python -m apps.mcp_server.main
```

In another terminal, install and start the local Inventory web app:

```powershell
npm --prefix apps/web install
npm --prefix apps/web run dev
```

The web app is served by Vite at `http://127.0.0.1:5173` and proxies `/mcp`
and `/api` requests to the local NitroStack server at
`http://127.0.0.1:3000`. The existing SQLite database
remains at `data/inventory.sqlite3`; set `VYAPAAR_INVENTORY_DB_PATH` to use a
different file.

The MCP server binds to loopback and runs with CORS disabled, DNS-rebinding
protection enabled, and loopback-only host/origin allowlists. See
[local security boundaries](docs/SECURITY.md) before changing its transport
configuration.

## Local order parsing

The MCP server provides `parse_customer_order`, which uses the installed local
`llama3.2:3b` model through Ollama at `127.0.0.1:11434`. Start Ollama and ensure
that model is available before calling the tool. This parser remains read-only:
it does not create products, orders, or modify inventory. It returns items only
when product and quantity evidence can be verified in the customer's Hindi,
Hinglish, or English text; otherwise it asks for clarification.

The customer chat is available at `http://127.0.0.1:5173/order` while the Vite
web app is running. It sends messages through the existing same-origin MCP
proxy to `create_order_draft`; the server runs the local parser and performs
catalogue matching and pricing. The browser never supplies prices and never
calls Ollama directly. Unknown or ambiguous catalogue matches are not persisted.
The page displays immutable product, unit, quantity, and integer-paise price
snapshots, then requires explicit customer confirmation.

Confirmation checks stock transactionally and reserves the requested
quantities, but does not decrement inventory. The customer then enters a
simulation-only payment screen, prominently labelled
`SIMULATED PAYMENT — NO REAL MONEY TRANSFERRED`. The shared Billing MCP tools
and FastAPI routes persist simulated success, failure, and expiry. Set
`VYAPAAR_DEMO_MODE=true` in the server environment to enable success/failure
actions; the default is disabled. A simulated success does not deduct stock or
release reservations. F08 owns stock finalization. Failed or expired payments
can be followed by explicit cancellation and reservation release. No payment
gateway, UPI rail, or bank is connected. All order and payment data is stored
in additive tables in the existing SQLite database.
The existing product table has no unit field, so order units are preserved
without conversion and stock counts must be maintained in the same unit used
for the product's price and customer request.

The frozen plan specifies Next.js and FastAPI REST/SSE. This repository still
uses Vite/React and NitroStack MCP transport; F07 mounts its FastAPI REST routes
in the existing local server process rather than adding a second server or
migrating frameworks.

Run backend and frontend tests:

```powershell
python -m pytest
npm --prefix apps/web test
npm --prefix apps/web run build
```

See [MCP tools](docs/MCP-TOOLS.md), [API contracts](docs/API-CONTRACTS.md),
and [the Inventory surface brief](apps/web/INVENTORY_SURFACE.md).
