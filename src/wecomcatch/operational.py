"""Backward-compatible UI-facing operational lifecycle normalization."""

from __future__ import annotations

from .error_catalog import error_detail

_STATUS_MAP = {
    "queued": "running",
    "pending": "running",
    "running": "running",
    "complete": "succeeded",
    "completed": "succeeded",
    "done": "succeeded",
    "success": "succeeded",
    "partial": "partial",
    "failed": "failed",
    "error": "failed",
    "stopped": "stopped",
    "cancelled": "stopped",
    "canceled": "stopped",
    "recovering": "recovering",
    "interrupted": "partial",
    "unavailable": "unavailable",
    "idle": "idle",
}


def normalize_operational_status(status: object) -> str:
    return _STATUS_MAP.get(str(status or "").strip().lower(), "idle")


def operational_state(payload: dict) -> dict:
    status = normalize_operational_status(payload.get("status"))
    result = {
        "status": status,
        "phase": str(payload.get("phase") or ""),
        "progress": payload.get("progress"),
    }
    if status in {"failed", "partial", "stopped", "unavailable"} or payload.get("errorCode"):
        result["error"] = error_detail(
            str(payload.get("errorCode") or "operation_failed"),
            message=str(payload.get("error") or ""),
            retryable=status != "stopped",
        )
    return result


def public_task(task: dict) -> dict:
    return {**task, "operationalState": operational_state(task)}
