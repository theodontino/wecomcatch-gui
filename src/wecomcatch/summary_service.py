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

SUMMARY_VERSION = "incremental-v1"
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


def list_summary_targets(limit: int = 250, scope: str = "feedback_only") -> list:
    """List conversations whose latest in-scope segment has feedback value.

    The default ``feedback_only`` scope hides conversations whose latest
    triage decision is ``low_value`` or ``uncertain``. ``important`` widens
    the pool to include ``other_important``; ``all`` returns every
    conversation that has at least one (non-trashed) triage segment.
    """
    normalized_scope = _normalize_scope(scope)
    heads = {item["conversationId"]: item for item in list_conversation_summaries(latest_only=True)}
    decisions = _decisions_for_scope(normalized_scope)
    latest_decisions = _summarizable_segment_ids(normalized_scope)
    in_scope_ids = set(latest_decisions.keys())
    with _connect_archive() as connection:
        rows = connection.execute(
            """SELECT state.id, state.title, state.subtitle, state.message_count,
                      state.last_archived_at, last_seen_at,
                      MAX(messages.sequence_order) AS last_sequence,
                      MAX(COALESCE(messages.sent_at, messages.created_at)) AS last_message_at
               FROM conversation_current_state state
               LEFT JOIN messages ON messages.conversation_id=state.id
               WHERE state.is_filtered=0 AND state.archive_status='complete'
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
        latest_sequence = int(item.get("last_sequence") or -1)
        decision = latest_decisions.get(item["id"])
        in_scope = decision in decisions
        if in_scope_ids and not in_scope:
            continue
        targets.append(
            {
                "conversationId": item["id"],
                "conversationTitle": item.get("title") or "",
                "subtitle": item.get("subtitle"),
                "messageCount": int(item.get("message_count") or 0),
                "lastMessageAt": item.get("last_message_at"),
                "lastArchivedAt": item.get("last_archived_at"),
                "watermarkSequence": watermark,
                "newMessageCount": max(0, latest_sequence - watermark),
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
    conversation_id: str, force: bool = False, start_date: str = ""
) -> dict:
    messages = _conversation_messages(conversation_id)
    if not messages:
        raise ValueError("conversation has no archived messages")
    head = latest_conversation_summary(conversation_id)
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
    if start_sequence < 0 and start_date:
        try:
            baseline_date = date.fromisoformat(start_date)
        except ValueError as error:
            raise ValueError("summary start date must use YYYY-MM-DD") from error
        pending = [
            item
            for item in pending
            if _message_day(item) is None or _message_day(item) >= baseline_date
        ]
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
        "remainingMessageCount": max(0, len(pending) - len(chunk)),
        "estimatedChunkCount": len(chunks),
        "baselineStartDate": start_date or None,
        "chunkFingerprint": _fingerprint(chunk),
        "cumulativeFingerprint": _fingerprint(cumulative),
        "summaryVersion": SUMMARY_VERSION,
    }


def summarize_incremental_conversation(
    conversation_id: str,
    settings: dict,
    acknowledge_external_data: bool,
    force: bool = False,
    start_date: str = "",
    keychain=None,
) -> dict:
    plan = incremental_summary_plan(conversation_id, force=force, start_date=start_date)
    if not plan["messages"]:
        return {"status": "unchanged", "conversationId": conversation_id, "plan": plan}
    extracted = run_openai_compatible_summary(
        settings,
        plan["previousSummary"],
        plan["messages"],
        acknowledge_external_data,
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
    in_scope_conversations = _summarizable_segment_ids(scope)
    versions = []
    for item in list_conversation_summaries(latest_only=False):
        timestamp = _parse_timestamp(item.get("lastMessageAt"), timezone)
        if timestamp and start <= timestamp < end:
            if in_scope_conversations and item["conversationId"] not in in_scope_conversations:
                continue
            versions.append(item)
    versions.sort(
        key=lambda item: (item.get("lastMessageAt") or "", item["conversationTitle"], item["id"])
    )
    source_fingerprint = hashlib.sha256(
        "\n".join(item["id"] for item in versions).encode("utf-8")
    ).hexdigest()
    label = "日报" if period_type == "daily" else "周报"
    title = f"企微会话{label} · {start_date.isoformat()}"
    lines = [f"# {title}", "", f"统计区间：{start.isoformat()} — {end.isoformat()}", ""]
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
    content = "\n".join(lines).rstrip() + "\n"
    return save_summary_report(
        {
            "periodType": period_type,
            "periodStart": start.isoformat(),
            "periodEnd": end.isoformat(),
            "timezone": REPORT_TIMEZONE,
            "title": title,
            "contentMarkdown": content,
            "summaryIds": [item["id"] for item in versions],
            "sourceFingerprint": source_fingerprint,
            "scope": _normalize_scope(scope),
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


def _conversation_messages(conversation_id: str) -> list:
    with _connect_archive() as connection:
        rows = connection.execute(
            """SELECT id, sequence_order, sent_at, created_at, sender, direction, content
               FROM messages WHERE conversation_id=?
               ORDER BY sequence_order, created_at, id""",
            (conversation_id,),
        ).fetchall()
    return [dict(row) for row in rows]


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
                "content": item.get("content") or "",
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        for item in messages
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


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
