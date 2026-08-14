"""Incremental, evidence-backed conversation summaries and deterministic reports."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .gui_database import (
    GUI_DATABASE_PATH,  # noqa: F401 - retained patch seam for isolated databases
    latest_conversation_summary,
    list_conversation_summaries,
    save_conversation_summary,
    save_summary_report,
)
from .model_extraction import run_openai_compatible_summary
from .paths import DATABASE_PATH, EXPORTS_DIR  # noqa: F401 - DATABASE_PATH is an isolated test seam

SUMMARY_VERSION = "evidence-summary-v2"
REPORT_TIMEZONE = "Asia/Shanghai"
MAX_BATCH_CONVERSATIONS = 50
MAX_MESSAGES_PER_CHUNK = 120
MAX_CHARACTERS_PER_CHUNK = 24000


@contextmanager
def _connect_archive():
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


@contextmanager
def _connect_gui():
    connection = sqlite3.connect(GUI_DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


# Valid scopes for the "valid message pool" (issue #2). Each maps to a set of
# triage decisions that count as "valid" for summaries and reports.
VALID_SUMMARY_SCOPES: tuple[str, ...] = ("feedback_only", "important", "all")
SUMMARY_SCOPE_DECISIONS: dict[str, frozenset[str]] = {
    "feedback_only": frozenset({"student_related"}),
    "important": frozenset({"student_related", "other_important"}),
    "all": frozenset({"student_related", "other_important", "low_value", "uncertain"}),
}
SUMMARY_SCOPE_LABELS: dict[str, str] = {
    "feedback_only": "仅反馈相关",
    "important": "全部重要内容",
    "all": "完整会话",
}


def _normalize_scope(scope: str = "") -> str:
    # Calls from the pre-v2 Python API omitted scope and meant a complete
    # conversation.  GUI/API callers pass an explicit user-facing scope.
    if scope is None:
        return "all"
    if not scope:
        return "feedback_only"
    scope = str(scope).strip().lower()
    if scope not in VALID_SUMMARY_SCOPES:
        raise ValueError(f"summary scope must be one of {VALID_SUMMARY_SCOPES}")
    return scope


def _decisions_for_scope(scope: str) -> frozenset[str]:
    return SUMMARY_SCOPE_DECISIONS[_normalize_scope(scope)]


def _summarizable_decision_clause(scope: str, alias: str = "segments") -> tuple[str, list]:
    decisions = _decisions_for_scope(scope)
    placeholders = ",".join("?" for _ in decisions)
    return (
        f"AND {alias}.decision IN ({placeholders}) AND {alias}.trashed_at IS NULL",
        list(decisions),
    )


def _summarizable_segment_ids(scope: str, conversation_id: str = "") -> dict[str, str]:
    """Return {conversation_id: latest_segment_decision} for in-scope segments.

    Trashed and deferred segments are skipped so the pool only contains
    segments a teacher has not yet hidden from the active view.
    """
    decisions_clause, decisions_params = _summarizable_decision_clause(scope)
    conditions = [
        f"decision IN ({','.join('?' for _ in decisions_params)})",
        "trashed_at IS NULL",
        "deferred_at IS NULL",
    ]
    parameters: list = list(decisions_params)
    if conversation_id:
        conditions.append("conversation_id=?")
        parameters.append(conversation_id)
    with _connect_gui() as connection:
        rows = connection.execute(
            "SELECT conversation_id, decision, updated_at FROM triage_segments "
            f"WHERE {' AND '.join(conditions)}",
            parameters,
        ).fetchall()
    latest: dict[str, str] = {}
    for row in rows:
        cid = row["conversation_id"]
        if cid not in latest or (row["updated_at"] or "") > (latest.get(cid) or ""):
            latest[cid] = row["decision"]
    return {cid: latest[cid] for cid in latest}


def _eligible_message_ids(scope: str, conversation_id: str = "") -> set[str]:
    """Return message IDs in the current message-level summary pool."""
    normalized_scope = _normalize_scope(scope)
    if normalized_scope == "all":
        return set()
    decisions = _decisions_for_scope(normalized_scope)
    placeholders = ",".join("?" for _ in decisions)
    where = [
        f"decision IN ({placeholders})",
        "trashed_at IS NULL",
        "deferred_at IS NULL",
    ]
    params: list = list(decisions)
    if conversation_id:
        where.append("conversation_id=?")
        params.append(conversation_id)
    with _connect_gui() as connection:
        rows = connection.execute(
            "SELECT message_ids_json FROM triage_segments WHERE " + " AND ".join(where),
            params,
        ).fetchall()
    message_ids: set[str] = set()
    for row in rows:
        try:
            values = json.loads(row["message_ids_json"] or "[]")
        except (TypeError, ValueError):
            values = []
        message_ids.update(str(value) for value in values if value)
    return message_ids


def _excluded_message_ids(conversation_id: str = "") -> set[str]:
    """Return messages explicitly hidden by a teacher exception."""
    conditions = ["(trashed_at IS NOT NULL OR deferred_at IS NOT NULL)"]
    params: list = []
    if conversation_id:
        conditions.append("conversation_id=?")
        params.append(conversation_id)
    with _connect_gui() as connection:
        rows = connection.execute(
            "SELECT message_ids_json FROM triage_segments WHERE " + " AND ".join(conditions),
            params,
        ).fetchall()
    excluded: set[str] = set()
    for row in rows:
        try:
            values = json.loads(row["message_ids_json"] or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            values = []
        excluded.update(str(value) for value in values if value)
    return excluded


def list_summary_targets(limit: int = 250, scope: str = "feedback_only") -> list:
    """List conversations with a non-empty message-level summary pool.

    The default ``feedback_only`` scope hides conversations whose latest
    triage decision is ``low_value`` or ``uncertain``. ``important`` widens
    the pool to include ``other_important``; ``all`` includes every archived
    text message allowed by the conversation policy.
    """
    normalized_scope = _normalize_scope(scope)
    heads = {
        item["conversationId"]: item
        for item in list_conversation_summaries(latest_only=True, scope=normalized_scope)
    }
    if normalized_scope == "all":
        for item in list_conversation_summaries(latest_only=True, scope="legacy_all"):
            heads.setdefault(item["conversationId"], item)
    with _connect_archive() as connection:
        rows = connection.execute(
            """SELECT state.id, state.title, state.subtitle, state.message_count,
                      state.last_archived_at, last_seen_at,
                      MAX(messages.sequence_order) AS last_sequence,
                      SUM(CASE WHEN TRIM(COALESCE(messages.content, '')) <> '' THEN 1 ELSE 0 END)
                          AS text_message_count,
                      MAX(COALESCE(messages.sent_at, messages.created_at)) AS last_message_at
               FROM conversation_current_state state
               LEFT JOIN messages ON messages.conversation_id=state.id
               WHERE state.is_filtered=0 AND state.archive_status IN ('complete', 'client_limit')
               GROUP BY state.id
               ORDER BY COALESCE(state.last_archived_at, state.last_seen_at) DESC
               LIMIT ?""",
            (max(1, min(int(limit), 500) * 4),),
        ).fetchall()
    targets = []
    for row in rows:
        item = dict(row)
        head = heads.get(item["id"])
        watermark = int(head["lastSequence"]) if head else -1
        raw_latest_sequence = item.get("last_sequence")
        eligible_ids = _eligible_message_ids(normalized_scope, item["id"])
        total_messages = int(item.get("text_message_count") or 0)
        in_scope = (
            bool(eligible_ids)
            if normalized_scope != "all"
            else raw_latest_sequence is not None and total_messages > 0
        )
        if not in_scope:
            continue
        decision = None
        if normalized_scope != "all":
            decision = _summarizable_segment_ids(normalized_scope, item["id"]).get(item["id"])
        targets.append(
            {
                "conversationId": item["id"],
                "conversationTitle": item.get("title") or "",
                "subtitle": item.get("subtitle"),
                "messageCount": int(item.get("message_count") or 0),
                "lastMessageAt": item.get("last_message_at"),
                "lastArchivedAt": item.get("last_archived_at"),
                "watermarkSequence": watermark,
                "newMessageCount": sum(
                    message["sequence_order"] > watermark
                    for message in _conversation_messages(item["id"], normalized_scope)
                ),
                "eligibleMessageCount": (
                    len(eligible_ids) if normalized_scope != "all" else total_messages
                ),
                "summary": head,
                "scope": normalized_scope,
                "inScope": in_scope,
                "decision": decision,
                "feedbackUse": "feedback_relevant"
                if decision == "student_related"
                else "operational_signal"
                if decision == "other_important"
                else None,
            }
        )
    return targets


def incremental_summary_plan(
    conversation_id: str,
    force: bool = False,
    start_date: str = "",
    scope: str | None = None,
    end_date: str = "",
    focus: str = "",
    build_id: str = "",
) -> dict:
    normalized_scope = _normalize_scope(scope)
    messages = _conversation_messages(conversation_id, normalized_scope)
    if not messages:
        title = _conversation_title(conversation_id)
        return {
            "conversationId": conversation_id,
            "conversationTitle": title,
            "previousSummary": "",
            "previousSummaryId": None,
            "invalidationReason": None,
            "messages": [],
            "pendingMessageCount": 0,
            "eligibleMessageCount": 0,
            "remainingMessageCount": 0,
            "estimatedChunkCount": 0,
            "baselineStartDate": start_date or None,
            "endDate": end_date or None,
            "scope": normalized_scope,
            "focus": focus or None,
            "chunkFingerprint": _fingerprint([]),
            "cumulativeFingerprint": _fingerprint([]),
            "poolFingerprint": _fingerprint([]),
            "summaryVersion": SUMMARY_VERSION,
        }
    head = latest_conversation_summary(conversation_id, normalized_scope, build_id=build_id)
    if head is None and normalized_scope == "all":
        # Preserve the watermark of summaries written before scope-aware v2.
        head = latest_conversation_summary(conversation_id, "legacy_all", build_id=build_id)
    invalidation_reason = None
    start_sequence = -1
    previous_summary = ""
    previous_summary_id = None
    if head and not force:
        prefix = [item for item in messages if item["sequence_order"] <= head["lastSequence"]]
        if _fingerprint(prefix) != head["cumulativeFingerprint"]:
            invalidation_reason = "archived_message_history_changed"
        elif head["summaryVersion"] != SUMMARY_VERSION:
            invalidation_reason = "summary_version_changed"
        else:
            start_sequence = head["lastSequence"]
            previous_summary = head["summary"]
            previous_summary_id = head["id"]
    elif head and force:
        invalidation_reason = "forced_rebuild"

    pending = [item for item in messages if item["sequence_order"] > start_sequence]
    eligible_messages = list(messages)
    if start_date and end_date:
        try:
            if date.fromisoformat(start_date) > date.fromisoformat(end_date):
                raise ValueError("summary start date must not be after end date")
        except ValueError as error:
            if "must not" in str(error):
                raise
            raise ValueError("summary dates must use YYYY-MM-DD") from error
    # A start date establishes an initial baseline. Once a head exists, applying
    # it again could advance the watermark past an unprocessed message.
    if start_date and (head is None or force):
        try:
            baseline_date = date.fromisoformat(start_date)
        except ValueError as error:
            raise ValueError("summary start date must use YYYY-MM-DD") from error
        eligible_messages = [
            item
            for item in eligible_messages
            if _message_day(item) is None or _message_day(item) >= baseline_date
        ]
        pending = [
            item
            for item in pending
            if _message_day(item) is None or _message_day(item) >= baseline_date
        ]
    if end_date:
        try:
            upper_date = date.fromisoformat(end_date)
        except ValueError as error:
            raise ValueError("summary end date must use YYYY-MM-DD") from error
        eligible_messages = [
            item
            for item in eligible_messages
            if _message_day(item) is None or _message_day(item) <= upper_date
        ]
        # The durable cursor is sequence based, while client timestamps are not
        # guaranteed to be monotonic.  Only process a contiguous pending prefix;
        # otherwise a later sequence inside the date window could advance the
        # cursor past an earlier, still-unprocessed sequence.
        bounded_pending = []
        for item in pending:
            item_day = _message_day(item)
            if item_day is not None and item_day > upper_date:
                break
            bounded_pending.append(item)
        pending = bounded_pending
    chunks = _partition_chunks(pending)
    chunk = chunks[0] if chunks else []
    cumulative = [
        item
        for item in messages
        if not chunk or item["sequence_order"] <= chunk[-1]["sequence_order"]
    ]
    return {
        "conversationId": conversation_id,
        "conversationTitle": _conversation_title(conversation_id),
        "previousSummary": previous_summary,
        "previousSummaryId": previous_summary_id,
        "invalidationReason": invalidation_reason,
        "messages": chunk,
        "pendingMessageCount": len(pending),
        "eligibleMessageCount": len(eligible_messages),
        "remainingMessageCount": max(0, len(pending) - len(chunk)),
        "estimatedChunkCount": len(chunks),
        "baselineStartDate": start_date or None,
        "endDate": end_date or None,
        "scope": normalized_scope,
        "focus": focus or None,
        "chunkFingerprint": _fingerprint(chunk),
        "cumulativeFingerprint": _fingerprint(cumulative),
        "poolFingerprint": _fingerprint(messages),
        "summaryVersion": SUMMARY_VERSION,
    }


def summarize_incremental_conversation(
    conversation_id: str,
    settings: dict,
    acknowledge_external_data: bool,
    force: bool = False,
    start_date: str = "",
    scope: str | None = None,
    end_date: str = "",
    focus: str = "",
    keychain=None,
    build_id: str = "",
    defer_commit: bool = False,
) -> dict:
    legacy_scope_call = scope is None
    plan = incremental_summary_plan(
        conversation_id,
        force=force,
        start_date=start_date,
        scope=scope,
        end_date=end_date,
        focus=focus,
        build_id=build_id,
    )
    if not plan["messages"]:
        return {"status": "unchanged", "conversationId": conversation_id, "plan": plan}
    extracted = run_openai_compatible_summary(
        settings,
        plan["previousSummary"],
        plan["messages"],
        acknowledge_external_data,
        focus=focus,
        keychain=keychain,
    )
    first = plan["messages"][0]
    last = plan["messages"][-1]
    summary = save_conversation_summary(
        {
            "conversationId": conversation_id,
            "conversationTitle": plan["conversationTitle"],
            "summary": extracted["summary"],
            "deltaSummary": extracted["deltaSummary"],
            "sourceMessageIds": [item["id"] for item in plan["messages"]],
            "evidence": extracted["evidence"],
            "firstSequence": first["sequence_order"],
            "lastSequence": last["sequence_order"],
            "firstMessageAt": first.get("sent_at") or first.get("created_at"),
            "lastMessageAt": last.get("sent_at") or last.get("created_at"),
            "chunkFingerprint": plan["chunkFingerprint"],
            "cumulativeFingerprint": plan["cumulativeFingerprint"],
            "previousSummaryId": plan["previousSummaryId"],
            "modelProvider": "openai-compatible",
            "modelName": settings.get("model") or "",
            "modelVersion": "configured",
            "summaryVersion": SUMMARY_VERSION,
            "scope": "legacy_all" if legacy_scope_call else plan["scope"],
            "focus": plan.get("focus"),
            "poolFingerprint": plan["poolFingerprint"],
            "valuableFragments": extracted.get("valuableFragments") or [],
            "candidateActions": extracted.get("candidateActions") or [],
            "directionCounts": _direction_counts(plan["messages"]),
            "buildId": build_id or None,
            "isCommitted": not defer_commit,
        }
    )
    return {
        "status": "summarized",
        "conversationId": conversation_id,
        "summary": summary,
        "remainingMessageCount": plan["remainingMessageCount"],
        "invalidationReason": plan["invalidationReason"],
    }


def generate_period_report(
    period_type: str, anchor_date: str, scope: str = "feedback_only"
) -> dict:
    start_date, end_date = _period_dates(period_type, anchor_date)
    timezone = ZoneInfo(REPORT_TIMEZONE)
    start = datetime.combine(start_date, time.min, timezone)
    end = datetime.combine(end_date, time.min, timezone)
    versions = []
    normalized_scope = _normalize_scope(scope)
    all_versions = list_conversation_summaries(latest_only=False, scope=normalized_scope)
    by_id = {item["id"]: item for item in all_versions}
    active_ids = set()
    for head in list_conversation_summaries(latest_only=True, scope=normalized_scope):
        current = head
        while current and current["id"] not in active_ids:
            active_ids.add(current["id"])
            current = by_id.get(current.get("previousSummaryId"))
    for item in all_versions:
        if item["id"] not in active_ids:
            continue
        timestamp = _parse_timestamp(item.get("lastMessageAt"), timezone)
        allowed_ids = (
            set(item.get("sourceMessageIds") or [])
            if normalized_scope == "all"
            else _eligible_message_ids(normalized_scope, item["conversationId"])
        )
        source_ids = set(item.get("sourceMessageIds") or [])
        if timestamp and start <= timestamp < end and source_ids and source_ids <= allowed_ids:
            versions.append(item)
    legacy_versions = []
    if normalized_scope in VALID_SUMMARY_SCOPES:
        # Historical complete-session summaries remain visible, but are explicitly
        # labeled so they cannot be mistaken for feedback-scoped output.
        for item in list_conversation_summaries(latest_only=False, scope="legacy_all"):
            timestamp = _parse_timestamp(item.get("lastMessageAt"), timezone)
            allowed_ids = (
                set(item.get("sourceMessageIds") or [])
                if normalized_scope == "all"
                else _eligible_message_ids(normalized_scope, item["conversationId"])
            )
            if (
                timestamp
                and start <= timestamp < end
                and allowed_ids.intersection(item.get("sourceMessageIds") or [])
            ):
                legacy_versions.append(item)
    versions.sort(
        key=lambda item: (item.get("lastMessageAt") or "", item["conversationTitle"], item["id"])
    )
    source_fingerprint = hashlib.sha256(
        "\n".join(
            [
                *(item["id"] for item in versions),
                *(f"legacy:{item['id']}" for item in legacy_versions),
            ]
        ).encode("utf-8")
    ).hexdigest()
    label = "日报" if period_type == "daily" else "周报"
    title = f"企微会话{label} · {start_date.isoformat()}"
    lines = [f"# {title}", "", f"统计区间：{start.isoformat()} — {end.isoformat()}", ""]
    candidate_actions = [
        action for item in versions for action in (item.get("candidateActions") or [])
    ]
    if candidate_actions:
        lines.extend(["## 跨会话候选待办", ""])
        for action in candidate_actions:
            text = action.get("action") or action.get("text") or ""
            if not text:
                continue
            evidence = action.get("evidence") or []
            refs = ", ".join(
                str(evidence_item.get("messageId") or "")
                for evidence_item in evidence
                if evidence_item.get("messageId")
            )
            details = " / ".join(
                value
                for value in (
                    action.get("responsibleParty"),
                    action.get("dueAt"),
                )
                if value
            )
            suffix = "".join(
                [f"（{details}）" if details else "", f"（证据：{refs}）" if refs else ""]
            )
            lines.append(f"- {text}{suffix}")
        lines.append("")
    if not versions:
        lines.append("本周期没有新的增量摘要。")
    else:
        for item in versions:
            lines.extend(
                [
                    f"## {item['conversationTitle']}",
                    "",
                    item["deltaSummary"],
                    "",
                    f"- 摘要版本：`{item['id']}`",
                    f"- 消息范围：{item.get('firstMessageAt') or '未知'} — {item.get('lastMessageAt') or '未知'}",
                    f"- 来源消息：{', '.join(item['sourceMessageIds'])}",
                    "",
                ]
            )
    if legacy_versions:
        lines.extend(["## 旧版完整会话逻辑（仅供回看）", ""])
        for item in legacy_versions:
            lines.extend([f"### {item['conversationTitle']}", "", item["deltaSummary"], ""])
    content = "\n".join(lines).rstrip() + "\n"
    return save_summary_report(
        {
            "periodType": period_type,
            "periodStart": start.isoformat(),
            "periodEnd": end.isoformat(),
            "timezone": REPORT_TIMEZONE,
            "title": title,
            "contentMarkdown": content,
            "summaryIds": [item["id"] for item in [*versions, *legacy_versions]],
            "sourceFingerprint": source_fingerprint,
            "scope": normalized_scope,
        }
    )


def export_summary_report(report: dict) -> dict:
    output_dir = EXPORTS_DIR / "reports"
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"wecomcatch-{report['periodType']}-{report['periodStart'][:10]}-{report['id']}"
    markdown_path = output_dir / f"{stem}.md"
    json_path = output_dir / f"{stem}.json"
    markdown_path.write_text(report["contentMarkdown"], encoding="utf-8")
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"markdownPath": str(markdown_path), "jsonPath": str(json_path)}


def _conversation_messages(conversation_id: str, scope: str = "all") -> list:
    with _connect_archive() as connection:
        rows = connection.execute(
            """SELECT id, sequence_order, sent_at, created_at, sender, direction, content
               FROM messages
               WHERE conversation_id=? AND TRIM(COALESCE(content, '')) <> ''
                 AND EXISTS (
                   SELECT 1 FROM conversation_current_state state
                   WHERE state.id=messages.conversation_id AND state.is_filtered=0
                     AND state.archive_status IN ('complete', 'client_limit')
                 )
               ORDER BY sequence_order, created_at, id""",
            (conversation_id,),
        ).fetchall()
    messages = [dict(row) for row in rows]
    normalized_scope = _normalize_scope(scope)
    if normalized_scope != "all":
        allowed = _eligible_message_ids(normalized_scope, conversation_id)
        messages = [item for item in messages if item["id"] in allowed]
    return messages


def _conversation_title(conversation_id: str) -> str:
    with _connect_archive() as connection:
        row = connection.execute(
            "SELECT title FROM conversation_current_state WHERE id=?", (conversation_id,)
        ).fetchone()
    if row is None:
        raise ValueError("conversation not found")
    return row[0] or ""


def _bounded_chunk(messages: list) -> list:
    chunk = []
    character_count = 0
    first_day = _message_day(messages[0]) if messages else None
    for item in messages:
        size = len(str(item.get("content") or ""))
        if chunk and (
            len(chunk) >= MAX_MESSAGES_PER_CHUNK
            or character_count + size > MAX_CHARACTERS_PER_CHUNK
            or (first_day is not None and _message_day(item) != first_day)
        ):
            break
        chunk.append(item)
        character_count += size
    return chunk


def _partition_chunks(messages: list) -> list:
    chunks = []
    remaining = messages
    while remaining:
        chunk = _bounded_chunk(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining = remaining[len(chunk) :]
    return chunks


def _message_day(item: dict):
    value = item.get("sent_at") or item.get("created_at")
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    timezone = ZoneInfo(REPORT_TIMEZONE)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone)
    return parsed.astimezone(timezone).date()


def _fingerprint(messages: list) -> str:
    canonical = "\n".join(
        json.dumps(
            {
                "id": item["id"],
                "sequence": item["sequence_order"],
                "sentAt": item.get("sent_at"),
                "sender": item.get("sender"),
                "direction": item.get("direction") or "unknown",
                "content": item.get("content") or "",
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for item in messages
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _direction_counts(messages: list) -> dict:
    counts = {"incoming": 0, "outgoing": 0, "unknown": 0}
    for item in messages:
        direction = item.get("direction") or "unknown"
        counts[direction if direction in counts else "unknown"] += 1
    return counts


def _period_dates(period_type: str, anchor_date: str) -> tuple[date, date]:
    try:
        anchor = date.fromisoformat(anchor_date)
    except ValueError as error:
        raise ValueError("anchor date must use YYYY-MM-DD") from error
    if period_type == "daily":
        return anchor, anchor + timedelta(days=1)
    if period_type == "weekly":
        start = anchor - timedelta(days=anchor.weekday())
        return start, start + timedelta(days=7)
    raise ValueError("period type must be daily or weekly")


def _parse_timestamp(value: str, timezone: ZoneInfo):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone)
    return parsed.astimezone(timezone)
