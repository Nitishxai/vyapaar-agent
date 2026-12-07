# Vyapaar Agent — Architecture

Vyapaar Agent is a local-first, zero-budget (`₹0`) retail operations system built for Indian kirana and small retail stores.

## High-Level Components

1. **Root Entrypoint (`main.py` / `apps/mcp_server/main.py`)**
   - Hosts the NitroStack 0.5.0 MCP Server (`/mcp`, Streamable HTTP), FastAPI REST/SSE APIs (`/api/*`), and the built React/Vite SPA (`/`, `/order`, `/dashboard`, `/pay/*`, `/assets/*`).
   - Wrapped in `LocalTransportSecurityMiddleware` enforcing loopback binding (`127.0.0.1` / `localhost` unless `VYAPAAR_NITROCLOUD_MODE=true` / `HOST=0.0.0.0`), strict `Host` and `Origin` allowlists (`VYAPAAR_PUBLIC_HOSTS`, `VYAPAAR_PUBLIC_ORIGINS`), and `404` on legacy SSE routes.

2. **MCP Server Modules (`apps/mcp_server/`)**
   - `SystemModule`: `get_server_info`, `get_agent_run`, schema migrations (`migrations.py`, `PRAGMA user_version = 6`), Argon2id owner auth (`AuthService`, `AuthRepository`), dashboard summary (`DashboardRepository`), agent trace/SSE (`AgentTraceService`, `AgentTraceRepository`), supplier approvals (`SupplierApprovalRepository`), Udhaar credit ledger (`UdhaarRepository`), BI summary (`BusinessSummaryService`), and isolated Demo Workspace (`DemoWorkspaceService` -> `demo_workspace.sqlite3`).
   - `InventoryModule`: catalogue CRUD, SKU/alias search, stock checks, and low-stock queries (`InventoryTools`, `ProductRepository`).
   - `OrdersModule`: Hindi/Hinglish/English parsing (`OllamaOrderParser`), deterministic draft creation, `BEGIN IMMEDIATE` stock reservations, and reservation release (`OrderService`, `OrderRepository`, `OrderTools`).
   - `BillingModule`: simulated UPI payments (`PaymentSimulationService`), atomic F08 stock finalization (`StockFinalizationService`), and ReportLab PDF invoice generation (`InvoiceService`, `BillingTools`).

3. **Ollama Configuration & Deterministic Fallback (`order_parser.py`, `order_service.py`, `order_tools.py`)**
   - `OllamaOrderParser` reads `OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`) and `OLLAMA_MODEL` (default `llama3.2:3b`), bypassing system proxies (`_NO_PROXY_OPENER`) for loopback endpoints.
   - When Ollama is unreachable (`OrderParserUnavailableError`), `OrderService.create_order_draft` and `OrderTools.parse_customer_order` fall back to `parse_with_catalogue_fallback` against active `ProductRepository` names and aliases, returning `needs_clarification` if any product, quantity, or unit is unknown, ambiguous, missing, or incompatible.

4. **Database Isolation & Integer-Paise Invariants**
   - Owner/MCP operations persist to `VYAPAAR_INVENTORY_DB_PATH` (`data/inventory.sqlite3` default); Interactive Demo operations persist to `VYAPAAR_DEMO_DB_PATH` (`data/demo_workspace.sqlite3` default).
   - All monetary values are stored and calculated in integer paise (`INTEGER CHECK (... >= 0)`).
