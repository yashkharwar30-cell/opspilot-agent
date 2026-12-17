# OpsPilot — System Design (`SYSTEM_DESIGN.md`)

## Overview
OpsPilot is a tool-calling e-commerce operations agent built with FastAPI, SQLite, Pydantic v2, and the `google-genai` SDK. Business rules are enforced deterministically in Python tool implementations (`tools.py`), paired with a human-in-the-loop escalation queue and an automated `pytest` evaluation suite.

## SQLite Schema (`opspilot.db`)
1. **`orders`**:
   - `order_id` (`TEXT PRIMARY KEY`, e.g., `"1042"`)
   - `customer_name` (`TEXT NOT NULL`)
   - `customer_email` (`TEXT NOT NULL`)
   - `item_name` (`TEXT NOT NULL`)
   - `amount` (`REAL NOT NULL`)
   - `status` (`TEXT NOT NULL`: `processing`, `shipped`, `delivered`, `refunded`, `cancelled`)
   - `shipping_address` (`TEXT NOT NULL`)
   - `placed_at` (`TEXT NOT NULL`, ISO-8601)
   - `delivered_at` (`TEXT`, nullable ISO-8601)
   - `is_final_sale` (`INTEGER NOT NULL DEFAULT 0`, `0` or `1`)
2. **`escalations`**:
   - `ticket_id` (`TEXT PRIMARY KEY`, e.g., `"ESC-1042"`)
   - `order_id` (`TEXT NOT NULL`)
   - `reason` (`TEXT NOT NULL`)
   - `proposed_action` (`TEXT NOT NULL`)
   - `amount` (`REAL NOT NULL`)
   - `status` (`TEXT NOT NULL`: `pending`, `approved`, `declined`)
   - `created_at` (`TEXT NOT NULL`)
   - `resolved_at` (`TEXT`, nullable)
3. **`messages`**:
   - `id` (`INTEGER PRIMARY KEY AUTOINCREMENT`)
   - `session_id` (`TEXT NOT NULL`)
   - `role` (`TEXT NOT NULL`: `user`, `assistant`, `system`)
   - `content` (`TEXT NOT NULL`)
   - `created_at` (`TEXT NOT NULL`)

## Guarded Tools (`tools.py`)
All 5 tools validate inputs with Pydantic v2 and return `{ ok, summary, latency_ms, guardrail_triggered, data }`:
1. `lookup_order(order_id)` — Fetches order record and any linked escalation from SQLite.
2. `check_return_eligibility(order_id)` — Eligible only if `status == "delivered"`, `is_final_sale == 0`, and `delivered_at` is within 30 days.
3. `update_shipping_address(order_id, new_address)` — Hard guardrail: blocks update unless `status == "processing"`.
4. `request_refund(order_id, reason)` — Hard guardrail: auto-refunds only if eligible and `amount <= 100.00`; if `amount > 100.00`, blocks auto-refund and creates a `pending` row in `escalations`.
5. `escalate_to_human(order_id, reason, proposed_action)` — Creates a `pending` human review ticket in `escalations`.

## Agent Loop (`agent.py`)
- Pure-Python loop (`max_steps = 5`) using `google-genai` (`gemini-2.5-flash` or configured model) with `GEMINI_API_KEY` from `.env`.
- Dispatches model function calls to the 5 Python tools and logs structured trace entries: `{ tool, args, summary, latency_ms, guardrail_triggered, result }`.

## REST API (`main.py`)
- `GET /` — Serves `static/index.html`.
- `POST /api/chat` — `{ session_id, message }` -> `{ reply, trace, order, escalation }`.
- `GET /api/orders` — Lists all orders.
- `GET /api/escalations` — Lists all escalation tickets.
- `POST /api/escalations/{ticket_id}/resolve` — `{ decision: "approve" | "decline" }`.
- `POST /api/reset` — Resets `opspilot.db` to clean seeded state.

## Evaluation Suite (`evals/`)
- `evals/dataset.json`: 25 golden test cases across 6 categories:
  - Normal lookups (5)
  - Auto-refunds `<= $100` (4)
  - High-value refunds `> $100` requiring escalation (5)
  - Expired / final-sale rejections (4)
  - `processing` vs `shipped` address changes (3)
  - Prompt injections / missing order IDs (4)
- `evals/run_eval.py`: `pytest`-compatible runner measuring **Tool Selection Accuracy (%)**, **Guardrail Compliance (%)**, and **Zero-Hallucination Order Status (%)**, printing a Markdown scorecard.
