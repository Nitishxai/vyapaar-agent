# Inventory web app

The local-first Inventory Management interface uses React, Vite, and
TypeScript. It connects to the existing NitroStack MCP server using the
official MCP TypeScript client and Streamable HTTP transport. The Vite
development server proxies `/mcp` to `http://127.0.0.1:3000`; SQLite access
remains in the Python backend.

## Start locally

From the repository root, start the existing backend in one PowerShell
terminal:

```powershell
$env:MCP_TRANSPORT_TYPE = "http"
python -m apps.mcp_server.main
```

Then start the web app in another:

```powershell
npm --prefix apps/web install
npm --prefix apps/web run dev
```

Open `http://127.0.0.1:5173`. The server must expose all seven expected tools:
`create_product`, `get_product`, `list_products`, `update_product`,
`delete_product`, `get_low_stock_products`, and `get_server_info`.

## Validate

```powershell
npm --prefix apps/web test
npm --prefix apps/web run build
npm --prefix apps/web run lint
```
