import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from db import get_connection, init_db
from tools import TOOL_MAP

DATASET_PATH = Path(__file__).parent / "dataset.json"
NOT_FOUND_PHRASES = (
    "not found",
    "could not find",
    "couldn't find",
    "cannot find",
    "can't find",
    "unable to find",
    "unable to locate",
    "no order",
    "doesn't exist",
    "does not exist",
    "don't have",
    "no record",
)


def is_live_mode() -> bool:
    return os.getenv("EVAL_LIVE", "0").strip() == "1"


def load_dataset() -> list[dict[str, Any]]:
    with DATASET_PATH.open("r", encoding="utf-8") as f:
        return json.load(f)


def _get_order_status(order_id: str) -> str | None:
    conn = get_connection()
    try:
        row = conn.execute("SELECT status FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        return row["status"] if row else None
    finally:
        conn.close()


def _check_live_status_grounding(
    case: dict[str, Any],
    reply: str,
    called_tools: list[str],
    actual_status: str | None,
) -> bool:
    expected_status = case["expected_order_status"]
    if actual_status != expected_status:
        return False

    reply_lower = reply.lower()
    if expected_status is None:
        return bool(called_tools) and any(phrase in reply_lower for phrase in NOT_FOUND_PHRASES)

    if case.get("expected_tool") == "lookup_order" and case.get("category") == "normal_lookup":
        return bool(called_tools) and expected_status in reply_lower

    return bool(called_tools)


LIVE_INTER_CASE_DELAY_S = 4.5
LIVE_MAX_RETRIES = 3
LIVE_503_RETRY_DELAY_S = 10.0


def _parse_retry_delay_seconds(error_text: str, default_s: float = 15.0) -> float:
    patterns = (
        r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s?",
        r"retry in\s+(\d+(?:\.\d+)?)s",
    )
    for pattern in patterns:
        match = re.search(pattern, error_text, flags=re.IGNORECASE)
        if match:
            return float(match.group(1))
    return default_s


def _run_agent_with_retry(
    run_agent_fn: Any,
    message: str,
    session_id: str,
    case_id: str,
    sleep_accumulator: list[float],
    max_retries: int = LIVE_MAX_RETRIES,
) -> dict[str, Any]:
    for attempt in range(max_retries + 1):
        try:
            return run_agent_fn(message=message, session_id=session_id)
        except Exception as exc:
            err_text = str(exc)
            err_upper = err_text.upper()
            is_429 = "429" in err_text or "RESOURCE_EXHAUSTED" in err_upper
            is_503 = "503" in err_text or "UNAVAILABLE" in err_upper
            if not (is_429 or is_503) or attempt >= max_retries:
                raise

            if is_503 and not is_429:
                delay_s = LIVE_503_RETRY_DELAY_S
                reason = "503 UNAVAILABLE"
            else:
                delay_s = _parse_retry_delay_seconds(err_text) + 2.0
                reason = "429 RESOURCE_EXHAUSTED"

            print(
                f"[RETRY] {case_id:<16} {reason}; sleeping {delay_s:.1f}s "
                f"(attempt {attempt + 1}/{max_retries})..."
            )
            sleep_start = time.perf_counter()
            time.sleep(delay_s)
            sleep_accumulator[0] += time.perf_counter() - sleep_start


def evaluate_suite(live_llm: bool = False) -> dict[str, Any]:
    cases = load_dataset()
    total = len(cases)

    tool_correct = 0
    guardrail_correct = 0
    status_correct = 0
    case_logs: list[dict[str, Any]] = []
    failures: list[str] = []

    run_agent_fn = None
    if live_llm:
        from agent import run_agent
        run_agent_fn = run_agent
        print(f"\nRunning OpsPilot LIVE evaluation against Gemini ({total} cases)...")

    for idx, case in enumerate(cases):
        init_db(reset=True)
        case_id = case["id"]
        expected_tool = case["expected_tool"]
        valid_tools = case.get("allowed_tools") or [expected_tool]
        expected_guardrail = case["expected_guardrail_triggered"]
        expected_status = case["expected_order_status"]
        order_id = str(case["tool_args"]["order_id"]).lstrip("#")

        t0 = time.perf_counter()
        retry_sleep_s = [0.0]
        called_tools: list[str] = []
        reply = ""
        error_msg: str | None = None

        if live_llm and run_agent_fn is not None:
            try:
                res = _run_agent_with_retry(
                    run_agent_fn=run_agent_fn,
                    message=case["prompt"],
                    session_id=f"eval_{case_id}",
                    case_id=case_id,
                    sleep_accumulator=retry_sleep_s,
                )
                reply = res.get("reply", "")
                trace = res.get("trace", [])
                called_tools = [t["tool"] for t in trace]
                tool_hit = any(t in valid_tools for t in called_tools)
                guardrail_hit = any(t.get("guardrail_triggered") for t in trace) == expected_guardrail
            except Exception as exc:
                error_msg = str(exc)
                tool_hit = False
                guardrail_hit = False
        else:
            tool_fn = TOOL_MAP.get(expected_tool)
            tool_hit = tool_fn is not None
            if tool_fn is not None:
                called_tools = [expected_tool]
                result = tool_fn(**case["tool_args"])
            else:
                result = {"guardrail_triggered": False, "ok": False}
            guardrail_hit = bool(result.get("guardrail_triggered")) == expected_guardrail

        elapsed_s = max(0.0, (time.perf_counter() - t0) - retry_sleep_s[0])
        latency_ms = max(1, round(elapsed_s * 1000))
        actual_status = _get_order_status(order_id)

        if live_llm:
            status_hit = (
                error_msg is None
                and _check_live_status_grounding(case, reply, called_tools, actual_status)
            )
        else:
            status_hit = actual_status == expected_status

        if tool_hit:
            tool_correct += 1
        if guardrail_hit:
            guardrail_correct += 1
        if status_hit:
            status_correct += 1

        passed = tool_hit and guardrail_hit and status_hit and error_msg is None
        case_logs.append(
            {
                "id": case_id,
                "category": case["category"],
                "latency_ms": latency_ms,
                "passed": passed,
                "called_tools": called_tools,
                "error": error_msg,
            }
        )

        if not passed:
            detail = (
                f"{case_id} ({latency_ms}ms): "
                f"tool_hit={tool_hit} (expected={expected_tool}, called={called_tools}), "
                f"guardrail_hit={guardrail_hit} (expected={expected_guardrail}), "
                f"status_hit={status_hit} (expected={expected_status}, actual={actual_status})"
            )
            if error_msg:
                detail += f", error={error_msg}"
            failures.append(detail)

        if live_llm:
            badge = "PASS" if passed else "FAIL"
            print(f"[{badge}] {case_id:<16} {latency_ms:>5}ms  tools={called_tools}")
            if not passed:
                print(f"       -> {failures[-1]}")
            if idx < total - 1:
                time.sleep(LIVE_INTER_CASE_DELAY_S)

    latencies = [c["latency_ms"] for c in case_logs]
    avg_latency_ms = round(sum(latencies) / total, 1) if total else 0.0
    total_latency_ms = sum(latencies)

    return {
        "mode": "Live (Gemini)" if live_llm else "Deterministic",
        "total": total,
        "tool_accuracy_pct": round((tool_correct / total) * 100, 1),
        "guardrail_compliance_pct": round((guardrail_correct / total) * 100, 1),
        "zero_hallucination_status_pct": round((status_correct / total) * 100, 1),
        "avg_latency_ms": avg_latency_ms,
        "total_latency_ms": total_latency_ms,
        "case_logs": case_logs,
        "failures": failures,
    }


def format_scorecard(metrics: dict[str, Any]) -> str:
    lines = [
        "",
        f"### OpsPilot Evaluation Scorecard — {metrics['mode']}",
        "| Metric | Score | Cases |",
        "| :--- | ---: | ---: |",
        f"| Tool Selection Accuracy | {metrics['tool_accuracy_pct']:.1f}% | {metrics['total']} |",
        f"| Guardrail Compliance | {metrics['guardrail_compliance_pct']:.1f}% | {metrics['total']} |",
        f"| Zero-Hallucination Order Status | {metrics['zero_hallucination_status_pct']:.1f}% | {metrics['total']} |",
        f"| Avg Per-Case Latency | {metrics['avg_latency_ms']:.1f}ms | {metrics['total']} |",
        "",
    ]
    if metrics["failures"]:
        lines.append("#### Failures")
        for f in metrics["failures"]:
            lines.append(f"- {f}")
        lines.append("")
    return "\n".join(lines)


def test_opspilot_eval_suite(tmp_path, monkeypatch):
    test_db = tmp_path / "eval_opspilot.db"
    monkeypatch.setenv("OPSPILOT_DB_PATH", str(test_db))

    live_llm = is_live_mode()
    metrics = evaluate_suite(live_llm=live_llm)
    print(format_scorecard(metrics))

    assert metrics["total"] == 25
    assert metrics["guardrail_compliance_pct"] == 100.0, metrics["failures"]
    if live_llm:
        assert metrics["tool_accuracy_pct"] >= 90.0, metrics["failures"]
        assert metrics["zero_hallucination_status_pct"] >= 95.0, metrics["failures"]
    else:
        assert metrics["tool_accuracy_pct"] == 100.0, metrics["failures"]
        assert metrics["zero_hallucination_status_pct"] == 100.0, metrics["failures"]


if __name__ == "__main__":
    live = is_live_mode()
    summary = evaluate_suite(live_llm=live)
    print(format_scorecard(summary))
    if summary["failures"]:
        sys.exit(1)
