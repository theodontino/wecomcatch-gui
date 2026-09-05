"""Tiered exception center for WCC triage segments.

The exception center (issue #3 in the v0.3.0 roadmap) unifies the four places
where the pipeline can fail or stall and exposes them as one navigable list
with consistent actions:

* ``needs_human``  — segments that need a teacher to disambiguate (重名,
  无法匹配, 历史学生, 多学生归属不清, 证据矛盾, handoff 失败).
* ``retryable``    — segments that the model couldn't decide but might be able
  to once a transient error clears (model_unavailable, model_not_configured,
  timeout, rate_limit, json_format, temp_path).
* ``trash``        — segments that the model or roster gate has judged to have
  no feedback value (ad, system notice, empty body, chitchat, exact duplicate,
  past student without a current roster hit). These can be hidden behind a
  ``trashed`` flag without ever deleting the underlying archive.
* ``system_blocking`` — segments or system events where the failure stops the
  whole batch (exchange root unwritable, protocol incompatible, database
  exception, unknown exception, concurrent task conflict).

The classification is intentionally read-only: it never moves a segment on its
own. All state changes go through ``set_segment_exception_state`` /
``bulk_set_segment_exception_state`` so the defer / trash / untrash actions
remain reversible and never touch the message archive.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Optional

from .gui_database import (
    bulk_set_segment_exception_state,
    list_triage_segments,
    set_segment_exception_state,
)


class ExceptionActionError(ValueError):
    """A requested exception action is unsafe for the current segment state.

    This is deliberately distinct from a missing segment / malformed request so
    the GUI can treat a single bad item as an isolated conflict instead of
    retrying or stopping an otherwise healthy batch.
    """

    def __init__(self, message: str, *, code: str = "exception_action_not_allowed"):
        super().__init__(message)
        self.code = code
        self.scope = "item"
        self.retryable = False


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

# Reason-code prefixes / values that we map into the four exception buckets.
# These are derived from existing triage / roster-gate / delivery reason
# codes; adding a new code is a one-line change here.
NEEDS_HUMAN_REASONS: frozenset[str] = frozenset(
    {
        "duplicate_exact_name",
        "ambiguous_context",
        "evidence_mismatch",
        "name_not_in_directory",
        "directory_conflict",
    }
)

RETRYABLE_REASONS: frozenset[str] = frozenset(
    {
        "model_failed:http_429",
        "model_failed:http_5",
        "model_failed:timeout",
        "model_failed:connection",
        "model_failed:invalid_json",
        "model_failed:invalid_output",
        "model_failed:invalid_message_reference",
        "model_failed:missing_evidence",
        "model_not_configured",
        "model_not_found",
        "model_disabled",
        "retryable_failure",
    }
)

TRASH_REASONS: frozenset[str] = frozenset(
    {
        "advertising",
        "system_notice",
        "empty_or_attachment",
        "generic_acknowledgement",
        "operational_notice",
        "name_not_in_directory",
        "past_student_archived",
        "past_message_without_current_student",
        "not_in_current_roster",
        "low_value",
    }
)

SYSTEM_BLOCKING_REASONS: frozenset[str] = frozenset(
    {
        "exchange_unwritable",
        "protocol_incompatible",
        "database_error",
        "concurrent_task_conflict",
        "unknown_error",
        "service_unavailable",
        "internal_error",
    }
)

# Segments whose status alone implies an exception bucket even without a
# matching reason code.
STATUS_TO_DEFAULT_CATEGORY: dict[str, str] = {
    "pending_alignment": "needs_human",
    "delivery_failed": "needs_human",
    "needs_triage": "retryable",
    "other_review": "needs_human",
    "retired_archived": "trash",
}

# Final / successful statuses never surface in the exception center.
TERMINAL_SEGMENT_STATUSES: frozenset[str] = frozenset(
    {"delivered", "handoff_published", "archived_only"}
)

VALID_CATEGORIES: frozenset[str] = frozenset(
    {"needs_human", "retryable", "trash", "system_blocking"}
)

CATEGORY_LABELS: dict[str, str] = {
    "needs_human": "需要你确认",
    "retryable": "可直接重试",
    "trash": "建议进入垃圾桶",
    "system_blocking": "系统级阻塞",
}

# Recommended action per category; surfaced in the UI alongside each row.
CATEGORY_RECOMMENDED_ACTION: dict[str, str] = {
    "needs_human": "选择唯一学生、对齐姓名或直接忽略",
    "retryable": "等待错误恢复后重新运行，或忽略",
    "trash": "确认无反馈价值后归档，可随时撤销",
    "system_blocking": "整批已停止；修复环境后逐条恢复",
}

# Stage label per category, used in the per-row exception badge.
CATEGORY_STAGE: dict[str, str] = {
    "needs_human": "人工处理例外",
    "retryable": "LLM 筛选 / 中转发布",
    "trash": "确定性初筛 / LLM 筛选",
    "system_blocking": "中转仓库 / 协议 / 数据库",
}


def _starts_with(code: str, prefix: str) -> bool:
    return code.startswith(prefix)


def _match_reason(reason: str, candidates: Iterable[str]) -> bool:
    if reason in candidates:
        return True
    for candidate in candidates:
        if candidate.endswith("*") and _starts_with(reason, candidate[:-1]):
            return True
    return False


def _categorize_reason(reason: str) -> Optional[str]:
    if _match_reason(reason, SYSTEM_BLOCKING_REASONS):
        return "system_blocking"
    if _match_reason(reason, NEEDS_HUMAN_REASONS):
        return "needs_human"
    if _match_reason(reason, RETRYABLE_REASONS):
        return "retryable"
    if _match_reason(reason, TRASH_REASONS):
        return "trash"
    return None


def classify_segment(segment: dict) -> str:
    """Map a single segment into one of the four exception buckets.

    The algorithm is: reason codes win, fall back to the segment's status.
    Trashed or deferred segments keep their original bucket (so the UI can
    filter by ``trashed`` / ``deferred`` flags without losing the bucket).
    """
    reasons = list(segment.get("reasonCodes") or [])
    for reason in reasons:
        bucket = _categorize_reason(reason)
        if bucket:
            return bucket
    status = segment.get("status") or ""
    if status in TERMINAL_SEGMENT_STATUSES:
        return "trash" if status == "archived_only" else "needs_human"
    return STATUS_TO_DEFAULT_CATEGORY.get(status, "needs_human")


def _is_retryable(segment: dict) -> bool:
    return classify_segment(segment) == "retryable"


# ---------------------------------------------------------------------------
# Listing
# ---------------------------------------------------------------------------


def list_exceptions(
    *,
    category: str = "",
    scope: str = "active",
    limit: int = 100,
    source_id: str = "",
    excluded_conversation_ids: set[str] | None = None,
) -> dict:
    """Return a structured exception list, summary counts, and category hints.

    ``scope`` accepts:
      - ``active``  (default): exclude trashed and deferred segments
      - ``trashed``: only segments the user has moved to trash
      - ``deferred``: only segments the user has deferred
      - ``all``     : everything that is not delivered
    """
    if scope not in {"active", "trashed", "deferred", "all"}:
        raise ValueError("scope must be active, trashed, deferred, or all")
    if category and category not in VALID_CATEGORIES:
        raise ValueError(f"category must be one of {sorted(VALID_CATEGORIES)}")
    safe_limit = max(1, min(int(limit), 200))

    candidates = list_triage_segments(source_id=source_id)
    excluded_conversation_ids = excluded_conversation_ids or set()
    rows = []
    counts: dict[str, int] = {key: 0 for key in VALID_CATEGORIES}
    matching_total = 0
    for segment in candidates:
        if segment.get("conversationId") in excluded_conversation_ids:
            continue
        status = segment.get("status") or ""
        if status in {"delivered", "handoff_published"} and scope != "all":
            continue
        deferred = segment.get("deferredAt")
        trashed = segment.get("trashedAt")
        if scope == "active" and (trashed or deferred):
            continue
        if scope == "trashed" and not trashed:
            continue
        if scope == "deferred" and not deferred:
            continue
        bucket = classify_segment(segment)
        counts[bucket] = counts.get(bucket, 0) + 1
        if category and bucket != category:
            continue
        matching_total += 1
        if len(rows) < safe_limit:
            rows.append(_render_exception_row(segment, bucket))
    rows.sort(key=lambda item: item["updatedAt"] or "", reverse=True)
    return {
        "scope": scope,
        "category": category or None,
        "counts": counts,
        "total": matching_total,
        "items": rows,
    }


def _render_exception_row(segment: dict, category: str) -> dict:
    delivery = segment.get("delivery") or {}
    delivery_error_code = delivery.get("errorCode") or ""
    primary_error_code = _primary_error_code(segment.get("reasonCodes") or [], delivery_error_code)
    deferred = bool(segment.get("deferredAt"))
    trashed = bool(segment.get("trashedAt"))
    return {
        "id": segment.get("id"),
        "category": category,
        "stage": CATEGORY_STAGE[category],
        "title": segment.get("conversationTitle") or "未命名会话",
        "conversationId": segment.get("conversationId"),
        "decision": segment.get("decision"),
        "status": segment.get("status"),
        "reasonCodes": list(segment.get("reasonCodes") or []),
        "errorCode": primary_error_code,
        "retryable": category == "retryable",
        "trashable": category in {"trash", "retryable"} and not deferred and not trashed,
        "deferrable": category in {"needs_human", "retryable"} and not deferred and not trashed,
        "recommendedAction": CATEGORY_RECOMMENDED_ACTION[category],
        "categoryLabel": CATEGORY_LABELS[category],
        "students": [
            {
                "id": item.get("id"),
                "name": item.get("name"),
                "studentId": item.get("studentId"),
            }
            for item in segment.get("students") or []
        ],
        "unmatchedStudentNames": list(segment.get("unmatchedStudentNames") or []),
        "messageCount": len(segment.get("messageIds") or []),
        "messageIds": list(segment.get("messageIds") or []),
        "deferredAt": segment.get("deferredAt"),
        "trashedAt": segment.get("trashedAt"),
        "deliveryErrorCode": delivery_error_code,
        "deliveryAttemptCount": delivery.get("attemptCount") or 0,
        "updatedAt": segment.get("updatedAt"),
        "createdAt": segment.get("createdAt"),
    }


def _primary_error_code(reason_codes: list, delivery_error_code: str) -> str:
    if delivery_error_code:
        return delivery_error_code
    if not reason_codes:
        return "unknown"
    preferred = [
        code
        for code in reason_codes
        if code.startswith("model_failed") or code in SYSTEM_BLOCKING_REASONS
    ]
    if preferred:
        return preferred[0]
    return reason_codes[0]


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


_ACTION_LABELS = {
    "defer": "暂缓",
    "resume": "恢复",
    "trash": "归档到垃圾桶",
    "restore": "移出垃圾桶",
}


def _normalized_segment_ids(segment_ids: Iterable[str]) -> list[str]:
    """Match the database bulk action's de-duplication and 200-item cap."""
    seen: list[str] = []
    for item in segment_ids:
        if not item:
            continue
        segment_id = str(item).strip()
        if not segment_id or segment_id in seen:
            continue
        seen.append(segment_id)
        if len(seen) >= 200:
            break
    return seen


def _validate_action(segment: dict, action: str) -> None:
    """Reject state/category combinations that the UI must never mutate."""
    category = classify_segment(segment)
    deferred = bool(segment.get("deferredAt"))
    trashed = bool(segment.get("trashedAt"))
    terminal = (segment.get("status") or "") in {"delivered", "handoff_published"}
    allowed = False
    reason = "当前状态不允许此操作"

    if action == "defer":
        allowed = (
            category in {"needs_human", "retryable"}
            and not deferred
            and not trashed
            and not terminal
        )
        if deferred:
            reason = "项目已经暂缓"
        elif trashed:
            reason = "已归档项目不能暂缓"
        elif category not in {"needs_human", "retryable"}:
            reason = "系统阻塞或垃圾桶项目不能暂缓"
        elif terminal:
            reason = "已发布项目不能暂缓"
    elif action == "resume":
        allowed = deferred
        if not deferred:
            reason = "项目当前没有暂缓状态"
    elif action == "trash":
        allowed = (
            category in {"trash", "retryable"} and not trashed and not deferred and not terminal
        )
        if trashed:
            reason = "项目已经在垃圾桶中"
        elif deferred:
            reason = "已暂缓项目请先恢复，再决定是否归档"
        elif category not in {"trash", "retryable"}:
            reason = "需要人工确认或系统阻塞项目不能直接归档"
        elif terminal:
            reason = "已发布项目不能归档"
    elif action == "restore":
        allowed = trashed
        if not trashed:
            reason = "项目当前没有垃圾桶状态"

    if not allowed:
        label = _ACTION_LABELS.get(action, "此操作")
        raise ExceptionActionError(f"无法{label}：{reason}")


def _validated_segments(
    segment_ids: Iterable[str], action: str, expected_source_id: str = ""
) -> list[str]:
    """Validate all existing IDs before a bulk mutation starts.

    Missing IDs retain the existing bulk API behavior (they are ignored by the
    database helper), while every existing ID is checked before any write so a
    mixed batch cannot partially apply.
    """
    normalized = _normalized_segment_ids(segment_ids)
    if not normalized:
        return normalized
    by_id = {item.get("id"): item for item in list_triage_segments(source_id=expected_source_id)}
    for segment_id in normalized:
        segment = by_id.get(segment_id)
        if segment is not None:
            _validate_action(segment, action)
    return normalized


def _validated_segment(segment_id: str, action: str, expected_source_id: str = "") -> str:
    segment = next(
        iter(list_triage_segments(segment_id=segment_id, source_id=expected_source_id)),
        None,
    )
    if segment is None:
        # Preserve the database helper's established 404 behavior.
        raise ValueError("triage segment not found")
    _validate_action(segment, action)
    return segment_id


def defer_segment(segment_id: str, *, expected_source_id: str = "") -> dict:
    """Mark a segment as deferred (暂缓). Reversible via ``resume_segment``."""
    return set_segment_exception_state(
        _validated_segment(segment_id, "defer", expected_source_id),
        deferred=True,
        expected_source_id=expected_source_id,
    )


def resume_segment(segment_id: str, *, expected_source_id: str = "") -> dict:
    """Clear the deferred flag (恢复)."""
    return set_segment_exception_state(
        _validated_segment(segment_id, "resume", expected_source_id),
        deferred=False,
        expected_source_id=expected_source_id,
    )


def trash_segment(segment_id: str, *, expected_source_id: str = "") -> dict:
    """Pause a segment in the trash while preserving its workflow status."""
    return set_segment_exception_state(
        _validated_segment(segment_id, "trash", expected_source_id),
        trashed=True,
        expected_source_id=expected_source_id,
    )


def restore_segment(segment_id: str, *, expected_source_id: str = "") -> dict:
    """Clear the trash flag and return to the preserved workflow status."""
    return set_segment_exception_state(
        _validated_segment(segment_id, "restore", expected_source_id),
        trashed=False,
        expected_source_id=expected_source_id,
    )


def defer_segments(segment_ids: list, *, expected_source_id: str = "") -> dict:
    return bulk_set_segment_exception_state(
        _validated_segments(segment_ids, "defer", expected_source_id),
        deferred=True,
        expected_source_id=expected_source_id,
    )


def resume_segments(segment_ids: list, *, expected_source_id: str = "") -> dict:
    return bulk_set_segment_exception_state(
        _validated_segments(segment_ids, "resume", expected_source_id),
        deferred=False,
        expected_source_id=expected_source_id,
    )


def trash_segments(segment_ids: list, *, expected_source_id: str = "") -> dict:
    return bulk_set_segment_exception_state(
        _validated_segments(segment_ids, "trash", expected_source_id),
        trashed=True,
        expected_source_id=expected_source_id,
    )


def restore_segments(segment_ids: list, *, expected_source_id: str = "") -> dict:
    return bulk_set_segment_exception_state(
        _validated_segments(segment_ids, "restore", expected_source_id),
        trashed=False,
        expected_source_id=expected_source_id,
    )


def find_retryable_segment_ids(segment_ids: Iterable[str]) -> list[str]:
    """Return only those segment ids that are safe to retry (category=retryable)."""
    by_id = {item.get("id"): item for item in list_triage_segments()}
    return [sid for sid in segment_ids if sid in by_id and _is_retryable(by_id[sid])]
