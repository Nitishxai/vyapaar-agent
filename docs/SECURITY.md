# Local security boundaries

Vyapaar Agent is designed to run on one trusted local machine. The MCP server
binds to `127.0.0.1` and rejects configured hosts other than `127.0.0.1` and
`localhost`. It disables CORS and applies strict Host and Origin checks before
dispatching HTTP requests. Host headers must use the configured MCP port;
browser Origins are limited to the Vite development origins on ports 5173 and
5174. The Vite proxy sends `/mcp` and `/api` requests to `127.0.0.1:3000`, so
the browser does not need cross-origin CORS access.

The legacy `/sse` and `/mcp/messages/` routes are disabled. Use Streamable HTTP
at `/mcp`.

NitroStack's HTTP transport also validates JSON request content types and
limits request bodies. Keep the MCP server on its loopback interface; this
project does not provide user authentication or authorization and is not
configured for LAN or public exposure.

Inventory SQL values are parameterized, and SQLite writes use transactions.
Database exceptions are logged locally and returned to clients as generic
database-access errors without exposing the configured filesystem path.
Order parsing contacts only the configured local Ollama endpoint and does not
write inventory data. Order creation, confirmation, release, and local payment
simulation use deterministic Python/SQLite operations; model output never
supplies prices, stock decisions, payment status, or database mutations.
Catalogue prices and payment amounts use integer paise. Confirmation,
reservation, payment state, and audit writes use serialized SQLite transactions.
Payment amounts come from the persisted confirmed order; browser amounts are
not accepted.

Payment actions are disabled unless the server is explicitly started with
`VYAPAAR_DEMO_MODE=true` (default: `false`). A cryptographically random
single-use action token is returned only when creating an authorized session;
only its hash is stored. The server validates the payment/order relationship,
action token, demo-mode setting, session expiry, and current order reservation
before recording a decision. Audit events do not include tokens. Payment
success does not change order state, consume reservations, or deduct inventory;
F08 owns stock finalization. The simulation makes no contact with UPI, banks,
payment providers, or other external payment services.

This local application does not implement customer accounts or durable
customer ownership. The payment action token is a capability for its associated
payment session, and loopback/Origin restrictions are the outer local boundary.
Do not expose the server to a LAN or public network.