# Vyapaar Agent

<p align="center">
  <img src="assets/vyapaar-agent-banner.svg" alt="Vyapaar Agent — an MCP-powered business assistant for Indian local shops, shown in a real retail shop setting" width="100%" />
</p>

<h3 align="center">An MCP-Powered AI Business Assistant for Indian Local Shops</h3>

<p align="center">
  Manage customer orders, inventory, billing and everyday shop operations through a local-first application with AI-assisted workflows and owner-controlled business actions.
</p>

<p align="center">
  <a href="https://vyapaar-agent-6b17adc4-nitish-pal-quadai.app.nitrocloud.ai/">Live Demo</a> ·
  <a href="https://github.com/Nitishxai/vyapaar-agent">Source Code</a> ·
  <a href="docs/MCP-TOOLS.md">MCP Tool Reference</a> ·
  <a href="docs/API-CONTRACTS.md">API Contracts</a>
</p>

---

## Hackathon Submission & Social Links

Built for the **Quad AI × NitroStack Community Hackathon**.

| Resource | Link |
|---|---|
| Live NitroCloud deployment | [Open Vyapaar Agent](https://vyapaar-agent-6b17adc4-nitish-pal-quadai.app.nitrocloud.ai/) |
| YouTube demo | [Watch the project walkthrough](https://youtu.be/2JCh08NjDVg?si=rgesqwAwizW-w9ub) |
| LinkedIn | [View project announcement](https://lnkd.in/p/ggCMhjie) |
| X (Twitter) | [View hackathon post](https://x.com/nitishxaioff/status/2130502177391292643?a=4Q3FgM0ExsVfpbSIV2o&s=19) |
| Source code | [GitHub repository](https://github.com/Nitishxai/vyapaar-agent) |

## The Problem

Many small retailers still manage customer orders, stock, payments and *Udhaar* (credit) using handwritten notes and manual checks. This can lead to incorrect totals, stock mistakes, missed repayments and limited visibility into daily business activity.

## Our Solution

**Vyapaar Agent** is a local-first retail operations platform with an AI-assisted order workflow and an MCP server built using **NitroStack 0.5.0**.

A shopkeeper can enter an order in Hindi, Hinglish or English. The application checks the product catalogue, calculates prices on the server, asks for explicit confirmation, manages stock reservations and supports a simulated payment and PDF invoice workflow. Owners can also manage inventory, customer credit and supplier reorder approvals from a dashboard.

> **Project principle:** Keep business-critical decisions deterministic and owner-controlled. AI can help interpret an order, but it does not decide prices, stock availability, payment status or database mutations.

## Product at a Glance

| Capability | What it does |
|---|---|
| AI-assisted order intake | Understands supported Hindi, Hinglish and English order requests using local Ollama, with deterministic catalogue fallback where supported |
| Inventory management | Create, search, update and manage products, SKUs, aliases and low-stock thresholds |
| Order safety | Creates priced drafts and requires explicit confirmation before reserving stock |
| Billing | Generates PDF invoices with clear simulated-payment labelling |
| Payment demo | Demonstrates a UPI-style payment flow without moving real money |
| Udhaar ledger | Tracks customer credit, repayments, limits and overdue balances |
| Supplier approvals | Prepares reorder drafts for owner approval; it does not purchase automatically |
| Business dashboard | Shows orders, inventory, customers, billing, ledger, agent activity, approvals and audit information |
| Agent activity | Stores execution runs and steps, with live event updates and reconnect support |
| Interactive demo | Provides isolated sample data that can be reset without changing owner data |

## See How It Works

1. **Enter an order** — for example, a customer requests products in Hindi or Hinglish.
2. **Match the catalogue** — the backend checks active products and reads prices from the database.
3. **Review the draft** — the customer or shopkeeper can review items and the calculated total.
4. **Confirm the order** — stock is reserved transactionally; unavailable quantities are rejected.
5. **Run the payment simulation** — the demo records a simulated payment outcome, not a real UPI transaction.
6. **Finalize and invoice** — the stock-finalization workflow deducts stock safely and the application can generate a PDF invoice.
7. **Manage the shop** — the owner reviews stock alerts, Udhaar balances, supplier reorder requests and business summaries.

## MCP: What We Built

Vyapaar Agent exposes business capabilities as **19 registered MCP tools** through NitroStack 0.5.0 using Streamable HTTP.

**MCP endpoint (local):** `http://127.0.0.1:3000/mcp`

| Tool group | Example tools | Purpose |
|---|---|---|
| System & agent activity | `get_server_info`, `get_agent_run` | Server information and persisted agent execution traces |
| Product & inventory | `list_products`, `get_product`, `search_item`, `check_stock`, `get_low_stock_products` | Catalogue lookup and stock checks |
| Inventory updates | `create_product`, `update_product`, `delete_product` | Controlled inventory management |
| Order workflow | `parse_customer_order`, `create_order_draft`, `get_order`, `confirm_order`, `release_order_reservation` | Parse, draft, confirm and release orders |
| Payment & finalization | `create_simulated_upi_payment`, `mark_payment_paid`, `mark_payment_failed`, `confirm_stock_deduction` | Simulated payment lifecycle and guarded stock finalization |

The MCP server connects AI-assisted order interpretation with deterministic business tools. Write operations have explicit validation, confirmation or authorization requirements where applicable.

See the complete schemas and authorization notes in [MCP-TOOLS.md](docs/MCP-TOOLS.md).

## Architecture

```text
                 Customer / Shopkeeper
                          |
                  React + TypeScript
                    Web Application
                          |
             +------------+------------+
             |                         |
         FastAPI APIs              NitroStack MCP
          /api/*                    /mcp
             |                         |
             +------------+------------+
                          |
                 Business Services
                          |
             +------------+------------+
             |            |            |
          Orders      Inventory     Billing
             |            |            |
             +------------+------------+
                          |
                     SQLite DB
                          |
             Local Ollama (optional)
             Order interpretation
```

**Important boundaries**
- SQLite is the implemented database for the current release.
- Ollama runs locally; the default model is `llama3.2:3b`.
- If local Ollama is unavailable, supported order parsing can use deterministic catalogue-based fallback.
- Prices and totals are calculated by the backend in integer paise.
- Stock reservations and finalization use database transactions and duplicate-operation safeguards.
- Demo data is stored separately from owner data.

More detail: [Architecture](docs/ARCHITECTURE.md) · [API Contracts](docs/API-CONTRACTS.md) · [Security](docs/SECURITY.md)

## Technology Stack

| Layer | Technology |
|---|---|
| MCP server | NitroStack 0.5.0 |
| Backend & APIs | Python 3.12, FastAPI, Starlette |
| Frontend | React 19, TypeScript, Vite |
| Local AI | Ollama — `llama3.2:3b` |
| Database | SQLite |
| PDF invoices | ReportLab |
| Authentication | Argon2id password hashing, HTTP-only sessions and CSRF protection |
| Tests & quality | pytest, Vitest, Oxlint |

## Run Locally

### Prerequisites

- Python **3.12** (`>=3.12,<3.13`)
- Node.js **20 or newer** and npm
- Optional: [Ollama](https://ollama.com) with `llama3.2:3b`

### 1. Clone the repository

```bash
git clone https://github.com/Nitishxai/vyapaar-agent.git
cd vyapaar-agent
```

### 2. Install dependencies

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
npm --prefix apps/web install
npm --prefix apps/web run build
```

**macOS / Linux**

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
npm --prefix apps/web install
npm --prefix apps/web run build
```

### 3. Configure environment

Copy `.env.example` to `.env` and review the values for your machine. Never commit `.env`, passwords, tokens or database files.

Example local configuration:

```dotenv
HOST=127.0.0.1
PORT=3000
MCP_TRANSPORT_TYPE=http
VYAPAAR_INVENTORY_DB_PATH=data/inventory.sqlite3
VYAPAAR_DEMO_MODE=true
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=llama3.2:3b
VYAPAAR_OWNER_USERNAME=owner
VYAPAAR_SESSION_TTL_SECONDS=28800
```

Set an owner password locally using the configuration supported by the application. Do not use example credentials for a public deployment.

### 4. Start the application

**Windows PowerShell**

```powershell
$env:HOST = "127.0.0.1"
$env:PORT = "3000"
$env:MCP_TRANSPORT_TYPE = "http"
$env:VYAPAAR_DEMO_MODE = "true"
.\.venv\Scripts\python.exe main.py
```

**macOS / Linux**

```bash
HOST=127.0.0.1 PORT=3000 MCP_TRANSPORT_TYPE=http VYAPAAR_DEMO_MODE=true .venv/bin/python main.py
```

Open the application at `http://127.0.0.1:3000`. The MCP endpoint is available at `http://127.0.0.1:3000/mcp`.

For frontend hot reload during development, run this in a second terminal:

```bash
npm --prefix apps/web run dev
```

## Try the Interactive Demo

1. Open the application and choose **Explore Interactive Demo** on the dashboard.
2. Confirm that the **DEMO WORKSPACE — SAMPLE DATA** banner is visible.
3. Open **Demo Order Chat** and try the sample order.
4. Review the generated draft and explicitly confirm the demo order.
5. Explore inventory, billing, Udhaar, approvals and audit views.
6. Use **Reset Demo Data** to restore the sample workspace.

The demo uses an isolated SQLite database. Its sample data does not modify the owner database.

## Safety, Privacy & Payment Scope

- **No real payments:** UPI is simulated for demonstration. No bank, UPI rail or payment gateway is connected.
- **No automatic purchasing:** supplier reorder requests remain drafts until an owner approves them.
- **Server-side pricing:** the backend reads product prices from the database; it does not trust browser-supplied totals.
- **Explicit order confirmation:** an order is not stock-reserved until confirmation.
- **Local-first AI:** order interpretation uses the configured local Ollama service; no paid cloud AI API is required by the local workflow.
- **Local security defaults:** the MCP server is designed to bind to loopback by default. Do not expose it publicly or to a LAN without reviewing and configuring the security controls.
- **SQLite deployment:** use a persistent volume for container deployments that need data to survive restarts. The current release is single-node SQLite, not a multi-instance PostgreSQL deployment.

Read [SECURITY.md](docs/SECURITY.md) before changing network exposure or deployment settings.

## Tests & Quality Checks

Run the checks from the repository root:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm --prefix apps/web test -- --run
npm --prefix apps/web run lint
npm --prefix apps/web run build
git diff --check
```

The current README records the following local verification results:
- Backend: **228 passed**
- Frontend: **70 tests passed** across 10 test files
- Frontend lint: **0 warnings, 0 errors**
- Frontend production build: **passed**

Test results can change as the project evolves. Run the commands above on the commit you are reviewing.

## Current Scope & Known Limitations

- The current implemented database is **SQLite**. PostgreSQL-based multi-business persistence is a future design, not part of this release.
- Payment processing is a **simulation only**.
- Direct MCP order parsing requires clear product, quantity and supported unit evidence. The browser demo has a separate sample-catalogue matching flow.
- The local-first configuration is the primary supported setup. Cloud deployments require correct host/origin allowlists, environment configuration and persistent storage planning.
- F15–F20 dual deployment and PostgreSQL architecture are roadmap items, not implemented features.

## Project Documentation

| Document | Description |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Application components and data flow |
| [MCP Tools](docs/MCP-TOOLS.md) | Registered MCP tools, inputs and authorization |
| [API Contracts](docs/API-CONTRACTS.md) | API behaviour, validation and workflow contracts |
| [Security](docs/SECURITY.md) | Local security boundaries and payment safeguards |
| [Decisions](docs/DECISIONS.md) | Key technical decisions |
| [Test Report](docs/TEST-REPORT.md) | Recorded verification evidence |

## Team

Built by **Team Vyapaar Agent** for the Quad AI NitroStack Community Hackathon.

- **Nitish Pal**
- **G Saive Rao**
- **Sudhanshu Kumar**

## Contributing

Contributions and constructive feedback are welcome. Please open an issue before making significant changes, and run the backend tests, frontend tests, lint and production build before submitting a pull request.

## License

This project is licensed under the [MIT License](LICENSE).
