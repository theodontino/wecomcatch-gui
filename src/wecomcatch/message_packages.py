"""Generic, traceable message packages for downstream applications.

This module deliberately knows nothing about students, lessons, or downstream
business records. It only applies source-agnostic hygiene and segmentation.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

from .config import load_config
from .database import initialize as initialize_archive
from .paths import DATABASE_PATH  # noqa: F401 - retained patch seam for isolated databases

CONTRACT_VERSION = "wcc.candidate-message-package.v2"
SEGMENT_GAP_SECONDS = 4 * 60 * 60
MAX_MESSAGES_PER_SEGMENT = 80
SHANGHAI = ZoneInfo("Asia/Shanghai")


class MessagePackageError(ValueError):
    """A saved archive package cannot be rebuilt for a safe, item-scoped reason."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@contextmanager
def _connect_archive(*, read_only: bool = False):
    connection = (
        sqlite3.connect(DATABASE_PATH.resolve().as_uri() + "?mode=ro", uri=True)
        if read_only
        else sqlite3.connect(DATABASE_PATH)
    )
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


_SYSTEM_MARKERS = (
    "以下为新消息",
    "你撤回了一条消息",
    "对方撤回了一条消息",
    "该消息类型暂不能展示",
)
_AD_MARKERS = (
    "扫码领取",
    "点击链接领取",
    "限时优惠",
    "加群领取",
    "免费领取资料",
)


def list_candidate_message_packages(
    after_watermark: int = 0,
    limit: int = 100,
    conversation_id: str = "",
    include_low_value: bool = False,
    scope_conversation_ids: list[str] = None,
) -> dict:
    """Return candidate packages and an incremental source watermark.

    `after_watermark` is an archive-local cursor. Consumers must also retain the
    source ID, because cursors from different source profiles are not comparable.

    When `scope_conversation_ids` is provided, only messages from those
    conversation IDs are considered; the roster whitelist gate is skipped
    because all packages from such scoped runs are in-scope by definition.
    """
    initialize_archive()
    bounded_limit = max(1, min(int(limit), 250))
    bounded_watermark = max(0, int(after_watermark))
    source = source_profile()
    parameters = [bounded_watermark]
    conversation_clause = ""
    if scope_conversation_ids:
        ids = list(dict.fromkeys(str(item).strip() for item in scope_conversation_ids if item))
        if ids:
            placeholders = ",".join("?" for _ in ids)
            conversation_clause = f" AND m.conversation_id IN ({placeholders})"
            parameters.extend(ids)
    if conversation_id and not scope_conversation_ids:
        conversation_clause = "AND m.conversation_id=?"
        parameters.append(conversation_id)
    parameters.append(10000)

    with _connect_archive() as connection:
        rows = connection.execute(
            f"""SELECT m.rowid AS source_watermark, m.id, m.conversation_id,
                       m.sent_at, m.time_context, m.sender,
                       COALESCE(m.direction, 'unknown') AS direction,
                       m.message_type, m.content, m.confidence, m.sequence_order,
                       m.created_at
                FROM messages m
                WHERE m.rowid>?
                  AND NOT EXISTS (
                      SELECT 1 FROM conversation_current_state filtered
                      WHERE filtered.id=m.conversation_id AND filtered.is_filtered!=0
                  )
                  {conversation_clause}
                ORDER BY m.rowid
                LIMIT ?""",
            parameters,
        ).fetchall()
        conversation_ids = list(dict.fromkeys(row["conversation_id"] for row in rows))
        states = {}
        if conversation_ids:
            placeholders = ",".join("?" for _item in conversation_ids)
            state_rows = connection.execute(
                f"""SELECT id, title, archive_status, message_count, is_filtered
                     FROM conversation_current_state WHERE id IN ({placeholders})""",
                conversation_ids,
            ).fetchall()
            states = {row["id"]: dict(row) for row in state_rows}

    normalized_rows = []
    for row in rows:
        item = dict(row)
        state = states.get(item["conversation_id"], {})
        item["conversation_title"] = state.get("title") or ""
        item["archive_status"] = state.get("archive_status") or "pending"
        item["message_count"] = state.get("message_count") or 0
        normalized_rows.append(item)
    normalized_rows.sort(
        key=lambda item: (
            item["conversation_id"],
            item.get("sequence_order") if item.get("sequence_order") is not None else float("inf"),
            item.get("created_at") or "",
            item["source_watermark"],
        )
    )

    all_segments = []
    current = []
    current_conversation = None
    for item in normalized_rows:
        filter_reason = _basic_filter_reason(item)
        if filter_reason:
            continue
        if current and (
            item["conversation_id"] != current_conversation
            or _starts_new_segment(current[-1], item)
            or len(current) >= MAX_MESSAGES_PER_SEGMENT
        ):
            all_segments.append(current)
            current = []
        current.append(item)
        current_conversation = item["conversation_id"]
    if current:
        all_segments.append(current)

    packages = [_package(segment, source) for segment in all_segments]
    candidates = packages
    candidates.sort(key=lambda item: item["sourceWatermark"])
    selected = candidates[:bounded_limit]
    scanned_watermark = max(
        (int(row["source_watermark"]) for row in rows), default=bounded_watermark
    )
    next_watermark = (
        selected[-1]["sourceWatermark"] if len(candidates) > bounded_limit else scanned_watermark
    )
    return {
        "contractVersion": CONTRACT_VERSION,
        "source": source,
        "afterWatermark": bounded_watermark,
        "nextWatermark": next_watermark,
        "hasMore": len(candidates) > bounded_limit or len(rows) == 10000,
        "packages": selected,
        "stats": {
            "scannedMessages": len(rows),
            "candidatePackages": len(candidates),
            "returnedPackages": len(selected),
        },
    }


def source_profile() -> dict:
    configured = load_config().get("source_profile") or {}
    return {
        "id": str(configured.get("id") or "wecom-local"),
        "label": str(configured.get("label") or "本机企业微信"),
        "type": "wecom-accessibility",
        "accountLabel": str(configured.get("account_label") or "default"),
    }


def load_archived_message_package(
    message_ids: list[str],
    conversation_id: str,
    *,
    source_id: str = "",
    read_only: bool = False,
) -> dict:
    """Rebuild one previously saved package for an explicit user retry."""
    normalized_ids = list(dict.fromkeys(str(item) for item in message_ids if item))
    if not normalized_ids:
        raise MessagePackageError(
            "source_messages_unavailable", "message package has no source messages"
        )
    placeholders = ",".join("?" for _item in normalized_ids)
    with _connect_archive(read_only=read_only) as connection:
        rows = connection.execute(
            f"""SELECT m.rowid AS source_watermark, m.id, m.conversation_id,
                       m.sent_at, m.time_context, m.sender,
                       COALESCE(m.direction, 'unknown') AS direction,
                       m.message_type, m.content, m.confidence, m.sequence_order,
                       m.created_at
                FROM messages m
                WHERE m.id IN ({placeholders})""",
            normalized_ids,
        ).fetchall()
        state = connection.execute(
            """SELECT id, title, archive_status, message_count, is_filtered
               FROM conversation_current_state WHERE id=?""",
            (conversation_id,),
        ).fetchone()
    if len(rows) != len(normalized_ids):
        raise MessagePackageError(
            "source_messages_unavailable",
            "one or more source messages are no longer available",
        )
    if any(row["conversation_id"] != conversation_id for row in rows):
        raise MessagePackageError(
            "source_message_mismatch",
            "source messages do not belong to the saved conversation",
        )
    state_payload = dict(state) if state else {}
    if state_payload.get("is_filtered"):
        raise MessagePackageError(
            "conversation_filtered",
            "filtered conversations cannot enter message packages",
        )
    messages = []
    for row in rows:
        item = dict(row)
        item["conversation_title"] = state_payload.get("title") or ""
        item["archive_status"] = state_payload.get("archive_status") or "pending"
        item["message_count"] = state_payload.get("message_count") or 0
        messages.append(item)
    messages.sort(
        key=lambda item: (
            item.get("sequence_order") if item.get("sequence_order") is not None else float("inf"),
            item.get("created_at") or "",
            item["source_watermark"],
        )
    )
    source = source_profile()
    if source_id:
        source = {**source, "id": str(source_id)}
    return _package(messages, source)


def count_candidate_message_packages(after_watermark: int) -> int:
    """Count the remaining package backlog without changing the saved cursor."""
    cursor = max(0, int(after_watermark))
    total = 0
    for _page in range(1000):
        result = list_candidate_message_packages(
            after_watermark=cursor,
            limit=250,
            include_low_value=True,
        )
        total += len(result["packages"])
        next_cursor = int(result["nextWatermark"])
        if not result["hasMore"] or next_cursor <= cursor:
            break
        cursor = next_cursor
    return total


def _basic_filter_reason(message: dict) -> Optional[str]:
    content = (message.get("content") or "").strip()
    message_type = (message.get("message_type") or "").lower()
    if not content:
        return "empty"
    if message_type == "recall":
        return "recall"
    if message_type != "text" and re.fullmatch(r"\[[^\]]+\]", content):
        return "no_text_body"
    if any(marker in content for marker in _SYSTEM_MARKERS):
        return "system"
    if any(marker in content for marker in _AD_MARKERS):
        return "advertisement"
    return None


def _starts_new_segment(previous: dict, current: dict) -> bool:
    previous_at = _message_datetime(previous)
    current_at = _message_datetime(current)
    if previous_at is None or current_at is None:
        return False
    if previous_at.astimezone(SHANGHAI).date() != current_at.astimezone(SHANGHAI).date():
        return True
    return (current_at - previous_at).total_seconds() > SEGMENT_GAP_SECONDS


def _message_datetime(message: dict) -> Optional[datetime]:
    value = message.get("sent_at") or message.get("created_at")
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed


def _package(messages: list, source: dict) -> dict:
    message_ids = [item["id"] for item in messages]
    digest = hashlib.sha256(
        (
            source["id"] + "\0" + messages[0]["conversation_id"] + "\0" + "\0".join(message_ids)
        ).encode("utf-8")
    ).hexdigest()
    classification = _classify(messages)
    timestamps = [item.get("sent_at") for item in messages if item.get("sent_at")]
    return {
        "id": f"pkg-{digest[:24]}",
        "sourceId": source["id"],
        "sourceWatermark": max(int(item["source_watermark"]) for item in messages),
        "conversation": {
            "id": messages[0]["conversation_id"],
            "title": messages[0].get("conversation_title") or "",
        },
        "timeRange": {
            "start": min(timestamps) if timestamps else None,
            "end": max(timestamps) if timestamps else None,
            "timezone": "Asia/Shanghai",
        },
        "completeness": {
            "archiveStatus": messages[0].get("archive_status") or "pending",
            "sourceMessageCount": messages[0].get("message_count") or 0,
        },
        "classification": classification,
        "messages": [
            {
                "id": item["id"],
                "sender": item.get("sender"),
                "direction": item.get("direction"),
                "sentAt": item.get("sent_at"),
                "timeContext": item.get("time_context"),
                "type": item.get("message_type"),
                "content": item.get("content") or "",
                "confidence": item.get("confidence"),
            }
            for item in messages
        ],
        "fingerprint": f"sha256:{digest}",
    }


def _classify(messages: list) -> dict:
    return {
        "worthProcessing": True,
        "decision": "untriaged",
        "reasons": ["awaiting_semantic_triage"],
        "classifier": "semantic-triage-pending-v2",
    }
