# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

React, Vite, and TypeScript in `apps/web`; existing Python 3.12, NitroStack
0.5.0, MCP, and SQLite backend.

## Users

Small retail shop owners and staff who manage products and stock during
day-to-day shop operations.

## Product Purpose

Vyapaar Agent is a local-first retail business management agent. The Inventory
Management interface helps shop owners and staff maintain product records,
review stock levels, and identify products at or below their configured
low-stock threshold.

## Positioning

The interface uses the existing NitroStack MCP tools and local SQLite
persistence, keeping inventory data within the locally operated application.

## Operating Context

Users need to review the product catalogue, search for items, update stock,
maintain product details, and explicitly confirm permanent deletion. The web
interface runs locally and communicates with the existing MCP server.

## Capabilities and Constraints

- Use the existing seven MCP tools, including `get_server_info`.
- Preserve the existing backend modules, tool contracts, and SQLite data.
- Inventory deletion requires the backend's literal `confirmation: "DELETE"`.
- Local-first development; no paid services or external APIs.
- Do not add Billing or other future modules as part of this surface.

## Brand Commitments

Use the product name Vyapaar Agent. No logo, brand palette, or existing visual
system has been supplied.

## Evidence on Hand

The existing MCP tool contracts and local SQLite inventory implementation are
the source of truth for product fields, stock validation, low-stock status, and
delete confirmation.

## Product Principles

- Show persisted inventory state rather than invented or placeholder values.
- Make stock risk easy to spot and act on.
- Keep destructive actions explicit.
- Preserve local ownership of inventory data.
