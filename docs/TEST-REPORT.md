# Vyapaar Agent — Test & Verification Report

## Automated Test Suites

1. **Python Backend & Integration Tests (`.\.venv\Scripts\python.exe -m pytest -q`)**
   - **Result:** `227 passed` (0 failed, 0 skipped)
   - **Coverage:** F01–F10 preserved + F11 (`test_agent_trace_f11.py`) + F12/F13/F14 (`test_f12_f13_f14.py`) + Interactive Demo (`test_demo_mode.py`) + Cloud Ollama config & deterministic fallback (`test_order_parser_cloud_fallback.py`).

2. **Frontend Unit & Component Tests (`npm --prefix apps/web test -- --run`)**
   - **Result:** `Test Files 10 passed (10)`, `Tests 70 passed (70)` (0 failed, 0 skipped)
   - **Coverage:** Customer chat, simulated payment, invoice PDF download, MCP adapters, Inventory dashboard, OwnerDashboard F11–F14, and Interactive Demo Workspace.

3. **Frontend Lint (`npm --prefix apps/web run lint`)**
   - **Result:** `0 errors`, `0 warnings` (`oxlint` on 37 files).

4. **Frontend TypeScript & Production Build (`npm --prefix apps/web run build`)**
   - **Result:** `tsc -b && vite build` succeeded cleanly, emitting `apps/web/dist/index.html`, CSS, and JS bundle.

5. **Live Browser & Streamable HTTP MCP Verification (Disposable SQLite)**
   - **Chrome CDP Demo Suite:** Passed end-to-end (`Explore Interactive Demo`, `Try sample order`, `Parse & Draft`, `Confirm Demo Order`, `Simulate Payment Success`, updated stock `30 -> 28`, PDF invoice verification, `409` out-of-stock block, mobile `390x844` layout, and owner/demo isolation) with `0` console errors.
   - **Streamable HTTP `/mcp` F08 Suite:** Passed `initialize` -> `check_stock` (`30`) -> `create_order_draft` -> `confirm_order` -> `mark_payment_paid` (`PAID_SIMULATED`) -> `confirm_stock_deduction` (`paid`, stock `28`), duplicate finalization rejection (`28`), failed payment rejection, and `500`-pack insufficient-stock rejection.

6. **Database & Git Integrity**
   - All tests ran against isolated disposable/temporary SQLite databases.
   - Original `data/inventory.sqlite3` and `data/backups/*` retain their exact pre-test SHA256 hashes.
   - Hosted NitroCloud deployment has not been executed or verified live yet.
