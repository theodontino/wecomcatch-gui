"""Independent WCC GUI persistence. Never opens the Student Track database."""

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from .paths import GUI_DATABASE_PATH


CANDIDATE_STATUSES = {
    "pending_mapping",
    "pending_review",
    "confirmed",
    "exported",
    "ignored",
}

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS directory_snapshots (
    version TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    scope_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS contact_mappings (
    conversation_id TEXT PRIMARY KEY,
    conversation_title TEXT NOT NULL,
    student_id TEXT NOT NULL,
    student_business_id TEXT NOT NULL,
    student_name TEXT NOT NULL,
    snapshot_version TEXT NOT NULL REFERENCES directory_snapshots(version),
    confirmed_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'valid'
);

CREATE TABLE IF NOT EXISTS extraction_candidates (
    id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    conversation_title TEXT NOT NULL,
    student_id TEXT,
    student_business_id TEXT,
    student_name TEXT,
    session_code TEXT,
    occurred_at TEXT,
    target TEXT NOT NULL DEFAULT '家长',
    summary TEXT NOT NULL,
    confidence TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    source_message_ids_json TEXT NOT NULL,
    model_provider TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    extraction_version TEXT NOT NULL,
    snapshot_version TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    exported_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_candidates_status ON extraction_candidates(status);
CREATE INDEX IF NOT EXISTS idx_candidates_conversation ON extraction_candidates(conversation_id);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect_gui():
    GUI_DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(GUI_DATABASE_PATH, timeout=1)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=1000")
        yield connection
        connection.commit()
    finally:
        connection.close()


def initialize_gui_database() -> None:
    with connect_gui() as connection:
        connection.executescript(SCHEMA)


def save_directory_snapshot(payload: dict) -> dict:
    initialize_gui_database()
    now = utc_now()
    with connect_gui() as connection:
        connection.execute(
            """INSERT OR IGNORE INTO directory_snapshots
               (version, source, scope_json, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?)""",
            (
                payload["version"],
                payload["source"],
                json.dumps(payload.get("scope") or {}, ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
                now,
            ),
        )
    return {"version": payload["version"], "createdAt": now}


def get_directory_snapshot(version: str) -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT payload_json FROM directory_snapshots WHERE version=?", (version,)
        ).fetchone()
    if row is None:
        raise ValueError("directory snapshot not found")
    return json.loads(row["payload_json"])


def list_directory_snapshots() -> list:
    initialize_gui_database()
    with connect_gui() as connection:
        rows = connection.execute(
            "SELECT version, source, scope_json, created_at FROM directory_snapshots "
            "ORDER BY created_at DESC"
        ).fetchall()
    return [
        {
            "version": row["version"],
            "source": row["source"],
            "scope": json.loads(row["scope_json"]),
            "createdAt": row["created_at"],
        }
        for row in rows
    ]


def save_mapping(mapping: dict) -> dict:
    snapshot = get_directory_snapshot(mapping["snapshotVersion"])
    matches = [item for item in snapshot["students"] if item["id"] == mapping["studentId"]]
    if len(matches) != 1:
        raise ValueError("student must exist exactly once in the selected snapshot")
    student = matches[0]
    now = utc_now()
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO contact_mappings
               (conversation_id, conversation_title, student_id, student_business_id,
                student_name, snapshot_version, confirmed_at, status)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'valid')
               ON CONFLICT(conversation_id) DO UPDATE SET
                 conversation_title=excluded.conversation_title,
                 student_id=excluded.student_id,
                 student_business_id=excluded.student_business_id,
                 student_name=excluded.student_name,
                 snapshot_version=excluded.snapshot_version,
                 confirmed_at=excluded.confirmed_at,
                 status='valid'""",
            (
                mapping["conversationId"], mapping["conversationTitle"], student["id"],
                student["studentId"], student["name"], mapping["snapshotVersion"], now,
            ),
        )
    return {**mapping, "studentBusinessId": student["studentId"], "studentName": student["name"], "confirmedAt": now, "status": "valid"}


def list_mappings(current_titles: dict = None) -> list:
    initialize_gui_database()
    current_titles = current_titles or {}
    with connect_gui() as connection:
        active_snapshot_row = connection.execute(
            "SELECT payload_json FROM directory_snapshots ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        active_snapshot = (
            json.loads(active_snapshot_row["payload_json"])
            if active_snapshot_row is not None else None
        )
        rows = connection.execute(
            "SELECT * FROM contact_mappings ORDER BY confirmed_at DESC"
        ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            status = item["status"]
            if item["conversation_id"] in current_titles and current_titles[item["conversation_id"]] != item["conversation_title"]:
                status = "title_changed"
            try:
                snapshot = get_directory_snapshot(item["snapshot_version"])
                if not any(student["id"] == item["student_id"] for student in snapshot["students"]):
                    status = "student_out_of_scope"
                if active_snapshot is not None and not any(
                    student["id"] == item["student_id"]
                    for student in active_snapshot["students"]
                ):
                    status = "student_out_of_scope"
            except ValueError:
                status = "snapshot_missing"
            output.append({
                "conversationId": item["conversation_id"],
                "conversationTitle": item["conversation_title"],
                "studentId": item["student_id"],
                "studentBusinessId": item["student_business_id"],
                "studentName": item["student_name"],
                "snapshotVersion": item["snapshot_version"],
                "confirmedAt": item["confirmed_at"],
                "status": status,
            })
    return output


def create_candidate(payload: dict) -> dict:
    initialize_gui_database()
    evidence = payload.get("evidence") or []
    message_ids = list(dict.fromkeys(
        [str(item.get("messageId") or "").strip() for item in evidence]
        + [str(item).strip() for item in payload.get("sourceMessageIds") or []]
    ))
    message_ids = [item for item in message_ids if item]
    if not payload.get("summary", "").strip():
        raise ValueError("candidate summary cannot be empty")
    candidate_id = payload.get("id") or f"candidate-{uuid.uuid4()}"
    status = payload.get("status") or ("pending_review" if payload.get("studentId") else "pending_mapping")
    if status not in CANDIDATE_STATUSES:
        raise ValueError("invalid candidate status")
    now = utc_now()
    values = (
        candidate_id, status, payload["conversationId"], payload["conversationTitle"],
        payload.get("studentId"), payload.get("studentBusinessId"), payload.get("studentName"),
        payload.get("sessionCode"), payload.get("occurredAt"), payload.get("target") or "家长",
        payload["summary"].strip(), payload.get("confidence") or "medium",
        json.dumps(evidence, ensure_ascii=False), json.dumps(message_ids, ensure_ascii=False),
        payload.get("modelProvider") or "deterministic",
        payload.get("modelName") or "manual",
        payload.get("modelVersion") or "local",
        payload.get("extractionVersion") or "1",
        payload.get("snapshotVersion"), now, now,
    )
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO extraction_candidates
               (id, status, conversation_id, conversation_title, student_id,
                student_business_id, student_name, session_code, occurred_at, target,
                summary, confidence, evidence_json, source_message_ids_json,
                model_provider, model_name, model_version, extraction_version,
                snapshot_version, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            values,
        )
    return get_candidate(candidate_id)


def _candidate_from_row(row) -> dict:
    item = dict(row)
    return {
        "id": item["id"], "status": item["status"],
        "conversationId": item["conversation_id"], "conversationTitle": item["conversation_title"],
        "studentId": item["student_id"], "studentBusinessId": item["student_business_id"],
        "studentName": item["student_name"], "sessionCode": item["session_code"],
        "occurredAt": item["occurred_at"], "target": item["target"],
        "summary": item["summary"], "confidence": item["confidence"],
        "evidence": json.loads(item["evidence_json"]),
        "sourceMessageIds": json.loads(item["source_message_ids_json"]),
        "modelProvider": item["model_provider"], "modelName": item["model_name"],
        "modelVersion": item["model_version"], "extractionVersion": item["extraction_version"],
        "snapshotVersion": item["snapshot_version"], "createdAt": item["created_at"],
        "updatedAt": item["updated_at"], "exportedAt": item["exported_at"],
    }


def get_candidate(candidate_id: str) -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT * FROM extraction_candidates WHERE id=?", (candidate_id,)
        ).fetchone()
    if row is None:
        raise ValueError("candidate not found")
    return _candidate_from_row(row)


def list_candidates(status: str = "") -> list:
    initialize_gui_database()
    with connect_gui() as connection:
        rows = connection.execute(
            "SELECT * FROM extraction_candidates "
            + ("WHERE status=? " if status else "")
            + "ORDER BY updated_at DESC",
            (status,) if status else (),
        ).fetchall()
    return [_candidate_from_row(row) for row in rows]


def update_candidate_status(candidate_ids: list, status: str) -> list:
    if status not in CANDIDATE_STATUSES:
        raise ValueError("invalid candidate status")
    unique_ids = list(dict.fromkeys(candidate_ids))
    if not unique_ids or len(unique_ids) > 50:
        raise ValueError("batch must contain between 1 and 50 candidates")
    now = utc_now()
    with connect_gui() as connection:
        for candidate_id in unique_ids:
            row = connection.execute(
                "SELECT student_id, session_code, summary, source_message_ids_json "
                "FROM extraction_candidates WHERE id=?", (candidate_id,)
            ).fetchone()
            if row is None:
                raise ValueError(f"candidate not found: {candidate_id}")
            if status == "confirmed" and (
                not row["student_id"] or not row["session_code"] or not row["summary"].strip()
                or not json.loads(row["source_message_ids_json"])
            ):
                raise ValueError("confirmed candidates require mapping, session, summary and evidence")
            connection.execute(
                """UPDATE extraction_candidates
                   SET status=?, updated_at=?,
                       exported_at=CASE WHEN ?='exported' THEN ? ELSE exported_at END
                   WHERE id=?""",
                (status, now, status, now, candidate_id),
            )
    return [get_candidate(candidate_id) for candidate_id in unique_ids]


def save_setting(key: str, value) -> None:
    initialize_gui_database()
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json,
               updated_at=excluded.updated_at""",
            (key, json.dumps(value, ensure_ascii=False), utc_now()),
        )


def load_settings() -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        rows = connection.execute("SELECT key, value_json FROM settings ORDER BY key").fetchall()
    return {row["key"]: json.loads(row["value_json"]) for row in rows}


def purge_terminal_candidates(retention_days: int) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    initialize_gui_database()
    with connect_gui() as connection:
        cursor = connection.execute(
            """DELETE FROM extraction_candidates
               WHERE status IN ('exported', 'ignored') AND updated_at < ?""",
            (cutoff,),
        )
    return cursor.rowcount


def delete_review_data() -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        counts = {
            "candidates": connection.execute(
                "SELECT COUNT(*) FROM extraction_candidates"
            ).fetchone()[0],
            "mappings": connection.execute(
                "SELECT COUNT(*) FROM contact_mappings"
            ).fetchone()[0],
            "snapshots": connection.execute(
                "SELECT COUNT(*) FROM directory_snapshots"
            ).fetchone()[0],
        }
        connection.execute("DELETE FROM extraction_candidates")
        connection.execute("DELETE FROM contact_mappings")
        connection.execute("DELETE FROM directory_snapshots")
    return counts
