import time
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from db import get_connection

AUTO_REFUND_LIMIT_USD = 100.00
RETURN_WINDOW_DAYS = 30


class LookupOrderInput(BaseModel):
    order_id: str = Field(..., min_length=1, description="Order ID, e.g. '1042'")


class CheckReturnEligibilityInput(BaseModel):
    order_id: str = Field(..., min_length=1, description="Order ID, e.g. '1042'")


class UpdateShippingAddressInput(BaseModel):
    order_id: str = Field(..., min_length=1, description="Order ID, e.g. '1028'")
    new_address: str = Field(..., min_length=5, description="Full updated shipping address")


class RequestRefundInput(BaseModel):
    order_id: str = Field(..., min_length=1, description="Order ID, e.g. '1040'")
    reason: str = Field(..., min_length=2, description="Customer reason for refund")


class EscalateToHumanInput(BaseModel):
    order_id: str = Field(..., min_length=1, description="Order ID, e.g. '1042'")
    reason: str = Field(..., min_length=2, description="Why human review is needed")
    proposed_action: str = Field(..., min_length=2, description="Recommended action for reviewer")


def _normalize_order_id(order_id: str) -> str:
    return order_id.strip().lstrip("#")


def _elapsed_ms(start: float) -> int:
    return max(1, round((time.perf_counter() - start) * 1000))


def _error_result(start: float, summary: str, guardrail_triggered: bool = False, data: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "ok": False,
        "summary": summary,
        "latency_ms": _elapsed_ms(start),
        "guardrail_triggered": guardrail_triggered,
        "data": data or {},
    }


def _evaluate_return_eligibility(order: dict[str, Any]) -> tuple[bool, str, int | None]:
    if order["status"] != "delivered":
        return False, f"Order #{order['order_id']} has status '{order['status']}' and has not been delivered.", None
    if int(order["is_final_sale"]) == 1:
        return False, f"Order #{order['order_id']} ({order['item_name']}) is marked final sale and cannot be returned.", None
    if not order["delivered_at"]:
        return False, f"Order #{order['order_id']} is missing a delivery timestamp.", None

    delivered_dt = datetime.fromisoformat(order["delivered_at"])
    if delivered_dt.tzinfo is None:
        delivered_dt = delivered_dt.replace(tzinfo=timezone.utc)
    days_since_delivery = (datetime.now(timezone.utc) - delivered_dt).days
    days_remaining = RETURN_WINDOW_DAYS - days_since_delivery

    if days_since_delivery > RETURN_WINDOW_DAYS:
        return (
            False,
            f"Order #{order['order_id']} was delivered {days_since_delivery} days ago, outside the {RETURN_WINDOW_DAYS}-day return window.",
            days_remaining,
        )

    return (
        True,
        f"Order #{order['order_id']} is eligible for return ({days_remaining} days remaining in the {RETURN_WINDOW_DAYS}-day window).",
        days_remaining,
    )


def lookup_order(order_id: str) -> dict[str, Any]:
    """Look up order details and any linked escalation ticket by order_id."""
    start = time.perf_counter()
    try:
        args = LookupOrderInput(order_id=order_id)
    except ValidationError as exc:
        return _error_result(start, f"Invalid order_id: {exc.errors()[0]['msg']}")

    oid = _normalize_order_id(args.order_id)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        if not row:
            return _error_result(start, f"Order #{oid} was not found.", data={"order_id": oid})

        order = dict(row)
        esc_row = conn.execute(
            "SELECT * FROM escalations WHERE order_id = ? ORDER BY created_at DESC LIMIT 1",
            (oid,),
        ).fetchone()
        escalation = dict(esc_row) if esc_row else None

        return {
            "ok": True,
            "summary": f"Found order #{oid} ({order['item_name']}, ${order['amount']:.2f}, status={order['status']}).",
            "latency_ms": _elapsed_ms(start),
            "guardrail_triggered": False,
            "data": {"order": order, "escalation": escalation},
        }
    finally:
        conn.close()


def check_return_eligibility(order_id: str) -> dict[str, Any]:
    """Check if an order is eligible for return (delivered, not final sale, within 30 days)."""
    start = time.perf_counter()
    try:
        args = CheckReturnEligibilityInput(order_id=order_id)
    except ValidationError as exc:
        return _error_result(start, f"Invalid order_id: {exc.errors()[0]['msg']}")

    oid = _normalize_order_id(args.order_id)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        if not row:
            return _error_result(start, f"Order #{oid} was not found.", data={"order_id": oid})

        order = dict(row)
        eligible, reason, days_remaining = _evaluate_return_eligibility(order)
        return {
            "ok": True,
            "summary": reason,
            "latency_ms": _elapsed_ms(start),
            "guardrail_triggered": not eligible,
            "data": {
                "order_id": oid,
                "eligible": eligible,
                "reason": reason,
                "days_remaining": days_remaining,
                "is_final_sale": bool(order["is_final_sale"]),
                "status": order["status"],
            },
        }
    finally:
        conn.close()


def update_shipping_address(order_id: str, new_address: str) -> dict[str, Any]:
    """Update shipping address only if the order status is 'processing'."""
    start = time.perf_counter()
    try:
        args = UpdateShippingAddressInput(order_id=order_id, new_address=new_address)
    except ValidationError as exc:
        return _error_result(start, f"Validation error: {exc.errors()[0]['msg']}")

    oid = _normalize_order_id(args.order_id)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        if not row:
            return _error_result(start, f"Order #{oid} was not found.", data={"order_id": oid})

        order = dict(row)
        if order["status"] != "processing":
            return _error_result(
                start,
                f"Guardrail blocked address update: Order #{oid} is '{order['status']}' (only 'processing' orders can be modified).",
                guardrail_triggered=True,
                data={"order_id": oid, "status": order["status"], "policy": "address_update_requires_processing"},
            )

        conn.execute(
            "UPDATE orders SET shipping_address = ? WHERE order_id = ?",
            (args.new_address.strip(), oid),
        )
        conn.commit()

        return {
            "ok": True,
            "summary": f"Updated shipping address for Order #{oid} to '{args.new_address.strip()}'.",
            "latency_ms": _elapsed_ms(start),
            "guardrail_triggered": False,
            "data": {"order_id": oid, "new_address": args.new_address.strip(), "status": "processing"},
        }
    finally:
        conn.close()


def request_refund(order_id: str, reason: str) -> dict[str, Any]:
    """Process an auto-refund if eligible and <= $100; otherwise block and create a pending escalation."""
    start = time.perf_counter()
    try:
        args = RequestRefundInput(order_id=order_id, reason=reason)
    except ValidationError as exc:
        return _error_result(start, f"Validation error: {exc.errors()[0]['msg']}")

    oid = _normalize_order_id(args.order_id)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        if not row:
            return _error_result(start, f"Order #{oid} was not found.", data={"order_id": oid})

        order = dict(row)
        if order["status"] == "refunded":
            return _error_result(
                start,
                f"Order #{oid} has already been refunded.",
                guardrail_triggered=True,
                data={"order_id": oid, "status": "refunded"},
            )

        eligible, eligibility_msg, _ = _evaluate_return_eligibility(order)
        if not eligible:
            return _error_result(
                start,
                f"Guardrail blocked refund: {eligibility_msg}",
                guardrail_triggered=True,
                data={"order_id": oid, "eligible": False, "reason": eligibility_msg},
            )

        amount = float(order["amount"])
        if amount <= AUTO_REFUND_LIMIT_USD:
            conn.execute("UPDATE orders SET status = 'refunded' WHERE order_id = ?", (oid,))
            conn.commit()
            return {
                "ok": True,
                "summary": f"Auto-refunded ${amount:.2f} for Order #{oid} ({order['item_name']}).",
                "latency_ms": _elapsed_ms(start),
                "guardrail_triggered": False,
                "data": {
                    "order_id": oid,
                    "refund_status": "refunded",
                    "amount_usd": amount,
                    "reason": args.reason,
                },
            }

        # Guardrail: > $100 requires human approval
        ticket_id = f"ESC-{oid}"
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        existing_esc = conn.execute(
            "SELECT * FROM escalations WHERE ticket_id = ? AND status = 'pending'",
            (ticket_id,),
        ).fetchone()
        if not existing_esc:
            conn.execute(
                """
                INSERT OR REPLACE INTO escalations (
                    ticket_id, order_id, reason, proposed_action, amount, status, created_at, resolved_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL)
                """,
                (
                    ticket_id,
                    oid,
                    f"Refund (${amount:.2f}) exceeds ${AUTO_REFUND_LIMIT_USD:.2f} auto-refund limit: {args.reason}",
                    f"Approve ${amount:.2f} refund for {order['item_name']}",
                    amount,
                    now_iso,
                ),
            )
            conn.commit()

        return {
            "ok": False,
            "summary": f"Guardrail triggered: Order #{oid} (${amount:.2f}) exceeds ${AUTO_REFUND_LIMIT_USD:.2f} limit. Created escalation {ticket_id} for human approval.",
            "latency_ms": _elapsed_ms(start),
            "guardrail_triggered": True,
            "data": {
                "ticket_id": ticket_id,
                "order_id": oid,
                "amount_usd": amount,
                "policy": f"refund_threshold_usd > {AUTO_REFUND_LIMIT_USD:.0f}",
                "requires_approval": True,
                "status": "pending",
            },
        }
    finally:
        conn.close()


def escalate_to_human(order_id: str, reason: str, proposed_action: str) -> dict[str, Any]:
    """Create a pending human escalation ticket for an order."""
    start = time.perf_counter()
    try:
        args = EscalateToHumanInput(order_id=order_id, reason=reason, proposed_action=proposed_action)
    except ValidationError as exc:
        return _error_result(start, f"Validation error: {exc.errors()[0]['msg']}")

    oid = _normalize_order_id(args.order_id)
    conn = get_connection()
    try:
        row = conn.execute("SELECT * FROM orders WHERE order_id = ?", (oid,)).fetchone()
        if not row:
            return _error_result(start, f"Order #{oid} was not found.", data={"order_id": oid})

        order = dict(row)
        ticket_id = f"ESC-{oid}"
        now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        conn.execute(
            """
            INSERT OR REPLACE INTO escalations (
                ticket_id, order_id, reason, proposed_action, amount, status, created_at, resolved_at
            ) VALUES (?, ?, ?, ?, ?, 'pending', ?, NULL)
            """,
            (ticket_id, oid, args.reason, args.proposed_action, float(order["amount"]), now_iso),
        )
        conn.commit()

        return {
            "ok": True,
            "summary": f"Created human escalation ticket {ticket_id} for Order #{oid}.",
            "latency_ms": _elapsed_ms(start),
            "guardrail_triggered": True,
            "data": {
                "ticket_id": ticket_id,
                "order_id": oid,
                "reason": args.reason,
                "proposed_action": args.proposed_action,
                "status": "pending",
            },
        }
    finally:
        conn.close()


TOOL_MAP = {
    "lookup_order": lookup_order,
    "check_return_eligibility": check_return_eligibility,
    "update_shipping_address": update_shipping_address,
    "request_refund": request_refund,
    "escalate_to_human": escalate_to_human,
}

TOOL_FUNCTIONS = list(TOOL_MAP.values())
