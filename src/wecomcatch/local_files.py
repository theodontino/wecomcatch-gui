"""Read-only indexing of local WeCom files with bidirectional chat correlation."""

from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Optional

from fastapi import FastAPI

from .attachment_index import conversation_attachment_index, refresh_attachment_index
from .evidence_browser import (
    MESSAGE_FIELDS,
    MESSAGE_ORDER,
    _error,
    _message_match,
    _page,
    _read_archive,
    _validate_dates,
)
from .local_file_stage import stage_local_file

SHANGHAI_TZ = timezone(timedelta(hours=8))
_IGNORED_SUFFIXES = {".tmp", ".part", ".downloading", ".crdownload"}
_CATEGORY_BY_EXT = {
    ".pdf": "document",
    ".doc": "document",
    ".docx": "document",
    ".txt": "document",
    ".md": "document",
    ".rtf": "document",
    ".pages": "document",
    ".xls": "spreadsheet",
    ".xlsx": "spreadsheet",
    ".csv": "spreadsheet",
    ".numbers": "spreadsheet",
    ".ppt": "presentation",
    ".pptx": "presentation",
    ".key": "presentation",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".webp": "image",
    ".heic": "image",
    ".mp3": "audio",
    ".m4a": "audio",
    ".wav": "audio",
    ".mp4": "video",
    ".mov": "video",
    ".zip": "archive",
    ".rar": "archive",
    ".7z": "archive",
    ".tar": "archive",
    ".gz": "archive",
}
_FILENAME_MENTION_RE = re.compile(
    r"[^\s/\\:*?\"<>|\[\]]{1,120}\.(?:pdf|docx?|xlsx?|pptx?|csv|txt|md|zip|rar|7z|pages|numbers|key|mp4|mov|mp3|m4a|png|jpe?g)",
    re.IGNORECASE,
)


def _file_id(relative_path: str) -> str:
    digest = hashlib.sha256(relative_path.encode("utf-8")).hexdigest()[:16]
    return f"file:{digest}"


def _format_mtime(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=SHANGHAI_TZ).isoformat(timespec="seconds")


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=SHANGHAI_TZ)


def _scan_roots(root: Path) -> tuple[list[Path], Optional[str]]:
    if not root.exists():
        return [], "not_found"
    if not root.is_dir():
        return [], "not_a_directory"
    try:
        entries = list(root.iterdir())
    except PermissionError:
        return [], "permission_denied"
    except OSError:
        return [], "unavailable"
    profile_dirs = []
    for entry in entries:
        if not entry.is_dir():
            continue
        for sub in ("Files", "Images"):
            candidate = entry / "Caches" / sub
            if (
                not entry.is_symlink()
                and candidate.is_dir()
                and candidate.resolve().is_relative_to(root.resolve())
            ):
                profile_dirs.append(candidate)
    return (profile_dirs if profile_dirs else [root]), None


def scan_local_wecom_files(root: Path) -> dict:
    """Walk WeCom local file caches read-only; never mutates or downloads files."""
    targets, access_error = _scan_roots(root)
    if access_error:
        return {"accessible": False, "reason": access_error, "root": str(root), "files": []}
    records = []
    permission_warnings = 0

    def on_error(_error):
        nonlocal permission_warnings
        permission_warnings += 1

    for target in targets:
        for dirpath, dirnames, filenames in os.walk(target, onerror=on_error):
            dirnames[:] = [name for name in dirnames if not name.startswith(".")]
            for filename in filenames:
                if filename.startswith("."):
                    continue
                path = Path(dirpath) / filename
                ext = path.suffix.lower()
                if ext in _IGNORED_SUFFIXES:
                    continue
                try:
                    stat = path.stat()
                except PermissionError:
                    permission_warnings += 1
                    continue
                except OSError:
                    continue
                if path.is_symlink() or not path.is_file():
                    continue
                relative = path.relative_to(root).as_posix()
                records.append(
                    {
                        "id": _file_id(relative),
                        "title": filename,
                        "stem": path.stem,
                        "extension": ext,
                        "category": _CATEGORY_BY_EXT.get(ext, "other"),
                        "path": str(path),
                        "relativePath": relative,
                        "sizeBytes": stat.st_size,
                        "modifiedAt": _format_mtime(stat.st_mtime),
                        "_mtime": stat.st_mtime,
                    }
                )
    records.sort(key=lambda item: (item["_mtime"], item["relativePath"]), reverse=True)
    return {
        "accessible": True,
        "reason": "partial_permission_denied" if permission_warnings else None,
        "root": str(root),
        "files": records,
    }


def _strip_internal(record: dict) -> dict:
    return {key: value for key, value in record.items() if not key.startswith("_")}


def _load_archive_messages(connection, conversation_id: str = "") -> list[dict]:
    clause = "c.is_filtered=0 AND m.content IS NOT NULL AND m.content != ''"
    params: list = []
    if conversation_id:
        clause += " AND m.conversation_id=?"
        params.append(conversation_id)
    rows = connection.execute(
        f"""SELECT m.id, m.conversation_id, c.title AS conversation_title,
                   c.subtitle AS conversation_subtitle, m.sent_at, m.time_context,
                   m.sender, COALESCE(m.direction, 'unknown') AS direction,
                   m.content, m.message_type, m.sequence_order, m.rowid AS message_rowid
            FROM messages m
            JOIN conversation_current_state c ON c.id=m.conversation_id
            WHERE {clause}
            ORDER BY m.conversation_id, {MESSAGE_ORDER}""",
        params,
    ).fetchall()
    positions: dict[str, int] = {}
    result = []
    for row in rows:
        conv_id = row["conversation_id"]
        pos = positions.get(conv_id, 0) + 1
        positions[conv_id] = pos
        content = row["content"] or ""
        result.append(
            {
                "conversationId": conv_id,
                "conversationTitle": row["conversation_title"],
                "conversationSubtitle": row["conversation_subtitle"],
                "messageId": row["id"],
                "sequencePosition": pos,
                "sentAt": row["sent_at"],
                "timeContext": row["time_context"],
                "sender": row["sender"],
                "direction": row["direction"],
                "content": content,
                "_contentCf": content.casefold(),
                "_isImage": row["message_type"] in ("image", "photo", "picture")
                or "[attachment:image]" in content.casefold(),
            }
        )
    return result


def _match_record_against_messages(record: dict, messages: list[dict]) -> tuple[str, list[dict]]:
    title_cf = record["title"].casefold()
    if not title_cf:
        return "unmatched_local_only", []
    file_time = datetime.fromtimestamp(record["_mtime"], tz=SHANGHAI_TZ)
    matches = []
    for msg in messages:
        if title_cf not in msg["_contentCf"]:
            continue
        sent_dt = _parse_iso(msg["sentAt"])
        delta = int(abs((file_time - sent_dt).total_seconds())) if sent_dt else None
        matches.append(
            {key: value for key, value in msg.items() if not key.startswith("_")}
            | {"timeDeltaSeconds": delta}
        )
    if not matches and record.get("category") == "image":
        # 画像素/缓存图片往往不在正文里写文件名，按 ±5 分钟附件时间窗补充弱关联提示。
        for msg in messages:
            if not msg.get("_isImage"):
                continue
            sent_dt = _parse_iso(msg["sentAt"])
            if not sent_dt:
                continue
            delta = int(abs((file_time - sent_dt).total_seconds()))
            if delta <= 300:
                matches.append(
                    {key: value for key, value in msg.items() if not key.startswith("_")}
                    | {"timeDeltaSeconds": delta, "matchConfidence": "time_window_inferred"}
                )
        if matches:
            matches.sort(key=lambda item: item["timeDeltaSeconds"])
            return "ambiguous", matches[:20]
    if not matches:
        return "unmatched_local_only", []
    matches.sort(
        key=lambda item: (
            item["timeDeltaSeconds"] is None,
            item["timeDeltaSeconds"] if item["timeDeltaSeconds"] is not None else 0,
        )
    )
    top_matches = matches[:20]
    confidence = "inferred_unique" if len(matches) == 1 else "ambiguous"
    for item in top_matches:
        item["matchConfidence"] = confidence
    status = "matched" if len(matches) == 1 else "ambiguous"
    return status, top_matches


def _chat_matches_for_file(
    connection,
    record: dict,
    *,
    conversation_id: str = "",
    include_context: bool = False,
) -> tuple[str, list[dict]]:
    title = record["title"]
    clauses = ["c.is_filtered=0", "instr(casefold(m.content), ?) > 0"]
    params: list = [title.casefold()]
    if conversation_id:
        clauses.append("m.conversation_id=?")
        params.append(conversation_id)
    rows = connection.execute(
        f"""SELECT m.id, m.conversation_id, c.title AS conversation_title,
                   c.subtitle AS conversation_subtitle, m.sent_at, m.time_context,
                   m.sender, COALESCE(m.direction, 'unknown') AS direction,
                   m.message_type, m.content,
                   (SELECT COUNT(*) FROM messages m2
                    WHERE m2.conversation_id=m.conversation_id
                      AND (m2.sequence_order < m.sequence_order
                           OR (m2.sequence_order = m.sequence_order AND m2.rowid <= m.rowid)))
                   AS sequence_position
            FROM messages m
            JOIN conversation_current_state c ON c.id=m.conversation_id
            WHERE {" AND ".join(clauses)}
            ORDER BY m.sent_at DESC, m.rowid DESC LIMIT 20""",
        params,
    ).fetchall()
    if not rows and record["category"] == "image":
        status, matches = _match_record_against_messages(
            record, _load_archive_messages(connection, conversation_id)
        )
        if include_context:
            for match in matches:
                match["contextBefore"], match["contextAfter"] = _message_context(
                    connection, match["conversationId"], match["sequencePosition"]
                )
        return status, matches
    if not rows:
        return "unmatched_local_only", []
    file_time = datetime.fromtimestamp(record["_mtime"], tz=SHANGHAI_TZ)
    matches = []
    for row in rows:
        sent_dt = _parse_iso(row["sent_at"])
        delta = int(abs((file_time - sent_dt).total_seconds())) if sent_dt else None
        item = {
            "conversationId": row["conversation_id"],
            "conversationTitle": row["conversation_title"],
            "conversationSubtitle": row["conversation_subtitle"],
            "messageId": row["id"],
            "sequencePosition": row["sequence_position"],
            "sentAt": row["sent_at"],
            "timeContext": row["time_context"],
            "sender": row["sender"],
            "direction": row["direction"],
            "content": row["content"],
            "timeDeltaSeconds": delta,
        }
        if include_context:
            item["contextBefore"], item["contextAfter"] = _message_context(
                connection, row["conversation_id"], row["sequence_position"]
            )
        matches.append(item)
    matches.sort(
        key=lambda item: (
            item["timeDeltaSeconds"] is None,
            item["timeDeltaSeconds"] if item["timeDeltaSeconds"] is not None else 0,
        )
    )
    top_matches = matches[:20]
    confidence = "inferred_unique" if len(top_matches) == 1 else "ambiguous"
    for item in top_matches:
        item["matchConfidence"] = confidence
    status = "matched" if len(top_matches) == 1 else "ambiguous"
    return status, top_matches


def _message_context(connection, conversation_id: str, position: int, radius: int = 2):
    low, high = max(1, position - radius), position + radius
    rows = connection.execute(
        f"""WITH ordered AS (
                SELECT {MESSAGE_FIELDS},
                       ROW_NUMBER() OVER (ORDER BY {MESSAGE_ORDER}) AS position
                FROM messages WHERE conversation_id=?
            )
            SELECT * FROM ordered WHERE position BETWEEN ? AND ? ORDER BY position""",
        (conversation_id, low, high),
    ).fetchall()
    before, after = [], []
    for row in rows:
        entry = {key: row[key] for key in row.keys() if key != "position"}
        if row["position"] < position:
            before.append(entry)
        elif row["position"] > position:
            after.append(entry)
    return before, after


class LocalFileService:
    """Shared read-only local WeCom file index with bidirectional chat mapping."""

    def __init__(
        self,
        archive_path: Callable[[], Path],
        wecom_root: Callable[[], Path],
        gui_database_path: Callable[[], Path],
    ):
        self.archive_path = archive_path
        self.wecom_root = wecom_root
        self.gui_database_path = gui_database_path

    def _refresh_index(self, scan: dict) -> dict:
        return refresh_attachment_index(self.gui_database_path(), self.archive_path(), scan)

    def list_files(
        self,
        query: str = "",
        extension: str = "",
        category: str = "",
        conversationId: str = "",
        startDate: str = "",
        endDate: str = "",
        limit: int = 100,
        offset: int = 0,
    ) -> dict:
        _validate_dates(startDate, endDate)
        limit, offset = max(1, min(limit, 250)), max(0, offset)
        scan = scan_local_wecom_files(self.wecom_root())
        attachment_index = self._refresh_index(scan)
        ext_filter = extension.strip().lower()
        if ext_filter and not ext_filter.startswith("."):
            ext_filter = "." + ext_filter
        cat_filter = category.strip().lower()
        query_cf = query.strip().casefold()

        candidates = []
        for record in scan["files"]:
            if ext_filter and record["extension"] != ext_filter:
                continue
            if cat_filter and record["category"] != cat_filter:
                continue
            day = record["modifiedAt"][:10]
            if startDate and day < startDate:
                continue
            if endDate and day > endDate:
                continue
            candidates.append(record)

        archive_available = self.archive_path().is_file()
        if not archive_available:
            filtered = [
                record
                for record in candidates
                if not conversationId and (not query_cf or query_cf in record["title"].casefold())
            ]
            page_items = [
                {
                    "file": _strip_internal(record),
                    "matchStatus": "archive_unavailable",
                    "chatMatches": [],
                }
                for record in filtered[offset : offset + limit]
            ]
            return {
                **_page(page_items, len(filtered), offset),
                "accessible": scan["accessible"],
                "accessReason": scan["reason"],
                "archiveAvailable": False,
                "attachmentIndex": attachment_index,
            }

        with _read_archive(self.archive_path()) as connection:
            messages = _load_archive_messages(connection, conversation_id=conversationId)

        if not conversationId and not query_cf:
            page_records = candidates[offset : offset + limit]
            page_items = []
            for record in page_records:
                status, matches = _match_record_against_messages(record, messages)
                page_items.append(
                    {
                        "file": _strip_internal(record),
                        "matchStatus": status,
                        "chatMatches": matches,
                    }
                )
            return {
                **_page(page_items, len(candidates), offset),
                "accessible": scan["accessible"],
                "accessReason": scan["reason"],
                "archiveAvailable": True,
                "attachmentIndex": attachment_index,
            }

        enriched = []
        for record in candidates:
            status, matches = _match_record_against_messages(record, messages)
            if conversationId and not matches:
                continue
            if query_cf and not _matches_query(record, matches, query_cf):
                continue
            enriched.append(
                {
                    "file": _strip_internal(record),
                    "matchStatus": status,
                    "chatMatches": matches,
                }
            )
        page_items = enriched[offset : offset + limit]
        return {
            **_page(page_items, len(enriched), offset),
            "accessible": scan["accessible"],
            "accessReason": scan["reason"],
            "archiveAvailable": True,
            "attachmentIndex": attachment_index,
        }

    def file_detail(self, file_id: str) -> dict:
        scan = scan_local_wecom_files(self.wecom_root())
        attachment_index = self._refresh_index(scan)
        record = next((item for item in scan["files"] if item["id"] == file_id), None)
        if record is None:
            raise _error(404, "evidence_file_not_found", "未找到对应的本机企微文件")
        archive_available = self.archive_path().is_file()
        if archive_available:
            with _read_archive(self.archive_path()) as connection:
                status, matches = _chat_matches_for_file(connection, record, include_context=True)
        else:
            status, matches = "archive_unavailable", []
        return {
            "file": _strip_internal(record),
            "matchStatus": status,
            "chatMatches": matches,
            "archiveAvailable": archive_available,
            "attachmentIndex": attachment_index,
        }

    def stage_file(self, file_id: str) -> dict:
        scan = scan_local_wecom_files(self.wecom_root())
        self._refresh_index(scan)
        if not scan["accessible"]:
            raise _error(503, "evidence_local_files_unavailable", "本地企微文件目录不可访问")
        target = next((item for item in scan["files"] if item["id"] == file_id), None)
        if target is None:
            raise _error(404, "evidence_file_not_found", "未找到该本地企微文件")
        exports_dir = self.archive_path().parent / "exports"
        try:
            return stage_local_file(target, exports_dir)
        except OSError as error:
            raise _error(500, "evidence_file_stage_failed", "无法克隆该本地企微文件") from error

    def conversation_files(
        self,
        conversation_id: str,
        query: str = "",
        startDate: str = "",
        endDate: str = "",
    ) -> dict:
        _validate_dates(startDate, endDate)
        scan = scan_local_wecom_files(self.wecom_root())
        attachment_index = self._refresh_index(scan)
        indexed_messages = conversation_attachment_index(self.gui_database_path(), conversation_id)
        files_by_title: dict[str, list[dict]] = {}
        for record in scan["files"]:
            files_by_title.setdefault(record["title"].casefold(), []).append(record)
        known_titles = list(files_by_title.keys())

        with _read_archive(self.archive_path()) as connection:
            conversation = connection.execute(
                "SELECT id, title, subtitle FROM conversation_current_state "
                "WHERE id=? AND is_filtered=0",
                (conversation_id,),
            ).fetchone()
            if conversation is None:
                raise _error(404, "evidence_conversation_not_found", "会话不存在或已过滤")
            match, parameters = _message_match(query, startDate, endDate, False)
            rows = connection.execute(
                f"""WITH ordered AS (
                        SELECT {MESSAGE_FIELDS},
                               ROW_NUMBER() OVER (ORDER BY {MESSAGE_ORDER}) AS position
                        FROM messages WHERE conversation_id=?
                    )
                    SELECT * FROM ordered WHERE {match} ORDER BY position""",
                [conversation_id, *parameters],
            ).fetchall()

        items = []
        for row in rows:
            content = row["content"] or ""
            content_cf = content.casefold()
            matched_records = []
            seen_ids = set()
            for title_cf in known_titles:
                if title_cf and title_cf in content_cf:
                    for record in files_by_title[title_cf]:
                        if record["id"] not in seen_ids:
                            seen_ids.add(record["id"])
                            matched_records.append(record)
            mentioned = list(dict.fromkeys(_FILENAME_MENTION_RE.findall(content)))
            indexed_attachment = indexed_messages.get(row["id"])
            if not matched_records and not mentioned and not indexed_attachment:
                continue
            status = (
                "unresolved_local_file"
                if indexed_attachment and not matched_records
                else "not_downloaded_locally"
                if not matched_records
                else "matched"
                if len(matched_records) == 1
                else "ambiguous"
            )
            items.append(
                {
                    "message": {
                        "id": row["id"],
                        "sequencePosition": row["position"],
                        "sentAt": row["sent_at"],
                        "timeContext": row["time_context"],
                        "sender": row["sender"],
                        "direction": row["direction"],
                        "messageType": row["message_type"],
                        "content": content,
                    },
                    "matchStatus": status,
                    "mentionedFilenames": mentioned,
                    "localFiles": [_strip_internal(record) for record in matched_records],
                    "attachmentIndex": indexed_attachment,
                }
            )
        return {
            "conversation": {
                "id": conversation["id"],
                "title": conversation["title"],
                "subtitle": conversation["subtitle"],
            },
            "accessible": scan["accessible"],
            "accessReason": scan["reason"],
            "total": len(items),
            "items": items,
            "attachmentIndex": attachment_index,
        }


def _matches_query(record: dict, matches: list[dict], query_cf: str) -> bool:
    if query_cf in record["title"].casefold():
        return True
    return any(
        query_cf in (item.get("conversationTitle") or "").casefold()
        or query_cf in (item.get("content") or "").casefold()
        for item in matches
    )


def register_local_file_routes(
    app: FastAPI,
    archive_path: Callable[[], Path],
    wecom_root: Callable[[], Path],
    gui_database_path: Callable[[], Path],
) -> None:
    service = LocalFileService(archive_path, wecom_root, gui_database_path)
    app.get("/api/v1/evidence/files")(service.list_files)
    app.get("/api/v1/evidence/files/{file_id}")(service.file_detail)
    app.post("/api/v1/evidence/files/{file_id}/stage")(service.stage_file)
    app.get("/api/v1/evidence/conversations/{conversation_id}/files")(service.conversation_files)
