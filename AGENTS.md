# OpsPilot — Agent & Engineering Guidelines

## Mandatory Reading
- Always read `SYSTEM_DESIGN.md` and `DESIGN.md` before modifying backend or frontend files.

## Architecture & Implementation Rules
1. **Pure Python Agent Loop**: Use pure Python for the tool-calling loop in `agent.py` (no LangChain, CrewAI, or heavy orchestration frameworks).
2. **Deterministic Guardrails**: Enforce ALL business rules deterministically in `tools.py`—never rely on the system prompt alone:
   - Auto-refunds are permitted **only** when `amount <= $100.00` and the order is return-eligible.
   - Refunds `> $100.00` must be blocked from auto-execution and routed to a `pending` row in the `escalations` table.
   - Return eligibility requires `status == "delivered"`, `is_final_sale == 0`, and delivery within `30` days.
   - Shipping address updates are permitted **only** when `status == "processing"`.
3. **Frontend Discipline**: Never show raw JSON by default in `static/index.html`; keep underlying tool-call JSON collapsed behind a subtle `"Inspect trace"` toggle on each Agent Activity row.
4. **Secrets Management**: Keep `GEMINI_API_KEY` in `.env` and load it via `python-dotenv`; never hardcode secrets in source files.
