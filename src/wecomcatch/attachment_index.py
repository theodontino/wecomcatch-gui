"""Persistent metadata index for local WeCom files and archived attachment messages."""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

_PHOTO_REQUEST = re.compile(r"近照|孩子.{0,8}(?:照片|相片|头像|样子)|发.{0,8}(?:照片|相片|近照)")
_PHOTO_REQUEST_MAX_DISTANCE = 12

_SCHEMA = """
CREATE TABLE IF NOT EXISTS local_attachment_files (
    file_id TEXT PRIMARY KEY,
    relative_path TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    extension TEXT NOT NULL,
    category TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    modified_at TEXT NOT NULL,
    available INTEGER NOT NULL DEFAULT 1,
    first_indexed_at TEXT NOT NULL,
    last_indexed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_local_attachment_files_category_available
ON local_attachment_files(category, available, modified_at DESC);

CREATE TABLE IF NOT EXISTS message_attachment_index (
    message_id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    sequence_position INTEGER NOT NULL,
    sent_at TEXT,
    direction TEXT NOT NULL,
    attachment_kind TEXT NOT NULL,
    request_message_id TEXT,
    request_distance INTEGER,
    candidate_state TEXT NOT NULL,
    local_file_id TEXT,
    local_match_kind TEXT NOT NULL,
    indexed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_message_attachment_conversation_position
ON message_attachment_index(conversation_id, sequence_position);
CREATE INDEX IF NOT EXISTS idx_message_attachment_candidate
ON message_attachment_index(candidate_state, conversation_id);

CREATE TABLE IF NOT EXISTS attachment_index_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    refreshed_at TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL DEFAULT '',
    file_count INTEGER NOT NULL,
    available_file_count INTEGER NOT NULL,
    message_attachment_count INTEGER NOT NULL,
    photo_request_candidate_count INTEGER NOT NULL,
    resolved_candidate_count INTEGER NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=5)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA busy_timeout=5000")
    connection.executescript(_SCHEMA)
    columns = {row[1] for row in connection.execute("PRAGMA table_info(attachment_index_state)")}
    if "source_fingerprint" not in columns:
        connection.execute(
            "ALTER TABLE attachment_index_state "
            "ADD COLUMN source_fingerprint TEXT NOT NULL DEFAULT ''"
        )
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def _is_image_attachment(message_type: str, content: str) -> bool:
    kind = message_type.casefold()
    marker = content.casefold()
    return (
        kind in {"image", "photo", "picture"}
        or "[attachment:image]" in marker
        or (kind == "attachment" and "image" in marker)
    )


def _source_fingerprint(archive_path: Path, files: list[dict]) -> str:
    archive_stat = archive_path.stat() if archive_path.is_file() else None
    wal_path = Path(str(archive_path) + "-wal")
    wal_stat = wal_path.stat() if wal_path.is_file() else None
    parts = [
        str(archive_stat.st_size if archive_stat else -1),
        str(archive_stat.st_mtime_ns if archive_stat else -1),
        str(wal_stat.st_size if wal_stat else -1),
        str(wal_stat.st_mtime_ns if wal_stat else -1),
    ]
    for record in sorted(files, key=lambda item: item["id"]):
        parts.extend(
            (
                record["id"],
                str(record["sizeBytes"]),
                record["modifiedAt"],
                record["relativePath"],
            )
        )
    return sha256("\0".join(parts).encode()).hexdigest()


def _exact_local_file_id(content: str, files_by_title: dict[str, list[str]]) -> str | None:
    matches = {
        file_id
        for title, file_ids in files_by_title.items()
        if title and title in content.casefold()
        for file_id in file_ids
    }
    return next(iter(matches)) if len(matches) == 1 else None


def _archive_attachments(
    archive_path: Path,
    files_by_title: dict[str, list[str]],
    indexed_at: str,
) -> list[tuple]:
    if not archive_path.is_file():
        return []
    archive = sqlite3.connect(f"{archive_path.resolve().as_uri()}?mode=ro", uri=True)
    archive.row_factory = sqlite3.Row
    try:
        try:
            rows = archive.execute(
                """SELECT m.id, m.conversation_id, m.sent_at,
                      COALESCE(m.direction, 'unknown') AS direction,
                      m.message_type, m.content,
                      ROW_NUMBER() OVER (
                          PARTITION BY m.conversation_id
                          ORDER BY m.sequence_order, m.created_at, m.rowid
                      ) AS sequence_position
               FROM messages m
               JOIN conversation_current_state c ON c.id=m.conversation_id
               WHERE c.is_filtered=0
               ORDER BY m.conversation_id, sequence_position"""
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    finally:
        archive.close()

    result = []
    current_conversation = None
    last_request = None
    for row in rows:
        conversation_id = row["conversation_id"]
        if conversation_id != current_conversation:
            current_conversation = conversation_id
            last_request = None
        content = row["content"] or ""
        position = int(row["sequence_position"])
        if _PHOTO_REQUEST.search(content):
            last_request = (row["id"], position)
        if not _is_image_attachment(row["message_type"] or "", content):
            continue

        request_message_id = None
        request_distance = None
        candidate_state = "ordinary_attachment"
        if last_request:
            distance = position - last_request[1]
            if 0 < distance <= _PHOTO_REQUEST_MAX_DISTANCE:
                request_message_id = last_request[0]
                request_distance = distance
                candidate_state = (
                    "photo_request_followup"
                    if row["direction"] in {"incoming", "unknown"}
                    else "photo_request_followup_outgoing"
                )

        local_file_id = _exact_local_file_id(content, files_by_title)
        result.append(
            (
                row["id"],
                conversation_id,
                position,
                row["sent_at"],
                row["direction"],
                "image",
                request_message_id,
                request_distance,
                candidate_state,
                local_file_id,
                "exact_title" if local_file_id else "unresolved",
                indexed_at,
            )
        )
    return result


def refresh_attachment_index(
    gui_database_path: Path,
    archive_path: Path,
    scan: dict,
) -> dict:
    """Refresh metadata only. Image bytes remain in the WeCom cache."""
    indexed_at = _now()
    files = scan.get("files", []) if scan.get("accessible") else []
    source_fingerprint = _source_fingerprint(archive_path, files)
    with _connect(gui_database_path) as connection:
        previous = connection.execute(
            "SELECT * FROM attachment_index_state WHERE singleton=1"
        ).fetchone()
    if previous and previous["source_fingerprint"] == source_fingerprint:
        return {
            "refreshedAt": previous["refreshed_at"],
            "fileCount": previous["file_count"],
            "availableFileCount": previous["available_file_count"],
            "messageAttachmentCount": previous["message_attachment_count"],
            "photoRequestCandidateCount": previous["photo_request_candidate_count"],
            "resolvedCandidateCount": previous["resolved_candidate_count"],
            "storesImageBytes": False,
            "unchanged": True,
        }
    files_by_title: dict[str, list[str]] = {}
    for record in files:
        files_by_title.setdefault(str(record.get("title") or "").casefold(), []).append(
            record["id"]
        )
    attachments = _archive_attachments(archive_path, files_by_title, indexed_at)

    with _connect(gui_database_path) as connection:
        connection.execute("UPDATE local_attachment_files SET available=0")
        for record in files:
            connection.execute(
                """INSERT INTO local_attachment_files
                   (file_id, relative_path, title, extension, category, size_bytes,
                    modified_at, available, first_indexed_at, last_indexed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
                   ON CONFLICT(file_id) DO UPDATE SET
                       relative_path=excluded.relative_path,
                       title=excluded.title,
                       extension=excluded.extension,
                       category=excluded.category,
                       size_bytes=excluded.size_bytes,
                       modified_at=excluded.modified_at,
                       available=1,
                       last_indexed_at=excluded.last_indexed_at""",
                (
                    record["id"],
                    record["relativePath"],
                    record["title"],
                    record["extension"],
                    record["category"],
                    int(record["sizeBytes"]),
                    record["modifiedAt"],
                    indexed_at,
                    indexed_at,
                ),
            )
        connection.execute("DELETE FROM message_attachment_index")
        connection.executemany(
            """INSERT INTO message_attachment_index
               (message_id, conversation_id, sequence_position, sent_at, direction,
                attachment_kind, request_message_id, request_distance, candidate_state,
                local_file_id, local_match_kind, indexed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            attachments,
        )
        counts = connection.execute(
            """SELECT
                 (SELECT COUNT(*) FROM local_attachment_files) AS file_count,
                 (SELECT COUNT(*) FROM local_attachment_files WHERE available=1) AS available_file_count,
                 (SELECT COUNT(*) FROM message_attachment_index) AS message_attachment_count,
                 (SELECT COUNT(*) FROM message_attachment_index
                  WHERE candidate_state='photo_request_followup') AS photo_request_candidate_count,
                 (SELECT COUNT(*) FROM message_attachment_index
                  WHERE candidate_state='photo_request_followup'
                    AND local_file_id IS NOT NULL) AS resolved_candidate_count"""
        ).fetchone()
        connection.execute(
            """INSERT INTO attachment_index_state
               (singleton, refreshed_at, source_fingerprint, file_count, available_file_count,
                message_attachment_count, photo_request_candidate_count,
                resolved_candidate_count)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(singleton) DO UPDATE SET
                   refreshed_at=excluded.refreshed_at,
                   source_fingerprint=excluded.source_fingerprint,
                   file_count=excluded.file_count,
                   available_file_count=excluded.available_file_count,
                   message_attachment_count=excluded.message_attachment_count,
                   photo_request_candidate_count=excluded.photo_request_candidate_count,
                   resolved_candidate_count=excluded.resolved_candidate_count""",
            (
                indexed_at,
                source_fingerprint,
                counts["file_count"],
                counts["available_file_count"],
                counts["message_attachment_count"],
                counts["photo_request_candidate_count"],
                counts["resolved_candidate_count"],
            ),
        )
        connection.commit()
    return {
        "refreshedAt": indexed_at,
        "fileCount": counts["file_count"],
        "availableFileCount": counts["available_file_count"],
        "messageAttachmentCount": counts["message_attachment_count"],
        "photoRequestCandidateCount": counts["photo_request_candidate_count"],
        "resolvedCandidateCount": counts["resolved_candidate_count"],
        "storesImageBytes": False,
        "unchanged": False,
    }


def conversation_attachment_index(gui_database_path: Path, conversation_id: str) -> dict:
    if not gui_database_path.is_file():
        return {}
    connection = sqlite3.connect(
        f"{gui_database_path.resolve().as_uri()}?mode=ro", uri=True, timeout=1
    )
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            """SELECT message_id, request_message_id, request_distance,
                      candidate_state, local_file_id, local_match_kind
               FROM message_attachment_index
               WHERE conversation_id=?""",
            (conversation_id,),
        ).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        connection.close()
    return {
        row["message_id"]: {
            "candidateState": row["candidate_state"],
            "requestMessageId": row["request_message_id"],
            "requestDistance": row["request_distance"],
            "localFileId": row["local_file_id"],
            "localMatchKind": row["local_match_kind"],
        }
        for row in rows
    }
