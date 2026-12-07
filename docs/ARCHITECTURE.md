# Vyapaar Agent — Architecture

Vyapaar Agent is a local-first, zero-budget retail operations system built for Indian kirana and small retail stores.

## High-Level Components

1. **Root Entrypoint (`main.py` / `apps/mcp_server/main.py`)**
   - Hosts both the NitroStack 0.5.0 MCP Server (`/mcp`, Streamable HTTP) and the FastAPI REST/SSE API (`/api/*`), plus the built React SPA (`/`, `/order`, `/dashboard`, `/pay/*`, `/assets/*`).
   - Wrapped in `LocalTransportSecurityMiddleware` enforcing loopback binding (`127.0.0.1` / `localhost` unless NitroCloud container mode), strict `Host` validation, and `Origin` checks.

2. **MCP Server (`apps/mcp_server/`)**
   - `SystemModule`: server info (`get_server_info`), agent run inspection (`get_agent_run`), migrations (`migrations.py`), owner auth (`AuthService`, `AuthRepository`), dashboard aggregation (`DashboardRepository`), and agent trace/SSE (`AgentTraceService`, `AgentTraceRepository`).
   - `InventoryModule`: catalogue CRUD and low-stock queries (`InventoryTools`, `InventoryRepository`).
   - `OrdersModule`: local Ollama (`llama3.2:3b` at `127.0.0.1:11434`) Hindi/Hinglish/English order parsing (`OllamaOrderParser`), deterministic draft creation, reservation-based confirmation, and release (`OrderService`, `OrderRepository`, `OrderTools`).
   - `BillingModule`: simulated UPI payments, atomic stock finalization, and ReportLab PDF invoice generation (`PaymentSimulationService`, `StockFinalizationService`, `InvoiceService`, `BillingTools`).

3. **FastAPI REST & SSE Layer (`apps/api/`)**
   - `auth_api.py`: Argon2-verified owner login, HTTP-only session cookie, CSRF double-submit token, session revocation.
   - `dashboard_api.py`: Owner-protected endpoints for summary, orders, billing, audit, supplier approvals (F12), customer Udhaar & ledger (F13), and Business Intelligence (F14).
   - `agent_api.py` (F11): Owner-protected agent run inspection (`GET /api/agent/runs`, `GET /api/agent/runs/{run_id}`) and live SSE (`GET /api/events`).
   - `payment_api.py` & `invoice_api.py`: Customer order/payment simulation and token-gated PDF invoice downloads.

4. **Frontend (`apps/web/`)**
   - React + TypeScript + Vite SPA with `CustomerOrderPage`, `SimulatedPaymentPage`, and `OwnerDashboardPage`.
   - In development, Vite proxies `/api` and `/mcp` to `http://127.0.0.1:3000`.

5. **Persistence (`SQLite`)**
   - Single SQLite database (`data/inventory.sqlite3` by default) with `PRAGMA foreign_keys = ON`, `BEGIN IMMEDIATE` serialized write transactions, versioned migrations (`PRAGMA user_version`), and integer-paise monetary storage.
