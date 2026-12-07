# Vyapaar Agent — Hackathon Submission Summary

## Problem
Indian kirana and small retail stores rely on informal WhatsApp/verbal Hinglish orders, manual notebooks for Udhaar (customer credit), and ad-hoc stock checks — leading to pricing errors, overselling, forgotten credit repayments, and zero operational visibility.

## Solution
Vyapaar Agent is a **local-first, zero-budget (`₹0`), AI-powered retail operations system** built with Python 3.12, NitroStack 0.5.0 MCP, FastAPI, SQLite, React/TypeScript, and local Ollama (`llama3.2:3b`).

## Implemented Capabilities (F00–F14)
- **Inventory & Reservations (F01–F06):** Loopback-secured NitroStack MCP tools, integer-paise pricing, Hindi/Hinglish/English local Ollama order parsing, deterministic catalogue matching, and `BEGIN IMMEDIATE` stock reservations.
- **Simulated UPI, Stock Finalization & PDF Invoices (F07–F09):** Demo-mode payment simulation, atomic stock deduction, and ReportLab PDF invoices with token-gated downloads.
- **Owner Auth & Live Dashboard (F10):** Argon2-hashed owner login, HTTP-only session cookies, CSRF double-submit protection, and 9-section Owner Dashboard.
- **Agent Trace & Live SSE (F11):** Persistent `agent_runs`, `agent_steps`, and `stream_events` tables, correlation ID propagation, strict secret/PII redaction, `get_agent_run` MCP tool, and owner-authenticated `/api/events` SSE with SQLite `Last-Event-ID` reconnect recovery.
- **Supplier Reorder & Approvals (F12):** Low-stock reorder recommendations, purchase order drafts, owner approval/rejection with expiry and duplicate-decision protection.
- **Customer Udhaar & Credit Ledger (F13):** Customer credit limits, owner-approved debit entries, partial/full repayments, overdue tracking, and order reconciliation.
- **Business Intelligence (F14):** Deterministic SQLite + integer-paise daily/historical summary + optional local Ollama `llama3.2:3b` narrative.
