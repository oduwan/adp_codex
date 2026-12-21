"""Bounded controller projections of already observed Personal facts."""
from __future__ import annotations

import re
from typing import TypedDict


class InvocationResult(TypedDict):
    status: str
    started_at_utc_ms: int
    ended_at_utc_ms: int
    elapsed_monotonic_seconds: float | None


class ControllerResult(TypedDict):
    status: str
    exit_code: int
    proposal: bool
    stage: str | None
    action: str | None
    foreground: str
    dispatch: str
    stop: str
    blocker: str | None
    next_step: str | None
    invocation: InvocationResult


_NEXT = {
    "CONTINUATION_AUTHORIZED": "REVIEW_EXECUTION_PREVIEW",
    "CONTINUATION_RETAINED": "REVIEW_EXECUTION_PREVIEW",
    "ACCEPTED_COMPLETION": "REVIEW_ORIGINAL_REPORT",
    "REPORTED": "OBSERVE_TRACK_STATUS",
    "NEXT_SCOPE_REQUIRED": "REVIEW_SUCCESSOR_SCOPE",
    "NEXT_PROPOSED": "REVIEW_SUCCESSOR_SCOPE",
    "NEXT_PROPOSED_RETAINED": "REVIEW_SUCCESSOR_SCOPE",
    "NEXT_ALREADY_ENROLLED": "RECONNECT_ORIGINAL_SUCCESSOR",
    "NEXT_ENROLLED_SCOPE_REVIEW_REQUIRED": "REVIEW_RUN_PREVIEW",
    "NOT_REQUIRED": "REVIEW_PRODUCT_PREVIEW",
    "PRODUCT_REVIEWED": "ASSESS_EXACT_MERGE",
    "MERGED_EXTERNALLY_VERIFIED": "REVIEW_PROJECT_ACCEPTANCE",
    "MERGED_DELEGATED_VERIFIED": "REVIEW_PROJECT_ACCEPTANCE",
    "LOCAL_DRAFT_CODE_REVIEWED": "REVIEW_PUBLICATION_PREVIEW",
    "PUBLISHED_UNACCEPTED": "REVIEW_PR_PREVIEW",
    "PR_PRESENT": "OBSERVE_PRODUCT_AND_CHECK_REQUIREMENTS",
    "WAITING_HUMAN_APPROVAL": "WAIT_FOR_EXPLICIT_DECISION",
    "AWAITING_ACCEPTANCE": "REVIEW_PROJECT_ACCEPTANCE",
    "NETWORK_UNRESOLVED": "RECONCILE_ORIGINAL_EFFECT",
    "NETWORK_ATTEMPT_STOPPED": "REVIEW_ORIGINAL_ATTEMPT_DISPOSITION",
    "REPORT_INTENT_UNADMITTED": "REVIEW_ORIGINAL_REPORT_INTENT",
}


def controller_result(report, exit_code, started_at, ended_at, elapsed) -> ControllerResult:
    """Keep process return, authority and an original attempt's stop independent."""
    status = report["status"]
    result = report["result"] if isinstance(report["result"], dict) else report
    if status == "RECONCILIATION_REQUIRED" and isinstance(result.get("result"), dict):
        result = result["result"]
    stages = report.get("stages") or ()
    last = stages[-1] if stages else {}
    attempt = result.get("effect_evidence") or result.get("facts") or result.get("settled_attempt") or last.get("effect_evidence")
    attempt = attempt if isinstance(attempt, dict) else {}
    permission = result.get("permission")
    permission = permission if isinstance(permission, dict) else {}
    next_blocker = result.get("next_blocker")
    next_blocker = next_blocker if isinstance(next_blocker, dict) else {}
    blocker = (report["blockers"][0]["code"] if report["blockers"] else
        permission.get("blocker") or next_blocker.get("reason"))
    proposal = False
    if status in ("NEXT_PROPOSED", "NEXT_PROPOSED_RETAINED"):
        # Composed retained NEXT can return exit 4 with its original decision pair.
        proposal = any(view.get("approval") is not None and view.get("setup_approval") is not None
            for view in (report, result))
    elif exit_code == 0:
        if status == "AWAITING_ACCEPTANCE":
            proposal = result.get("approval") is not None
        elif status in ("CONTINUATION_AUTHORIZED", "CONTINUATION_RETAINED"):
            proposal = (result.get("execution_preview") or {}).get("approval") is not None
        elif status in ("PROPOSED", "PREVIEW") or status.endswith("_PROPOSED"):
            proposal = report["approval"] is not None
    foreground = result.get("foreground", "UNKNOWN")
    stop = attempt.get("attempt_stop") or attempt.get("stop")
    if stop is None and (result.get("stopped") is True or last.get("stopped") is True):
        stop = "STOPPED"
    if foreground == "WORKER_ACTIVE":
        step = "WAIT_FOR_SAME_INVOCATION"
    elif blocker:
        step = attempt.get("next_decision") or result.get("next_decision") or permission.get("next_action") or "RESOLVE_BLOCKER"
    elif proposal:
        step = _NEXT.get(status, "REVIEW_EXACT_PROPOSAL")
    elif status == "ENROLLED" and report.get("command") == "apply":
        step = "REVIEW_RUN_PREVIEW"
    elif status == "COMPLETE" and any(row["native_issue"].get("next_decision") == "MANUAL_ISSUE_CLOSURE"
            for row in result.get("issues", ()) if "native_issue" in row):
        step = "MANUAL_ISSUE_CLOSURE"
    else:
        step = attempt.get("next_decision") or result.get("next_decision") or _NEXT.get(status) or permission.get("next_action")
    action = result.get("action") or last.get("action")
    return {"status": result.get("status", status) if status == "OBSERVED" else status,
        "exit_code": exit_code, "proposal": proposal, "stage": last.get("stage") or result.get("phase"),
        "action": action if isinstance(action, str) and re.fullmatch(r"[a-f0-9]{64}", action) else None,
        "foreground": foreground,
        "dispatch": attempt.get("dispatch") or "UNKNOWN", "stop": stop or "UNKNOWN", "blocker": blocker,
        "next_step": step, "invocation": {"status": "RETURNED", "started_at_utc_ms": started_at, "ended_at_utc_ms": ended_at,
            "elapsed_monotonic_seconds": elapsed if elapsed >= 0 else None}}


def invocation_timing(elapsed, records, projection, capture):
    """Expose the last bounded D2 spans and coverage without nested double counting."""
    intervals = []
    incomplete = False
    for row in records:
        start, duration = row["invocation_offset_seconds"], row["wall_seconds"]
        if start is None or duration is None or start < 0 or duration < 0 or start + duration > elapsed:
            incomplete = True
            continue
        intervals.append((start, start + duration))
    covered = end = 0.0
    for start, finish in sorted(intervals):
        covered += max(0.0, finish - max(end, start))
        end = max(end, finish)
    roots = [{"ordinal": row["root"], "operation": row["name"], "start_offset_seconds": row["invocation_offset_seconds"],
        "elapsed_seconds": row["wall_seconds"], "transport_calls": row["transport_calls"],
        "children": (row["spans"] or [])[-8:],
        "children_omitted": max(0, len(row["spans"] or []) - 8) + (row["span_records_dropped"] or 0)}
        for row in records[-8:]]
    totals = projection["completed"]
    lost = totals["completed_roots"] - len(roots)
    partial = incomplete or lost > 0 or bool(capture["dropped"] or capture["errors"] or capture["accounting_errors"])
    return {"clock": "INVOCATION_MONOTONIC", "observed_seconds": elapsed if elapsed >= 0 else None,
        "coverage": "PARTIAL" if partial else "OBSERVED_SCOPES", "covered_seconds": covered,
        "unassigned_seconds": max(0.0, elapsed - covered) if elapsed >= 0 else None,
        "roots_omitted": lost, "roots": roots, "completed_request_counts": {
            k: totals[k] for k in ("completed_roots", "request_attempts", "transport_calls", "adapter_only_records")},
        "observed_task_charge": projection["observed_task_charge"]}
