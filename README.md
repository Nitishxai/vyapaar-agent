# Vyapaar Agent

**Zero-cost, local-first AI retail operations system for Indian kirana and small shopkeepers — powered by NitroStack MCP, FastAPI, SQLite, React/TypeScript, and local Ollama (`llama3.2:3b`).**

![Vyapaar Agent Hero](apps/web/src/assets/hero.png)

> **Release & Deployment Scope:** Local development, Interactive Demo Mode, and Streamable HTTP `/mcp` workflows are verified on this checkout. Cloud/NitroCloud deployment URLs and final hackathon portal submission remain **pending** owner push, deployment, and organizer confirmation.

---

## Problem Statement

Millions of neighborhood kirana and small retail stores manage daily counter sales through informal WhatsApp or verbal Hindi/Hinglish orders, paper notebooks for *Udhaar* (customer credit), and manual stock checks. This leads to:

- Pricing mistakes and inconsistent totals across units (`kg`, `gram`, `litre`, `ml`, `pack`, `piece`, `dozen`).
- Overselling items that are already out of stock.
- Forgotten *Udhaar* credit balances and repayments.
- Zero real-time operational visibility without expensive SaaS subscriptions.

## Proposed Solution

**Vyapaar Agent** brings conversational order intake, strict server-side pricing, transactional stock reservations, simulated payment + PDF invoicing, *Udhaar* credit ledgers, supplier reorder approvals, and live agent execution traces into a single zero-budget (`₹0`) local-first application built on **NitroStack 0.5.0** (`nitrostack==0.5.0`) and **SQLite**.

## Real-World Use Case for Small Retailers

1. **Counter & Chat Order Intake:** A shopkeeper or customer enters `"2 Maggi aur 1 Parle-G"` in Hinglish, Hindi, or English.
2. **Safe Catalogue Verification:** The backend verifies active products, units, and integer-paise prices from SQLite — never trusting browser-supplied prices.
3. **Explicit Confirmation & Stock Safety:** Stock is checked and reserved transactionally (`BEGIN IMMEDIATE`) only after explicit confirmation, blocking orders above available inventory.
4. **Simulated Checkout & Invoicing:** Simulated payment produces a `SIMULATED` PDF invoice (`reportlab`), and F08 finalization deducts physical stock exactly once.
5. **Owner Operations:** The shop owner tracks low-stock alerts, approves supplier reorder drafts, records customer *Udhaar* credits/repayments, and reviews daily business summaries.

---

## Core Features (F00–F14)

- **NitroStack MCP Server (F01–F03):** Loopback-secured Streamable HTTP `/mcp` server with full inventory CRUD, SKU/alias search, and low-stock queries.
- **Hindi / Hinglish / English Order Parsing (F04–F05):** Local Ollama (`llama3.2:3b`) order parser with strict verbatim evidence checks, `OLLAMA_BASE_URL` / `OLLAMA_MODEL` env support, and deterministic active-catalogue fallback when Ollama is unavailable.
- **Transactional Stock Reservations (F06):** Atomic `confirm_order` reservations preventing overselling.
- **Simulated Payments & F08 Stock Finalization (F07–F08):** Explicit demo-only payment simulation (`PAID_SIMULATED`, no real money) and idempotent `confirm_stock_deduction` with duplicate-deduction and failed-payment protection.
- **PDF Invoice Generation (F09):** `reportlab`-generated PDF invoices with short-lived download tokens and `SIMULATED` labeling.
- **Owner Authentication & 9-Section Dashboard (F10):** Argon2id owner login, `HttpOnly` session cookies, CSRF double-submit protection, and React/Vite dashboard (`Overview`, `Orders`, `Inventory`, `Customers`, `Billing`, `Ledger`, `Agent Activity`, `Approvals`, `Audit`).
- **Agent Execution Traces & SSE (F11):** Persistent `agent_runs`, `agent_steps`, and `stream_events` tables, secret/PII redaction, `get_agent_run` MCP tool, and `/api/events` SSE with `Last-Event-ID` reconnect recovery.
- **Supplier Reorder Approvals (F12):** Low-stock reorder drafts with owner approval/rejection, expiry, and duplicate-decision protection.
- **Customer *Udhaar* & Credit Ledger (F13):** Credit limits, debit entries, partial/full repayments, overdue tracking, and integer-paise balance integrity.
- **Daily Business Intelligence (F14):** Deterministic SQLite integer-paise daily/historical summaries with optional local Ollama narrative.
- **Interactive Hackathon Demo Mode:** One-click **Explore Interactive Demo** backed by an isolated `demo_workspace.sqlite3` database, seeded sample inventory (including `DEMO-MAGGI-1` and `DEMO-PARLE-1`), **Try sample order** shortcut, resettable sample data, and strict owner/demo isolation.

---

## System Architecture

```text
React + TypeScript + Vite SPA (/dashboard, /order, /pay)
          │
          ├── /api/demo/*  ──► FastAPI Demo Router ──► DemoWorkspaceService ──► demo_workspace.sqlite3
          │
          ├── /api/*       ──► FastAPI Owner/Auth/Payment/SSE Routers ──► SQLite (inventory.sqlite3)
          │
          └── /mcp         ──► NitroStack 0.5.0 Streamable HTTP MCP ─────► Services & Repositories
                                     │
                                     ├── LocalTransportSecurityMiddleware (Host, Origin, No /sse)
                                     └── OllamaOrderParser (OLLAMA_BASE_URL / deterministic fallback)
```

- **Backend:** Python 3.12, NitroStack 0.5.0 (`nitrostack==0.5.0`), Starlette/FastAPI, SQLite (`PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, `BEGIN IMMEDIATE`).
- **Frontend:** React 19, TypeScript, Vite, Lucide icons, Vitest, Oxlint.
- **Local AI:** Ollama (`llama3.2:3b` default) with strict deterministic catalogue fallback when unreachable.
- **PDF Generation:** ReportLab (`reportlab`).
- **Password Hashing:** Argon2 (`argon2-cffi`).

---

## Installation & Windows Setup

### Prerequisites
- Python **3.12** (`>=3.12,<3.13`)
- Node.js **20+** & npm
- Optional for AI-assisted MCP parsing: [Ollama](https://ollama.com) with `llama3.2:3b` pulled (`ollama pull llama3.2:3b`)

### 1. Install Dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix apps/web install
npm --prefix apps/web run build
```

### 2. Environment Configuration

Copy `.env.example` to `.env` for local development (never commit `.env` or real credentials):

```ini
VYAPAAR_INVENTORY_DB_PATH=data/inventory.sqlite3
HOST=127.0.0.1
PORT=3000
MCP_TRANSPORT_TYPE=http
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=llama3.2:3b
VYAPAAR_OWNER_USERNAME=owner
# Set VYAPAAR_OWNER_PASSWORD or VYAPAAR_OWNER_PASSWORD_HASH locally
VYAPAAR_SESSION_TTL_SECONDS=28800
VYAPAAR_DEMO_MODE=true
```

### 3. Database Setup & Migrations

SQLite schema migrations (`PRAGMA user_version` v1 through v6) run automatically and idempotently at startup against `VYAPAAR_INVENTORY_DB_PATH` and `VYAPAAR_DEMO_DB_PATH`. Parent directories are created automatically.

### 4. Starting Backend & Frontend

**Single-Process Production-Built Server (serves `/mcp`, `/api/*`, and built `apps/web/dist/`):**

```powershell
$env:HOST = "127.0.0.1"
$env:PORT = "3000"
$env:MCP_TRANSPORT_TYPE = "http"
$env:VYAPAAR_DEMO_MODE = "true"
.\.venv\Scripts\python.exe main.py
```

**Frontend Hot-Reload Development (optional second terminal at `http://127.0.0.1:5173`):**

```powershell
npm --prefix apps/web run dev
```

---

## MCP Server Configuration & Tool Reference

- **Streamable HTTP Endpoint:** `http://127.0.0.1:3000/mcp`
- **Health Check:** `GET /mcp/health` (`200 OK`)
- **Required Headers:** `Content-Type: application/json`, `Accept: application/json, text/event-stream`

| Tool | Purpose |
|---|---|
| `list_products`, `get_product`, `search_item`, `check_stock`, `get_low_stock_products` | Read-only catalogue lookup & stock/availability checks |
| `create_product`, `update_product`, `delete_product` | Owner-authenticated inventory mutations |
| `parse_customer_order` | Read-only Hindi/Hinglish/English extraction (Ollama or deterministic fallback) |
| `create_order_draft`, `get_order`, `confirm_order`, `release_order_reservation` | Server-priced draft creation, explicit confirmation (`confirmation="CONFIRM"`), and reservation release |
| `create_simulated_upi_payment`, `mark_payment_paid`, `mark_payment_failed` | Demo-mode simulated payment lifecycle (`PAID_SIMULATED` / `PAYMENT_FAILED`, no real money) |
| `confirm_stock_deduction` | F08 idempotent stock deduction, reservation release, and `confirmed` -> `paid` transition |
| `get_server_info`, `get_agent_run` | Server metadata & F11 persisted agent trace inspection |

> See [docs/MCP-TOOLS.md](docs/MCP-TOOLS.md) and [docs/API-CONTRACTS.md](docs/API-CONTRACTS.md) for full request/response schemas.

---

## Core Workflows

### Hindi / Hinglish Order-Processing & F08 Finalization (MCP)
1. **Check Stock:** `check_stock` (`{"sku": "MAGGI-1"}`) -> returns physical `stock_quantity`, `reserved_quantity`, and `available_quantity`.
2. **Parse & Draft:** `create_order_draft` (`{"order_text": "2 packs Maggi aur 1 packs Parle-G", "idempotency_key": "<uuid>"}`) -> calculates integer-paise line totals (`4800` paise = `₹48.00`) in `draft` status.
3. **Explicit Confirmation:** `confirm_order` (`{"order_id": 1, "confirmation": "CONFIRM", "idempotency_key": "<uuid>"}`) -> reserves stock atomically; rejects requests exceeding `available_quantity`.
4. **Simulated Payment (Non-Real Money):** `create_simulated_upi_payment` -> `mark_payment_paid` marks the payment `PAID_SIMULATED` without deducting physical stock (`mark_payment_failed` records `PAYMENT_FAILED`).
5. **F08 Stock Finalization & Invoice:** `confirm_stock_deduction` (`{"order_id": 1, "payment_id": 1}`) atomically deducts `products.stock_quantity`, writes one `ORDER_FINALIZED` row to `stock_movements`, deletes `stock_reservations`, and sets `orders.status = 'paid'`. Duplicate finalization calls are rejected safely. Invoices are downloaded via signed tokens (`/api/invoices/{order_id}/pdf`).

### Interactive Demo Instructions (No Credentials Required)
1. Open `/dashboard` and click **Explore Interactive Demo**.
2. Verify the **`DEMO WORKSPACE — SAMPLE DATA`** banner.
3. Open **Demo Order Chat**, click **Try sample order** (`2 Maggi aur 1 Parle-G`), then click **Parse & Draft** -> **Confirm Demo Order**.
4. Open **Billing**, click **Simulate UPI Payment** -> **Simulate Payment Success**, verify stock updates in **Inventory**, and download the `SIMULATED` PDF invoice.
5. Use **Reset Demo Data** anytime to restore the initial sample catalogue without affecting any owner database.

---

## Security, Ollama Fallback & Persistence Notes

- **Owner Auth & CSRF:** Owner login verifies Argon2id hashes (`VYAPAAR_OWNER_PASSWORD` / `VYAPAAR_OWNER_PASSWORD_HASH`), issues `HttpOnly` session cookies (`VYAPAAR_COOKIE_SECURE=true` in HTTPS), and validates `X-CSRF-Token` on all mutations.
- **Transport Security:** `LocalTransportSecurityMiddleware` validates `Host` and `Origin` headers (`VYAPAAR_PUBLIC_HOSTS`, `VYAPAAR_PUBLIC_ORIGINS` when `VYAPAAR_NITROCLOUD_MODE=true`), disables legacy `/sse`, and redacts secrets/paths from agent traces.
- **Ollama Configuration & Offline Fallback:** `OllamaOrderParser` reads `OLLAMA_BASE_URL` (default `http://127.0.0.1:11434`) and `OLLAMA_MODEL` (default `llama3.2:3b`), bypassing system proxies for loopback requests. If Ollama is unavailable, `create_order_draft` and `parse_customer_order` fall back deterministically to active catalogue names/aliases only when product, quantity, and unit are unambiguous; otherwise they return `needs_clarification`.
- **Database Isolation & Persistence Limitations:** `VYAPAAR_DEMO_DB_PATH` (`demo_workspace.sqlite3`) is strictly isolated from `VYAPAAR_INVENTORY_DB_PATH` (`inventory.sqlite3`). Demo sessions cannot invoke owner-authenticated endpoints or access owner data. SQLite requires single-replica deployment and a persistent disk/volume if deployed to containers; ephemeral containers reset SQLite state on restart.

---

## Testing, Lint & Production Build

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm --prefix apps/web test -- --run
npm --prefix apps/web run lint
npm --prefix apps/web run build
git diff --check
```

Verified locally:
- **Backend (`pytest -q`):** `228 passed`
- **Frontend (`vitest`):** `10` test files, `70` tests passed
- **Frontend Lint (`oxlint`):** `0 warnings and 0 errors`
- **Frontend Build (`vite build`):** `dist/` built cleanly

---

## Known Limitations & Current Project Status

- **Local vs. Cloud Verification:** All F00–F14 features, Interactive Demo Mode, Streamable HTTP `/mcp`, F08 stock finalization, and deterministic Ollama fallback are verified locally. Cloud deployment to NitroCloud (`HOST=0.0.0.0`, `VYAPAAR_NITROCLOUD_MODE=true`) is **not yet deployed or verified live**.
- **Single-Node SQLite:** No PostgreSQL integration is implemented in the current release; SQLite is used for local and demo persistence.
- **Simulated Payments Only:** No real UPI rail, payment gateway, or bank integration is connected.
- **Strict Unit Parsing (MCP vs. Browser Demo):** Direct MCP `parse_customer_order` / `create_order_draft` requires explicit supported units verbatim for packaged/weighed items (e.g., `2 packs Maggi aur 1 packs Parle-G`), whereas the browser **Demo Order Chat** (`/api/demo/chat/draft` against isolated `demo_workspace.sqlite3`) accepts sample shorthand like `2 Maggi aur 1 Parle-G` via deterministic demo catalogue matching.

## Future Roadmap (Design Completed, Not Yet Implemented)
- **F15–F20 Dual Deployment Architecture:** Stateless NitroCloud Demo profile (`Mode A`) + PostgreSQL-backed Persistent Business Platform (`Mode B`) with multi-business isolation and `pg_dump`/restore tooling.

## Project Team

Built collaboratively by the Vyapaar Agent hackathon team.

| Team Member | Contribution |
|---|---|
| **Nitish Pal** | Project team member |
| **Sudhanshu Kumar** | Project team member |
| **G Saive Rao** | Project team member |

> The names above identify the project team. Individual role assignments are not listed because they have not been formally specified.

---

## Contributing & License

Contributions are welcome via feature branches and pull requests that keep `pytest`, `vitest`, `oxlint`, and `vite build` green without committing `.env` or `.sqlite3` files.

Licensed under the [MIT License](LICENSE).
