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
requests to NitroStack at `http://127.0.0.1:3000`. The existing SQLite database
remains at `data/inventory.sqlite3`; set `VYAPAAR_INVENTORY_DB_PATH` to use a
different file.

The MCP server binds to loopback and runs with CORS disabled, DNS-rebinding
protection enabled, and loopback-only host/origin allowlists. See
[local security boundaries](docs/SECURITY.md) before changing its transport
configuration.

## Local order parsing

The MCP server also provides `parse_customer_order`, which uses the installed
local `llama3.2:3b` model through Ollama at `127.0.0.1:11434`. Start Ollama and
ensure that model is available before calling the tool. Order parsing is
read-only: it does not create products or modify inventory. It returns parsed
items only when each product phrase and quantity can be verified in the
customer's Hindi, Hinglish, or English text; otherwise it asks for
clarification. The output is a draft and should be checked before use.

The customer chat is available at `http://127.0.0.1:5173/order` while the Vite
web app is running. It sends messages through the existing same-origin MCP
proxy to `parse_customer_order`; the browser never calls Ollama directly. The
page displays parser evidence and clarification results, but does not check
catalogue prices or stock, save an order, or start a payment. Confirming the
draft is only a local acknowledgement.

The frozen plan specifies Next.js and a FastAPI REST/SSE application. This
repository still uses Vite/React and the existing NitroStack MCP transport; F05
uses that current transport rather than adding a second backend or migrating
frameworks.

Run backend and frontend tests:

```powershell
python -m pytest
npm --prefix apps/web test
npm --prefix apps/web run build
```

See [MCP tools](docs/MCP-TOOLS.md), [API contracts](docs/API-CONTRACTS.md),
and [the Inventory surface brief](apps/web/INVENTORY_SURFACE.md).
