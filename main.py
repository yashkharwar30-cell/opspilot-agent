from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import run_agent
from db import get_connection, init_db

load_dotenv()

STATIC_DIR = Path(__file__).parent / "static"


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db(reset=False)
    yield


app = FastAPI(title="OpsPilot API", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatRequest(BaseModel):
    session_id: str = Field(default="default", min_length=1)
    message: str = Field(..., min_length=1)


class ResolveEscalationRequest(BaseModel):
    decision: Literal["approve", "decline", "approved", "declined"]


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _save_message(session_id: str, role: str, content: str) -> None:
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO messages (session_id, role, content, created_at) VALUES (?, ?, ?, ?)",
            (session_id, role, content, _now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


@app.get("/")
def serve_index():
    return FileResponse(STATIC_DIR / "index.html")


@app.post("/api/chat")
def chat(req: ChatRequest):
    _save_message(req.session_id, "user", req.message)
    try:
        result = run_agent(message=req.message, session_id=req.session_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Agent execution failed: {exc}") from exc

    _save_message(req.session_id, "assistant", result["reply"])
    return result


@app.get("/api/orders")
def list_orders():
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM orders ORDER BY order_id DESC").fetchall()
        return {"orders": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.get("/api/escalations")
def list_escalations():
    conn = get_connection()
    try:
        rows = conn.execute("SELECT * FROM escalations ORDER BY created_at DESC").fetchall()
        return {"escalations": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/escalations/{ticket_id}/resolve")
def resolve_escalation(ticket_id: str, req: ResolveEscalationRequest):
    normalized_decision = "approved" if req.decision in ("approve", "approved") else "declined"
    now_iso = _now_iso()

    conn = get_connection()
    try:
        esc_row = conn.execute("SELECT * FROM escalations WHERE ticket_id = ?", (ticket_id,)).fetchone()
        if not esc_row:
            raise HTTPException(status_code=404, detail=f"Escalation {ticket_id} not found")

        esc = dict(esc_row)
        conn.execute(
            "UPDATE escalations SET status = ?, resolved_at = ? WHERE ticket_id = ?",
            (normalized_decision, now_iso, ticket_id),
        )

        if normalized_decision == "approved":
            conn.execute(
                "UPDATE orders SET status = 'refunded' WHERE order_id = ?",
                (esc["order_id"],),
            )

        conn.commit()

        updated_esc = dict(conn.execute("SELECT * FROM escalations WHERE ticket_id = ?", (ticket_id,)).fetchone())
        updated_order = dict(conn.execute("SELECT * FROM orders WHERE order_id = ?", (esc["order_id"],)).fetchone())

        return {
            "ok": True,
            "ticket_id": ticket_id,
            "decision": normalized_decision,
            "escalation": updated_esc,
            "order": updated_order,
        }
    finally:
        conn.close()


@app.post("/api/reset")
def reset_database():
    init_db(reset=True)
    return {"ok": True, "message": "Database reset to clean seed state."}
