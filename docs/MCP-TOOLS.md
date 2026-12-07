# MCP Tools, Resources & Prompts Reference

Built with NitroStack 0.5.0 (`nitrostack==0.5.0`) on Streamable HTTP (`/mcp`). Tools accept top-level JSON fields and return JSON matching their Pydantic output schemas.

- **`tools/list`:** `19` registered tools (listed below)
- **`resources/list`:** `0` resources registered
- **`prompts/list`:** `0` prompts registered

## Registered MCP Tools (19)

| Tool | Input Schema (`fields`) | Classification | Authorization |
| --- | --- | --- | --- |
| `get_server_info` | `ServerInfoInput` (empty) | Read-only, Idempotent | Public |
| `get_agent_run` | `AgentRunLookupInput` (`run_id`) | Read-only, Idempotent | **Owner Auth (`authorize_mcp_owner`)** |
| `list_products` | `ProductListInput` (`include_inactive`, `category`) | Read-only, Idempotent | Public |
| `get_product` | `ProductLookupInput` (`product_id` or `sku`) | Read-only, Idempotent | Public |
| `get_low_stock_products` | `ProductListInput` (`include_inactive`, `category`) | Read-only, Idempotent | Public |
| `search_item` | `SearchItemInput` (`query`, `limit`) | Read-only, Idempotent | Public |
| `check_stock` | `CheckStockInput` (`product_id` or `sku`, `requested_quantity`, `requested_unit`) | Read-only, Idempotent | Public |
| `create_product` | `ProductCreateInput` (`name`, `sku`, `unit_price`, `stock_quantity`, `low_stock_threshold`, `unit`, `category`, `aliases`) | Write, Non-idempotent | **Owner Auth (`authorize_mcp_owner`)** |
| `update_product` | `ProductUpdateInput` (`product_id` + patch fields) | Write, Non-idempotent | **Owner Auth (`authorize_mcp_owner`)** |
| `delete_product` | `DeleteProductInput` (`product_id`, `confirmation="DELETE"`) | Destructive write, Non-idempotent | **Owner Auth (`authorize_mcp_owner`)** |
| `confirm_stock_deduction` | `ConfirmStockDeductionInput` (`order_id`, `payment_id`) | Write, Non-idempotent (F08 duplicate-guarded) | Actor-validated (`mcp`) + `PAID_SIMULATED` & reservation checks |
| `parse_customer_order` | `OrderInput` (`order_text`) | Read-only, Idempotent | Public (Ollama + deterministic fallback) |
| `create_order_draft` | `CreateOrderDraftInput` (`order_text`, `idempotency_key` UUID) | Write, Idempotent | Public (creates `draft` only; Ollama + deterministic fallback) |
| `get_order` | `OrderIdInput` (`order_id`) | Read-only, Idempotent | Public |
| `confirm_order` | `ConfirmOrderInput` (`order_id`, `confirmation="CONFIRM"`, `idempotency_key` UUID) | Write, Idempotent | Public (explicit confirmation required) |
| `release_order_reservation` | `ReleaseOrderReservationInput` (`order_id`, `idempotency_key` UUID) | Destructive write, Idempotent | Public |
| `create_simulated_upi_payment` | `CreateSimulatedPaymentInput` (`order_id`, `idempotency_key` UUID) | Write, Idempotent | Public (issues single-use `simulation_action_token`) |
| `mark_payment_paid` | `MarkPaymentInput` (`payment_id`, `simulation_action_token`) | Write, Non-idempotent | `VYAPAAR_DEMO_MODE=true` + single-use token |
| `mark_payment_failed` | `MarkPaymentInput` (`payment_id`, `simulation_action_token`) | Write, Non-idempotent | `VYAPAAR_DEMO_MODE=true` + single-use token |

## Notes
- `mark_payment_paid` records `PAID_SIMULATED` without deducting physical `stock_quantity`. Call `confirm_stock_deduction` afterwards to atomically deduct stock, release `stock_reservations`, record `ORDER_FINALIZED` in `stock_movements`, and transition the order to `paid`.
- Legacy SSE (`/sse`, `/mcp/messages`) is disabled (`404`) by `LocalTransportSecurityMiddleware`.
