"""Deterministic, read-only browsing of the complete unfiltered archive."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, HTTPException

CONVERSATION_FIELDS = (
    "id",
    "title",
    "subtitle",
    "archive_status",
    "message_count",
    "last_archived_at",
    "last_seen_at",
)
MESSAGE_FIELDS = """id, sent_at, time_context, sender,
    COALESCE(direction, 'unknown') AS direction, message_type, content, confidence"""
MESSAGE_ORDER = "sequence_order, created_at, rowid"
UNKNOWN_TEXT = "message_type='text' AND COALESCE(direction, '') NOT IN ('incoming', 'outgoing')"


def context_positions(hits, radius, *, first=1, end=None, adjacent=None):
    """Rank hits ahead of context, and never walk across an archive boundary."""
    distance = {}
    for hit in hits:
        distance[hit] = 0
        for step in (-1, 1):
            previous = hit
            for offset in range(1, radius + 1):
                index = hit + step * offset
                if index < first or (end is not None and index >= end):
                    break
                if adjacent is not None and not adjacent(
                    min(previous, index), max(previous, index)
                ):
                    break
                distance[index] = min(offset, distance.get(index, offset))
                previous = index
    return distance


def _error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status,
        {
            "code": code,
            "scope": "item",
            "retryable": False,
            "message": message,
        },
    )


def _validate_dates(start: str, end: str) -> None:
    for value in (start, end):
        if not value:
            continue
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                raise ValueError
        except ValueError as error:
            raise _error(400, "evidence_invalid_date", "日期必须是有效的 YYYY-MM-DD") from error
    if start and end and start > end:
        raise _error(400, "evidence_invalid_date_range", "开始日期不能晚于结束日期")


@contextmanager
def _read_archive(path: Path):
    # No initialization, migrations, commits, or creation of a missing database.
    try:
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error as error:
        raise _error(503, "evidence_archive_unavailable", "本地归档不可用") from error
    connection.row_factory = sqlite3.Row
    connection.create_function("casefold", 1, lambda value: (value or "").casefold())
    try:
        yield connection
    except sqlite3.Error as error:
        raise _error(503, "evidence_archive_unavailable", "本地归档不可用") from error
    finally:
        connection.close()


def _message_match(query: str, start: str, end: str, title_match: bool):
    clauses, parameters = [], []
    if query and not title_match:
        clauses.append("instr(casefold(content), ?) > 0")
        parameters.append(query.casefold())
    # Compare the encoded local calendar day. SQLite date() would normalize offsets.
    if start or end:
        clauses.append("sent_at IS NOT NULL AND length(sent_at) >= 10")
    if start:
        clauses.append("substr(sent_at, 1, 10) >= ?")
        parameters.append(start)
    if end:
        clauses.append("substr(sent_at, 1, 10) <= ?")
        parameters.append(end)
    return " AND ".join(clauses) or "1", parameters


def _assessment(connection, conversation_id: str) -> dict:
    count = connection.execute(
        f"SELECT COUNT(*) FROM messages WHERE conversation_id=? AND {UNKNOWN_TEXT}",
        (conversation_id,),
    ).fetchone()[0]
    return {
        "unknownDirectionCount": count,
        "replyAssessment": "manual_review" if count else "unverified",
    }


def _page(items: list, total: int, offset: int) -> dict:
    return {
        "items": items,
        "total": total,
        "offset": offset,
        "nextOffset": offset + len(items) if offset + len(items) < total else None,
    }


class EvidenceService:
    """Shared deterministic archive reads; never initializes or migrates an archive."""

    def __init__(self, archive_path: Callable[[], Path]):
        self.archive_path = archive_path

    def conversations(
        self,
        query: str = "",
        startDate: str = "",
        endDate: str = "",
        limit: int = 250,
        offset: int = 0,
    ):
        _validate_dates(startDate, endDate)
        limit, offset = max(1, min(limit, 250)), max(0, offset)
        query = query.casefold()
        with _read_archive(self.archive_path()) as connection:
            # The CTE applies matching over all archive rows before pagination.
            message_match, parameters = _message_match(query, startDate, endDate, False)
            title_match = "(instr(casefold(c.title), ?) > 0 OR instr(casefold(c.subtitle), ?) > 0)"
            date_match, date_parameters = _message_match("", startDate, endDate, True)
            matches = f"(({title_match}) AND ({date_match})) OR ({message_match})"
            # A title match includes its context messages; dates still restrict matches.
            if not query:
                matches = date_match
                match_parameters = date_parameters
            else:
                match_parameters = [query, query, *date_parameters, *parameters]
            cte = f"""WITH matched AS (
                SELECT c.id AS conversation_id, m.id AS message_id,
                       m.sequence_order, m.created_at, m.rowid AS message_rowid
                FROM conversation_current_state c JOIN messages m ON m.conversation_id=c.id
                WHERE c.is_filtered=0 AND ({matches})
            ), candidates AS (
                SELECT c.* FROM conversation_current_state c WHERE c.is_filtered=0
                AND (EXISTS (SELECT 1 FROM matched WHERE conversation_id=c.id)
            """
            candidate_parameters = []
            if not startDate and not endDate:
                if query:
                    cte += f" OR {title_match}"
                    candidate_parameters = [query, query]
                else:
                    cte += " OR 1"
            cte += ")) "
            all_parameters = [*match_parameters, *candidate_parameters]
            total = connection.execute(
                cte + "SELECT COUNT(*) FROM candidates", all_parameters
            ).fetchone()[0]
            selected_fields = ", ".join(
                "(SELECT COUNT(*) FROM messages WHERE conversation_id=candidates.id) AS message_count"
                if field == "message_count"
                else field
                for field in CONVERSATION_FIELDS
            )
            rows = connection.execute(
                cte
                + f"""SELECT {selected_fields},
                    (SELECT COUNT(*) FROM matched WHERE conversation_id=candidates.id) AS match_count,
                    (SELECT message_id FROM matched WHERE conversation_id=candidates.id
                     ORDER BY sequence_order, created_at, message_rowid LIMIT 1) AS first_message_id
                    FROM candidates ORDER BY last_seen_at DESC, id LIMIT ? OFFSET ?""",
                [*all_parameters, limit, offset],
            ).fetchall()
            items = [
                {
                    "conversation": {field: row[field] for field in CONVERSATION_FIELDS},
                    "matchCount": row["match_count"],
                    "firstMessageId": row["first_message_id"],
                    **_assessment(connection, row["id"]),
                }
                for row in rows
            ]
        return _page(items, total, offset)

    def messages(
        self,
        conversation_id: str,
        query: str = "",
        startDate: str = "",
        endDate: str = "",
        limit: int = 300,
        offset: int = 0,
    ):
        _validate_dates(startDate, endDate)
        limit, offset = max(1, min(limit, 300)), max(0, offset)
        with _read_archive(self.archive_path()) as connection:
            conversation = connection.execute(
                "SELECT title, subtitle FROM conversation_current_state WHERE id=? AND is_filtered=0",
                (conversation_id,),
            ).fetchone()
            if conversation is None:
                raise _error(404, "evidence_conversation_not_found", "会话不存在或已过滤")
            title_match = bool(query) and any(
                query.casefold() in (conversation[field] or "").casefold()
                for field in ("title", "subtitle")
            )
            match, parameters = _message_match(query, startDate, endDate, title_match)
            matching_ids = [
                row[0]
                for row in connection.execute(
                    f"SELECT id FROM messages WHERE conversation_id=? AND ({match}) ORDER BY {MESSAGE_ORDER}",
                    [conversation_id, *parameters],
                )
            ]
            total = connection.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()[0]
            rows = connection.execute(
                f"SELECT {MESSAGE_FIELDS} FROM messages WHERE conversation_id=? ORDER BY {MESSAGE_ORDER} LIMIT ? OFFSET ?",
                (conversation_id, limit, offset),
            ).fetchall()
            return {
                **_page([dict(row) for row in rows], total, offset),
                "matchingMessageIds": matching_ids,
                **_assessment(connection, conversation_id),
            }

    def status(self) -> dict:
        with _read_archive(self.archive_path()) as connection:
            conversations = connection.execute(
                "SELECT COUNT(*), MAX(last_seen_at), MAX(last_archived_at) "
                "FROM conversation_current_state WHERE is_filtered=0"
            ).fetchone()
            messages = connection.execute(
                f"SELECT COUNT(*), MAX(created_at), MAX(sent_at), "
                f"SUM(CASE WHEN {UNKNOWN_TEXT} THEN 1 ELSE 0 END) "
                "FROM messages WHERE conversation_id IN "
                "(SELECT id FROM conversation_current_state WHERE is_filtered=0)"
            ).fetchone()
            return {
                "conversationCount": conversations[0],
                "messageCount": messages[0],
                "unknownDirectionCount": messages[3] or 0,
                "freshness": {
                    "lastSeenAt": conversations[1],
                    "lastArchivedAt": conversations[2],
                    "lastMessageCreatedAt": messages[1],
                    "latestMessageSentAt": messages[2],
                },
            }

    def packet(
        self, conversation_id: str, query: str = "", startDate: str = "", endDate: str = ""
    ) -> dict:
        _validate_dates(startDate, endDate)
        max_hits, max_context, radius = 200, 1000, 2
        with _read_archive(self.archive_path()) as connection:
            conversation = connection.execute(
                "SELECT title, subtitle FROM conversation_current_state WHERE id=? AND is_filtered=0",
                (conversation_id,),
            ).fetchone()
            if conversation is None:
                raise _error(404, "evidence_conversation_not_found", "会话不存在或已过滤")
            title_match = bool(query) and any(
                query.casefold() in (conversation[field] or "").casefold()
                for field in ("title", "subtitle")
            )
            match, parameters = _message_match(query, startDate, endDate, title_match)
            # Window positions preserve the same ordering as full message browsing.
            cte = (
                f"WITH ordered AS (SELECT {MESSAGE_FIELDS}, ROW_NUMBER() OVER "
                f"(ORDER BY {MESSAGE_ORDER}) AS position FROM messages WHERE conversation_id=?) "
            )
            count = connection.execute(
                cte + f"SELECT COUNT(*) FROM ordered WHERE {match}",
                [conversation_id, *parameters],
            ).fetchone()[0]
            hits = connection.execute(
                cte + f"SELECT id, position FROM ordered WHERE {match} ORDER BY position LIMIT ?",
                [conversation_id, *parameters, max_hits],
            ).fetchall()
            positions = sorted(context_positions((hit["position"] for hit in hits), radius))
            selected = []
            if positions:
                rows = connection.execute(
                    cte
                    + "SELECT * FROM ordered WHERE position IN ("
                    + ",".join("?" for _ in positions)
                    + ") ORDER BY position",
                    [conversation_id, *positions],
                ).fetchall()
                selected = [
                    {key: row[key] for key in row.keys() if key != "position"}
                    for row in rows[:max_context]
                ]
                context_truncated = len(rows) > max_context
            else:
                context_truncated = False
            assessment = _assessment(connection, conversation_id)
        result = {
            "conversationId": conversation_id,
            "title": conversation["title"],
            "filters": {"query": query, "startDate": startDate, "endDate": endDate},
            "matchMessageIds": [hit["id"] for hit in hits],
            "selectedContext": selected,
            "matchCount": count,
            "contextCount": len(selected),
            "truncated": count > max_hits or context_truncated,
            "limits": {"maxHits": max_hits, "maxContext": max_context, "contextRadius": radius},
            **assessment,
            "manualReview": True,
        }
        result["markdown"] = _packet_markdown(result)
        return result


def _packet_markdown(packet: dict) -> str:
    filters = packet["filters"]
    limits = packet["limits"]
    lines = [
        "# 沟通证据复核材料",
        "",
        "会话：" + (packet["title"] or "（标题未知）"),
        "会话来源 ID：" + packet["conversationId"],
        "",
        "筛选关键词：" + (filters["query"] or "（全部）"),
        "开始日期：" + (filters["startDate"] or "（不限）"),
        "结束日期：" + (filters["endDate"] or "（不限）"),
        f"命中消息：{packet['matchCount']} 条；选入上下文：{packet['contextCount']} 条",
        "是否截断：" + ("是，材料不完整" if packet["truncated"] else "否"),
        f"材料上限：{limits['maxHits']} 条命中、{limits['maxContext']} 条上下文；每条命中前后各 {limits['contextRadius']} 条消息",
        f"收发方向未知的文本消息：{packet['unknownDirectionCount']} 条（整段会话）",
        "仅为本机归档证据，待回复/行动项需人工确认；未调用模型。",
        "",
    ]
    if packet["unknownDirectionCount"]:
        lines += ["收发方向未知，不能据此判断待回复状态，需人工复核。", ""]
    hits = set(packet["matchMessageIds"])
    directions = {"incoming": "收到", "outgoing": "发出"}
    for message in packet["selectedContext"]:
        lines += [
            "## " + ("命中消息" if message["id"] in hits else "上下文消息"),
            "消息来源 ID：" + message["id"],
            f"时间：{message['sent_at'] or message['time_context'] or '未知（归档中无时间信息）'}",
            f"发送者：{message['sender'] or '未知'}；收发方向：{directions.get(message['direction'], '未知（需人工复核）')}",
            "",
        ]
        # Quote archive bodies so their headings/lists stay source material.
        lines += ["> " + line for line in (message["content"] or "").split("\n")]
        lines.append("")
    return "\n".join(lines)


def register_evidence_routes(app: FastAPI, archive_path: Callable[[], Path]) -> None:
    service = EvidenceService(archive_path)
    app.get("/api/v1/evidence/status")(service.status)
    app.get("/api/v1/evidence/conversations")(service.conversations)
    app.get("/api/v1/evidence/conversations/{conversation_id}/messages")(service.messages)
    app.get("/api/v1/evidence/conversations/{conversation_id}/packet")(service.packet)
