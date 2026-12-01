"""Independent WCC GUI persistence. Never opens the Student Track database."""

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from .paths import GUI_DATABASE_PATH

CANDIDATE_STATUSES = {
    "pending_mapping",
    "pending_review",
    "confirmed",
    "exported",
    "ignored",
}

PIPELINE_RUN_STATUSES = {
    "running",
    "checkpoint",
    "completed",
    "failed",
    "noop",
}
PIPELINE_EVENT_OPERATIONS = {
    "roster_gate",
    "semantic_triage",
    "triage_retry",
    "manual_alignment",
    "student_track_delivery",
    "batch_status_update",
}
PIPELINE_EVENT_OUTCOMES = {
    "completed",
    "checkpoint",
    "failed",
    "blocked",
    "noop",
}
PIPELINE_SAFE_METRIC_KEYS = {
    "gatedCount",
    "staleArchivedCount",
    "scopedConversationCount",
    "processedCount",
    "remainingCount",
    "pendingCount",
    "readyCount",
    "archivedCount",
    "needsTriageCount",
    "pendingAlignmentCount",
    "deliveredCount",
    "deliveryFailedCount",
    "attemptFailureCount",
    "failedCount",
    "unresolvedItemCount",
    "studentCount",
    "draftCount",
    "rememberSource",
    "hasMore",
    "resultingStatus",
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

CREATE TABLE IF NOT EXISTS conversation_summary_versions (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    conversation_title TEXT NOT NULL,
    summary TEXT NOT NULL,
    delta_summary TEXT NOT NULL,
    source_message_ids_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    first_sequence INTEGER NOT NULL,
    last_sequence INTEGER NOT NULL,
    first_message_at TEXT,
    last_message_at TEXT,
    chunk_fingerprint TEXT NOT NULL,
    cumulative_fingerprint TEXT NOT NULL,
    previous_summary_id TEXT,
    model_provider TEXT NOT NULL,
    model_name TEXT NOT NULL,
    model_version TEXT NOT NULL,
    summary_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'legacy_all',
    focus TEXT,
    valuable_fragments_json TEXT NOT NULL DEFAULT '[]',
    candidate_actions_json TEXT NOT NULL DEFAULT '[]',
    direction_counts_json TEXT NOT NULL DEFAULT '{}',
    pool_fingerprint TEXT NOT NULL DEFAULT '',
    build_id TEXT,
    is_committed INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_summary_chunk_version
    ON conversation_summary_versions(conversation_id, scope, chunk_fingerprint, summary_version);
CREATE INDEX IF NOT EXISTS idx_summary_conversation_created
    ON conversation_summary_versions(conversation_id, scope, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_summary_message_range
    ON conversation_summary_versions(first_message_at, last_message_at);

CREATE TABLE IF NOT EXISTS summary_reports (
    id TEXT PRIMARY KEY,
    period_type TEXT NOT NULL,
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    timezone TEXT NOT NULL,
    title TEXT NOT NULL,
    content_markdown TEXT NOT NULL,
    summary_ids_json TEXT NOT NULL,
    source_fingerprint TEXT NOT NULL,
    created_at TEXT NOT NULL,
    scope TEXT NOT NULL DEFAULT 'feedback_only'
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_report_period_source
    ON summary_reports(period_type, period_start, period_end, source_fingerprint, scope);
CREATE INDEX IF NOT EXISTS idx_report_created ON summary_reports(created_at DESC);

CREATE TABLE IF NOT EXISTS saved_search_answers (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    retrieval_query TEXT NOT NULL,
    answer TEXT NOT NULL,
    status TEXT NOT NULL,
    filters_json TEXT NOT NULL,
    citations_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_saved_search_answers_created
    ON saved_search_answers(created_at DESC);

CREATE TABLE IF NOT EXISTS triage_segments (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    source_watermark INTEGER NOT NULL,
    conversation_id TEXT NOT NULL,
    conversation_title TEXT NOT NULL,
    time_start TEXT,
    time_end TEXT,
    message_ids_json TEXT NOT NULL,
    input_message_ids_json TEXT NOT NULL DEFAULT '[]',
    fingerprint TEXT NOT NULL,
    decision TEXT NOT NULL,
    status TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    classifier TEXT NOT NULL,
    model_profile_id TEXT,
    model_name TEXT,
    directory_version TEXT,
    semester_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    deferred_at TEXT,
    trashed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_triage_status ON triage_segments(status, updated_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_triage_fingerprint ON triage_segments(fingerprint);
CREATE INDEX IF NOT EXISTS idx_triage_exception_state
    ON triage_segments(trashed_at, deferred_at, updated_at DESC);

CREATE TABLE IF NOT EXISTS triage_student_links (
    segment_id TEXT NOT NULL REFERENCES triage_segments(id) ON DELETE CASCADE,
    student_id TEXT NOT NULL,
    student_business_id TEXT NOT NULL,
    student_name TEXT NOT NULL,
    class_id TEXT,
    match_method TEXT NOT NULL,
    match_status TEXT NOT NULL,
    PRIMARY KEY (segment_id, student_id)
);

CREATE TABLE IF NOT EXISTS triage_unmatched_names (
    segment_id TEXT NOT NULL REFERENCES triage_segments(id) ON DELETE CASCADE,
    student_name TEXT NOT NULL,
    PRIMARY KEY (segment_id, student_name)
);

CREATE TABLE IF NOT EXISTS retired_student_identities (
    student_name TEXT PRIMARY KEY,
    last_message_at TEXT NOT NULL,
    threshold_months INTEGER NOT NULL,
    archived_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_identity_mappings (
    source_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    identity_kind TEXT NOT NULL,
    identity_key TEXT NOT NULL,
    conversation_title TEXT NOT NULL,
    student_id TEXT NOT NULL,
    student_business_id TEXT NOT NULL,
    student_name TEXT NOT NULL,
    snapshot_version TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'valid',
    PRIMARY KEY (source_id, conversation_id, identity_kind, identity_key)
);

CREATE TABLE IF NOT EXISTS delivery_ledger (
    segment_id TEXT PRIMARY KEY REFERENCES triage_segments(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    remote_status TEXT,
    last_error TEXT,
    delivered_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS triage_source_watermarks (
    source_id TEXT PRIMARY KEY,
    source_watermark INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS roster_gate_watermarks (
    source_id TEXT PRIMARY KEY,
    source_watermark INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    trigger TEXT NOT NULL,
    status TEXT NOT NULL,
    model_profile_id TEXT,
    model_name TEXT,
    started_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT,
    gated_count INTEGER NOT NULL DEFAULT 0,
    processed_count INTEGER NOT NULL DEFAULT 0,
    pending_count INTEGER NOT NULL DEFAULT 0,
    ready_count INTEGER NOT NULL DEFAULT 0,
    archived_count INTEGER NOT NULL DEFAULT 0,
    needs_triage_count INTEGER NOT NULL DEFAULT 0,
    pending_alignment_count INTEGER NOT NULL DEFAULT 0,
    delivered_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    last_error_code TEXT
);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_source_time
    ON pipeline_runs(source_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_status_time
    ON pipeline_runs(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS pipeline_events (
    id TEXT PRIMARY KEY,
    run_id TEXT REFERENCES pipeline_runs(id) ON DELETE SET NULL,
    source_id TEXT NOT NULL,
    operation TEXT NOT NULL,
    outcome TEXT NOT NULL,
    item_count INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    metrics_json TEXT NOT NULL,
    error_code TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_pipeline_events_run_time
    ON pipeline_events(run_id, created_at);
CREATE INDEX IF NOT EXISTS idx_pipeline_events_operation_time
    ON pipeline_events(operation, created_at DESC);

CREATE TABLE IF NOT EXISTS handoff_package_lineage (
    package_id TEXT PRIMARY KEY,
    root_package_id TEXT NOT NULL,
    parent_package_id TEXT,
    revision_number INTEGER NOT NULL,
    segment_id TEXT NOT NULL,
    fingerprint_algorithm TEXT NOT NULL,
    evidence_fingerprint TEXT NOT NULL,
    status TEXT NOT NULL,
    package_sha256 TEXT,
    diff_summary_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    published_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_handoff_lineage_root_revision
    ON handoff_package_lineage(root_package_id, revision_number DESC);
CREATE INDEX IF NOT EXISTS idx_handoff_lineage_status
    ON handoff_package_lineage(status, updated_at DESC);
"""

_SCHEMA_LOCK = threading.Lock()
_INITIALIZED_DATABASES = set()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def connect_gui(*, read_only: bool = False):
    if read_only:
        connection = sqlite3.connect(
            GUI_DATABASE_PATH.resolve().as_uri() + "?mode=ro", uri=True, timeout=1
        )
    else:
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
    database_key = str(GUI_DATABASE_PATH.resolve())
    if database_key in _INITIALIZED_DATABASES:
        return
    with _SCHEMA_LOCK:
        if database_key in _INITIALIZED_DATABASES:
            return
        with connect_gui() as connection:
            connection.executescript(SCHEMA)
            _apply_triage_exception_columns(connection)
            _apply_triage_input_message_ids_column(connection)
            _apply_summary_report_scope_column(connection)
            _apply_summary_v2_columns(connection)
            _apply_saved_search_evidence_column(connection)
            connection.execute("DROP INDEX IF EXISTS idx_report_period_source")
            connection.execute(
                """CREATE UNIQUE INDEX idx_report_period_source
                   ON summary_reports(period_type, period_start, period_end, source_fingerprint, scope)"""
            )
            connection.execute("DROP INDEX IF EXISTS idx_summary_chunk_version")
            connection.execute(
                """CREATE INDEX idx_summary_chunk_version
                   ON conversation_summary_versions(
                     conversation_id, scope, chunk_fingerprint, summary_version
                   )"""
            )
        _INITIALIZED_DATABASES.add(database_key)


def _apply_triage_exception_columns(connection) -> None:
    """Idempotent migration: add deferred_at / trashed_at to triage_segments.

    Earlier installations predate the exception center (v0.3.0). CREATE TABLE in
    SCHEMA already includes the columns for new databases, but live databases
    created by v0.2.x need an ALTER. PRAGMA table_info is used to detect the
    columns and skip the ALTER when they already exist.
    """
    existing = {
        row["name"] for row in connection.execute("PRAGMA table_info(triage_segments)").fetchall()
    }
    if "deferred_at" not in existing:
        connection.execute("ALTER TABLE triage_segments ADD COLUMN deferred_at TEXT")
    if "trashed_at" not in existing:
        connection.execute("ALTER TABLE triage_segments ADD COLUMN trashed_at TEXT")
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_triage_exception_state"
        " ON triage_segments(trashed_at, deferred_at, updated_at DESC)"
    )


def _apply_triage_input_message_ids_column(connection) -> None:
    """Track all model inputs separately from the result's relevant evidence IDs."""
    existing = {
        row["name"] for row in connection.execute("PRAGMA table_info(triage_segments)").fetchall()
    }
    if "input_message_ids_json" not in existing:
        connection.execute(
            "ALTER TABLE triage_segments "
            "ADD COLUMN input_message_ids_json TEXT NOT NULL DEFAULT '[]'"
        )
        connection.execute("UPDATE triage_segments SET input_message_ids_json=message_ids_json")


def _apply_summary_report_scope_column(connection) -> None:
    """Idempotent migration: add scope to summary_reports (v0.3.0).

    Reports generated before the valid message pool always defaulted to
    ``feedback_only``; backfill that value so historical reports keep
    rendering under the new scope selector.
    """
    existing = {
        row["name"] for row in connection.execute("PRAGMA table_info(summary_reports)").fetchall()
    }
    if "scope" not in existing:
        connection.execute(
            "ALTER TABLE summary_reports ADD COLUMN scope TEXT NOT NULL DEFAULT 'feedback_only'"
        )


def _apply_summary_v2_columns(connection) -> None:
    """Add v2 summary metadata without rewriting historical summaries."""
    existing = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(conversation_summary_versions)").fetchall()
    }
    additions = {
        "scope": "TEXT NOT NULL DEFAULT 'legacy_all'",
        "focus": "TEXT",
        "valuable_fragments_json": "TEXT NOT NULL DEFAULT '[]'",
        "candidate_actions_json": "TEXT NOT NULL DEFAULT '[]'",
        "direction_counts_json": "TEXT NOT NULL DEFAULT '{}'",
        "pool_fingerprint": "TEXT NOT NULL DEFAULT ''",
        "build_id": "TEXT",
        "is_committed": "INTEGER NOT NULL DEFAULT 1",
    }
    for name, declaration in additions.items():
        if name not in existing:
            connection.execute(
                f"ALTER TABLE conversation_summary_versions ADD COLUMN {name} {declaration}"
            )
    connection.execute(
        "CREATE INDEX IF NOT EXISTS idx_summary_conversation_scope_created "
        "ON conversation_summary_versions(conversation_id, scope, created_at DESC)"
    )


def _apply_saved_search_evidence_column(connection) -> None:
    existing = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(saved_search_answers)").fetchall()
    }
    if "evidence_json" not in existing:
        connection.execute(
            "ALTER TABLE saved_search_answers ADD COLUMN evidence_json TEXT NOT NULL DEFAULT '[]'"
        )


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


def latest_directory_supports(capability: str, max_age_hours: int = 24) -> bool:
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT payload_json, created_at FROM directory_snapshots "
            "ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
    if row is None:
        return False
    try:
        created_at = datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))
        payload = json.loads(row["payload_json"])
    except (ValueError, TypeError, json.JSONDecodeError):
        return False
    if created_at.tzinfo is None or datetime.now(timezone.utc) - created_at > timedelta(
        hours=max_age_hours
    ):
        return False
    return capability in (payload.get("capabilities") or [])


def record_handoff_lineage_baseline(
    package_id: str,
    segment_id: str,
    evidence_fingerprint: str,
    package_sha256: str,
) -> None:
    initialize_gui_database()
    now = utc_now()
    with connect_gui() as connection:
        connection.execute(
            """INSERT OR IGNORE INTO handoff_package_lineage
               (package_id, root_package_id, parent_package_id, revision_number,
                segment_id, fingerprint_algorithm, evidence_fingerprint, status,
                package_sha256, diff_summary_json, created_at, updated_at, published_at)
               VALUES (?, ?, NULL, 1, ?, 'handoff-evidence-v1', ?, 'published',
                       ?, '{}', ?, ?, ?)""",
            (
                package_id,
                package_id,
                segment_id,
                evidence_fingerprint,
                package_sha256,
                now,
                now,
                now,
            ),
        )


def upsert_handoff_revision_candidate(
    root_package_id: str,
    segment_id: str,
    evidence_fingerprint: str,
    diff_summary: dict,
) -> dict:
    initialize_gui_database()
    now = utc_now()
    with connect_gui() as connection:
        published = connection.execute(
            """SELECT * FROM handoff_package_lineage
               WHERE root_package_id=? AND status='published'
               ORDER BY revision_number DESC LIMIT 1""",
            (root_package_id,),
        ).fetchone()
        if published is None:
            raise ValueError("handoff lineage baseline not found")
        candidate = connection.execute(
            """SELECT * FROM handoff_package_lineage
               WHERE root_package_id=? AND status='candidate'
               ORDER BY revision_number DESC LIMIT 1""",
            (root_package_id,),
        ).fetchone()
        revision_number = int(published["revision_number"]) + 1
        package_id = f"{root_package_id}.r{revision_number}"
        values = (
            published["package_id"],
            segment_id,
            evidence_fingerprint,
            json.dumps(diff_summary, ensure_ascii=False, sort_keys=True),
            now,
            package_id,
        )
        if candidate is None:
            connection.execute(
                """INSERT INTO handoff_package_lineage
                   (package_id, root_package_id, parent_package_id, revision_number,
                    segment_id, fingerprint_algorithm, evidence_fingerprint, status,
                    diff_summary_json, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, 'handoff-evidence-v1', ?, 'candidate', ?, ?, ?)""",
                (
                    package_id,
                    root_package_id,
                    published["package_id"],
                    revision_number,
                    segment_id,
                    evidence_fingerprint,
                    json.dumps(diff_summary, ensure_ascii=False, sort_keys=True),
                    now,
                    now,
                ),
            )
        elif candidate["evidence_fingerprint"] != evidence_fingerprint:
            connection.execute(
                """UPDATE handoff_package_lineage SET
                     parent_package_id=?, segment_id=?, evidence_fingerprint=?,
                     diff_summary_json=?, updated_at=?
                   WHERE package_id=?""",
                values,
            )
        row = connection.execute(
            "SELECT * FROM handoff_package_lineage WHERE package_id=?", (package_id,)
        ).fetchone()
    return _handoff_lineage_row(row)


def get_handoff_lineage_item(package_id: str) -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT * FROM handoff_package_lineage WHERE package_id=?", (package_id,)
        ).fetchone()
    if row is None:
        raise ValueError("handoff lineage item not found")
    return _handoff_lineage_row(row)


def list_handoff_lineage(status: str = "") -> list:
    initialize_gui_database()
    query = "SELECT * FROM handoff_package_lineage"
    params: tuple = ()
    if status:
        query += " WHERE status=?"
        params = (status,)
    query += " ORDER BY updated_at DESC, revision_number DESC"
    with connect_gui() as connection:
        rows = connection.execute(query, params).fetchall()
    return [_handoff_lineage_row(row) for row in rows]


def mark_handoff_revision_published(package_id: str, package_sha256: str) -> dict:
    initialize_gui_database()
    now = utc_now()
    with connect_gui() as connection:
        cursor = connection.execute(
            """UPDATE handoff_package_lineage SET
                 status='published', package_sha256=?, published_at=?, updated_at=?
               WHERE package_id=? AND status='candidate'""",
            (package_sha256, now, now, package_id),
        )
        if cursor.rowcount != 1:
            raise ValueError("handoff revision is not a publishable candidate")
        row = connection.execute(
            "SELECT * FROM handoff_package_lineage WHERE package_id=?", (package_id,)
        ).fetchone()
    return _handoff_lineage_row(row)


def _handoff_lineage_row(row) -> dict:
    return {
        "packageId": row["package_id"],
        "rootPackageId": row["root_package_id"],
        "parentPackageId": row["parent_package_id"],
        "revisionNumber": int(row["revision_number"]),
        "segmentId": row["segment_id"],
        "fingerprintAlgorithm": row["fingerprint_algorithm"],
        "evidenceFingerprint": row["evidence_fingerprint"],
        "status": row["status"],
        "packageSha256": row["package_sha256"],
        "diffSummary": json.loads(row["diff_summary_json"] or "{}"),
        "createdAt": row["created_at"],
        "updatedAt": row["updated_at"],
        "publishedAt": row["published_at"],
    }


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
                mapping["conversationId"],
                mapping["conversationTitle"],
                student["id"],
                student["studentId"],
                student["name"],
                mapping["snapshotVersion"],
                now,
            ),
        )
    return {
        **mapping,
        "studentBusinessId": student["studentId"],
        "studentName": student["name"],
        "confirmedAt": now,
        "status": "valid",
    }


def list_mappings(current_titles: dict = None) -> list:
    initialize_gui_database()
    current_titles = current_titles or {}
    with connect_gui() as connection:
        active_snapshot_row = connection.execute(
            "SELECT payload_json FROM directory_snapshots ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        active_snapshot = (
            json.loads(active_snapshot_row["payload_json"])
            if active_snapshot_row is not None
            else None
        )
        rows = connection.execute(
            "SELECT * FROM contact_mappings ORDER BY confirmed_at DESC"
        ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            status = item["status"]
            if (
                item["conversation_id"] in current_titles
                and current_titles[item["conversation_id"]] != item["conversation_title"]
            ):
                status = "title_changed"
            try:
                snapshot = get_directory_snapshot(item["snapshot_version"])
                if not any(student["id"] == item["student_id"] for student in snapshot["students"]):
                    status = "student_out_of_scope"
                if active_snapshot is not None and not any(
                    student["id"] == item["student_id"] for student in active_snapshot["students"]
                ):
                    status = "student_out_of_scope"
            except ValueError:
                status = "snapshot_missing"
            output.append(
                {
                    "conversationId": item["conversation_id"],
                    "conversationTitle": item["conversation_title"],
                    "studentId": item["student_id"],
                    "studentBusinessId": item["student_business_id"],
                    "studentName": item["student_name"],
                    "snapshotVersion": item["snapshot_version"],
                    "confirmedAt": item["confirmed_at"],
                    "status": status,
                }
            )
    return output


def create_candidate(payload: dict) -> dict:
    initialize_gui_database()
    evidence = payload.get("evidence") or []
    message_ids = list(
        dict.fromkeys(
            [str(item.get("messageId") or "").strip() for item in evidence]
            + [str(item).strip() for item in payload.get("sourceMessageIds") or []]
        )
    )
    message_ids = [item for item in message_ids if item]
    if not payload.get("summary", "").strip():
        raise ValueError("candidate summary cannot be empty")
    candidate_id = payload.get("id") or f"candidate-{uuid.uuid4()}"
    status = payload.get("status") or (
        "pending_review" if payload.get("studentId") else "pending_mapping"
    )
    if status not in CANDIDATE_STATUSES:
        raise ValueError("invalid candidate status")
    now = utc_now()
    values = (
        candidate_id,
        status,
        payload["conversationId"],
        payload["conversationTitle"],
        payload.get("studentId"),
        payload.get("studentBusinessId"),
        payload.get("studentName"),
        payload.get("sessionCode"),
        payload.get("occurredAt"),
        payload.get("target") or "家长",
        payload["summary"].strip(),
        payload.get("confidence") or "medium",
        json.dumps(evidence, ensure_ascii=False),
        json.dumps(message_ids, ensure_ascii=False),
        payload.get("modelProvider") or "deterministic",
        payload.get("modelName") or "manual",
        payload.get("modelVersion") or "local",
        payload.get("extractionVersion") or "1",
        payload.get("snapshotVersion"),
        now,
        now,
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
        "id": item["id"],
        "status": item["status"],
        "conversationId": item["conversation_id"],
        "conversationTitle": item["conversation_title"],
        "studentId": item["student_id"],
        "studentBusinessId": item["student_business_id"],
        "studentName": item["student_name"],
        "sessionCode": item["session_code"],
        "occurredAt": item["occurred_at"],
        "target": item["target"],
        "summary": item["summary"],
        "confidence": item["confidence"],
        "evidence": json.loads(item["evidence_json"]),
        "sourceMessageIds": json.loads(item["source_message_ids_json"]),
        "modelProvider": item["model_provider"],
        "modelName": item["model_name"],
        "modelVersion": item["model_version"],
        "extractionVersion": item["extraction_version"],
        "snapshotVersion": item["snapshot_version"],
        "createdAt": item["created_at"],
        "updatedAt": item["updated_at"],
        "exportedAt": item["exported_at"],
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
                "FROM extraction_candidates WHERE id=?",
                (candidate_id,),
            ).fetchone()
            if row is None:
                raise ValueError(f"candidate not found: {candidate_id}")
            if status == "confirmed" and (
                not row["student_id"]
                or not row["session_code"]
                or not row["summary"].strip()
                or not json.loads(row["source_message_ids_json"])
            ):
                raise ValueError(
                    "confirmed candidates require mapping, session, summary and evidence"
                )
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


def load_settings(*, read_only: bool = False) -> dict:
    if not read_only:
        initialize_gui_database()
    with connect_gui(read_only=read_only) as connection:
        rows = connection.execute("SELECT key, value_json FROM settings ORDER BY key").fetchall()
    return {row["key"]: json.loads(row["value_json"]) for row in rows}


def get_triage_watermark(source_id: str) -> int:
    """Return the durable cursor, backfilled from segments created before cursors."""
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT source_watermark FROM triage_source_watermarks WHERE source_id=?",
            (source_id,),
        ).fetchone()
        if row is not None:
            return int(row["source_watermark"])
        legacy = connection.execute(
            "SELECT MAX(source_watermark) AS source_watermark "
            "FROM triage_segments WHERE source_id=?",
            (source_id,),
        ).fetchone()
    return int(legacy["source_watermark"] or 0)


def save_triage_watermark(source_id: str, source_watermark: int) -> int:
    initialize_gui_database()
    bounded = max(0, int(source_watermark))
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO triage_source_watermarks
               (source_id, source_watermark, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(source_id) DO UPDATE SET
                 source_watermark=MAX(source_watermark, excluded.source_watermark),
                 updated_at=excluded.updated_at""",
            (source_id, bounded, utc_now()),
        )
        row = connection.execute(
            "SELECT source_watermark FROM triage_source_watermarks WHERE source_id=?",
            (source_id,),
        ).fetchone()
    return int(row["source_watermark"])


def invalidate_triage_for_messages(message_ids: list[str]) -> list[str]:
    """Requeue internal triage decisions affected by corrected archive metadata.

    This does not mutate or republish any immutable Student Track package.
    """
    identifiers = set(message_ids)
    if not identifiers:
        return []
    initialize_gui_database()
    changed = []
    now = utc_now()
    with connect_gui() as connection:
        rows = connection.execute(
            "SELECT id, status, message_ids_json, input_message_ids_json, trashed_at "
            "FROM triage_segments"
        ).fetchall()
        for row in rows:
            if row["trashed_at"] is not None or row["status"] in {
                "delivered",
                "handoff_published",
            }:
                continue
            referenced = set(
                json.loads(row["input_message_ids_json"] or row["message_ids_json"] or "[]")
            )
            if not identifiers.intersection(referenced):
                continue
            connection.execute(
                """UPDATE triage_segments
                   SET decision='pending_triage', status='pending_triage',
                       classifier='direction-repair-invalidation', updated_at=?
                   WHERE id=?""",
                (now, row["id"]),
            )
            changed.append(row["id"])
    return changed


def get_roster_gate_watermark(source_id: str) -> int:
    """Return the last message rowid processed by the roster whitelist gate."""
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT source_watermark FROM roster_gate_watermarks WHERE source_id=?",
            (source_id,),
        ).fetchone()
    return int(row["source_watermark"]) if row else 0


def save_roster_gate_watermark(source_id: str, source_watermark: int) -> int:
    initialize_gui_database()
    bounded = max(0, int(source_watermark))
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO roster_gate_watermarks
               (source_id, source_watermark, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(source_id) DO UPDATE SET
                 source_watermark=MAX(source_watermark, excluded.source_watermark),
                 updated_at=excluded.updated_at""",
            (source_id, bounded, utc_now()),
        )
        row = connection.execute(
            "SELECT source_watermark FROM roster_gate_watermarks WHERE source_id=?",
            (source_id,),
        ).fetchone()
    return int(row["source_watermark"])


def save_conversation_summary(payload: dict) -> dict:
    initialize_gui_database()
    summary_id = payload.get("id") or f"summary-{uuid.uuid4()}"
    now = utc_now()
    values = (
        summary_id,
        payload["conversationId"],
        payload["conversationTitle"],
        payload["summary"].strip(),
        payload["deltaSummary"].strip(),
        json.dumps(payload["sourceMessageIds"], ensure_ascii=False),
        json.dumps(payload["evidence"], ensure_ascii=False),
        int(payload["firstSequence"]),
        int(payload["lastSequence"]),
        payload.get("firstMessageAt"),
        payload.get("lastMessageAt"),
        payload["chunkFingerprint"],
        payload["cumulativeFingerprint"],
        payload.get("previousSummaryId"),
        payload.get("modelProvider") or "deterministic",
        payload.get("modelName") or "manual",
        payload.get("modelVersion") or "local",
        payload.get("summaryVersion") or "1",
        now,
        payload.get("scope") or "legacy_all",
        payload.get("focus"),
        json.dumps(payload.get("valuableFragments") or [], ensure_ascii=False),
        json.dumps(payload.get("candidateActions") or [], ensure_ascii=False),
        json.dumps(payload.get("directionCounts") or {}, ensure_ascii=False),
        payload.get("poolFingerprint") or "",
        payload.get("buildId"),
        1 if payload.get("isCommitted", True) else 0,
    )
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO conversation_summary_versions
               (id, conversation_id, conversation_title, summary, delta_summary,
                source_message_ids_json, evidence_json, first_sequence, last_sequence,
                first_message_at, last_message_at, chunk_fingerprint,
                cumulative_fingerprint, previous_summary_id, model_provider, model_name,
                model_version, summary_version, created_at, scope, focus,
                valuable_fragments_json, candidate_actions_json, direction_counts_json,
                pool_fingerprint, build_id, is_committed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            values,
        )
    return get_conversation_summary(summary_id)


def _summary_from_row(row) -> dict:
    item = dict(row)
    return {
        "id": item["id"],
        "conversationId": item["conversation_id"],
        "conversationTitle": item["conversation_title"],
        "summary": item["summary"],
        "deltaSummary": item["delta_summary"],
        "sourceMessageIds": json.loads(item["source_message_ids_json"]),
        "evidence": json.loads(item["evidence_json"]),
        "firstSequence": item["first_sequence"],
        "lastSequence": item["last_sequence"],
        "firstMessageAt": item["first_message_at"],
        "lastMessageAt": item["last_message_at"],
        "chunkFingerprint": item["chunk_fingerprint"],
        "cumulativeFingerprint": item["cumulative_fingerprint"],
        "previousSummaryId": item["previous_summary_id"],
        "modelProvider": item["model_provider"],
        "modelName": item["model_name"],
        "modelVersion": item["model_version"],
        "summaryVersion": item["summary_version"],
        "createdAt": item["created_at"],
        "scope": item.get("scope") or "legacy_all",
        "focus": item.get("focus"),
        "valuableFragments": json.loads(item.get("valuable_fragments_json") or "[]"),
        "candidateActions": json.loads(item.get("candidate_actions_json") or "[]"),
        "directionCounts": json.loads(item.get("direction_counts_json") or "{}"),
        "poolFingerprint": item.get("pool_fingerprint") or "",
        "buildId": item.get("build_id"),
        "isCommitted": bool(item.get("is_committed", 1)),
    }


def get_conversation_summary(summary_id: str) -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT * FROM conversation_summary_versions WHERE id=?", (summary_id,)
        ).fetchone()
    if row is None:
        raise ValueError("conversation summary not found")
    return _summary_from_row(row)


def latest_conversation_summary(
    conversation_id: str, scope: str = "", build_id: str = ""
) -> Optional[dict]:
    initialize_gui_database()
    with connect_gui() as connection:
        row = None
        if build_id:
            row = connection.execute(
                """SELECT * FROM conversation_summary_versions
                   WHERE conversation_id=? AND (?='' OR scope=?) AND build_id=?
                   ORDER BY created_at DESC LIMIT 1""",
                (conversation_id, scope, scope, build_id),
            ).fetchone()
        if row is None:
            row = connection.execute(
                """SELECT * FROM conversation_summary_versions
                   WHERE conversation_id=? AND (?='' OR scope=?) AND is_committed=1
                   ORDER BY created_at DESC LIMIT 1""",
                (conversation_id, scope, scope),
            ).fetchone()
    return _summary_from_row(row) if row is not None else None


def commit_summary_build(build_id: str) -> int:
    initialize_gui_database()
    with connect_gui() as connection:
        cursor = connection.execute(
            "UPDATE conversation_summary_versions SET is_committed=1 WHERE build_id=?",
            (build_id,),
        )
    return cursor.rowcount


def discard_summary_build(build_id: str) -> int:
    initialize_gui_database()
    with connect_gui() as connection:
        cursor = connection.execute(
            "DELETE FROM conversation_summary_versions WHERE build_id=? AND is_committed=0",
            (build_id,),
        )
    return cursor.rowcount


def list_conversation_summaries(
    conversation_id: str = "", latest_only: bool = True, scope: str = ""
) -> list:
    initialize_gui_database()
    with connect_gui() as connection:
        if latest_only:
            rows = connection.execute(
                """SELECT summaries.* FROM conversation_summary_versions summaries
                   JOIN (
                     SELECT conversation_id, scope, MAX(created_at) AS created_at
                     FROM conversation_summary_versions
                     WHERE is_committed=1 AND (?='' OR scope=?)
                     GROUP BY conversation_id, scope
                   ) heads ON heads.conversation_id=summaries.conversation_id
                          AND heads.scope=summaries.scope
                          AND heads.created_at=summaries.created_at
                   WHERE (?='' OR summaries.conversation_id=?)
                     AND (?='' OR summaries.scope=?)
                   ORDER BY summaries.created_at DESC""",
                (scope, scope, conversation_id, conversation_id, scope, scope),
            ).fetchall()
        else:
            rows = connection.execute(
                """SELECT * FROM conversation_summary_versions
                   WHERE is_committed=1 AND (?='' OR conversation_id=?) AND (?='' OR scope=?)
                   ORDER BY created_at DESC""",
                (conversation_id, conversation_id, scope, scope),
            ).fetchall()
    return [_summary_from_row(row) for row in rows]


def save_summary_report(payload: dict) -> dict:
    initialize_gui_database()
    report_id = payload.get("id") or f"report-{uuid.uuid4()}"
    now = utc_now()
    with connect_gui() as connection:
        connection.execute(
            """INSERT OR IGNORE INTO summary_reports
               (id, period_type, period_start, period_end, timezone, title,
                content_markdown, summary_ids_json, source_fingerprint,
                created_at, scope)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                report_id,
                payload["periodType"],
                payload["periodStart"],
                payload["periodEnd"],
                payload["timezone"],
                payload["title"],
                payload["contentMarkdown"],
                json.dumps(payload["summaryIds"], ensure_ascii=False),
                payload["sourceFingerprint"],
                now,
                payload.get("scope") or "feedback_only",
            ),
        )
        row = connection.execute(
            """SELECT * FROM summary_reports WHERE period_type=? AND period_start=?
               AND period_end=? AND source_fingerprint=? AND scope=?""",
            (
                payload["periodType"],
                payload["periodStart"],
                payload["periodEnd"],
                payload["sourceFingerprint"],
                payload.get("scope") or "feedback_only",
            ),
        ).fetchone()
    return _report_from_row(row)


def _report_from_row(row) -> dict:
    item = dict(row)
    return {
        "id": item["id"],
        "periodType": item["period_type"],
        "periodStart": item["period_start"],
        "periodEnd": item["period_end"],
        "timezone": item["timezone"],
        "title": item["title"],
        "contentMarkdown": item["content_markdown"],
        "summaryIds": json.loads(item["summary_ids_json"]),
        "sourceFingerprint": item["source_fingerprint"],
        "createdAt": item["created_at"],
        "scope": item.get("scope") or "feedback_only",
    }


def list_summary_reports(limit: int = 50) -> list:
    initialize_gui_database()
    with connect_gui() as connection:
        rows = connection.execute(
            "SELECT * FROM summary_reports ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit), 10000)),),
        ).fetchall()
    return [_report_from_row(row) for row in rows]


def get_summary_report(report_id: str) -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT * FROM summary_reports WHERE id=?", (report_id,)
        ).fetchone()
    if row is None:
        raise ValueError("summary report not found")
    return _report_from_row(row)


def purge_terminal_candidates(retention_days: int) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=retention_days)).isoformat()
    initialize_gui_database()
    with connect_gui() as connection:
        candidate_cursor = connection.execute(
            """DELETE FROM extraction_candidates
               WHERE status IN ('exported', 'ignored') AND updated_at < ?""",
            (cutoff,),
        )
        summary_cursor = connection.execute(
            """DELETE FROM conversation_summary_versions
               WHERE created_at < ? AND id NOT IN (
                 SELECT latest.id FROM conversation_summary_versions latest
                 WHERE latest.is_committed=1 AND latest.created_at=(
                   SELECT MAX(candidate.created_at)
                   FROM conversation_summary_versions candidate
                   WHERE candidate.conversation_id=latest.conversation_id
                     AND candidate.scope=latest.scope
                     AND candidate.is_committed=1
                 )
               )""",
            (cutoff,),
        )
        report_cursor = connection.execute(
            "DELETE FROM summary_reports WHERE created_at < ?", (cutoff,)
        )
        deleted = candidate_cursor.rowcount + summary_cursor.rowcount + report_cursor.rowcount
    return deleted


def delete_review_data() -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        counts = {
            "candidates": connection.execute(
                "SELECT COUNT(*) FROM extraction_candidates"
            ).fetchone()[0],
            "mappings": connection.execute("SELECT COUNT(*) FROM contact_mappings").fetchone()[0],
            "snapshots": connection.execute("SELECT COUNT(*) FROM directory_snapshots").fetchone()[
                0
            ],
            "summaries": connection.execute(
                "SELECT COUNT(*) FROM conversation_summary_versions"
            ).fetchone()[0],
            "reports": connection.execute("SELECT COUNT(*) FROM summary_reports").fetchone()[0],
            "triageSegments": connection.execute("SELECT COUNT(*) FROM triage_segments").fetchone()[
                0
            ],
            "pipelineRuns": connection.execute("SELECT COUNT(*) FROM pipeline_runs").fetchone()[0],
            "pipelineEvents": connection.execute("SELECT COUNT(*) FROM pipeline_events").fetchone()[
                0
            ],
            "handoffLineage": connection.execute(
                "SELECT COUNT(*) FROM handoff_package_lineage"
            ).fetchone()[0],
        }
        saved_search_count = connection.execute(
            "SELECT COUNT(*) FROM saved_search_answers"
        ).fetchone()[0]
        if saved_search_count:
            counts["savedSearchAnswers"] = saved_search_count
        connection.execute("DELETE FROM pipeline_events")
        connection.execute("DELETE FROM pipeline_runs")
        connection.execute("DELETE FROM summary_reports")
        connection.execute("DELETE FROM conversation_summary_versions")
        connection.execute("DELETE FROM extraction_candidates")
        connection.execute("DELETE FROM contact_mappings")
        connection.execute("DELETE FROM handoff_package_lineage")
        connection.execute("DELETE FROM delivery_ledger")
        connection.execute("DELETE FROM triage_student_links")
        connection.execute("DELETE FROM triage_unmatched_names")
        connection.execute("DELETE FROM retired_student_identities")
        connection.execute("DELETE FROM triage_segments")
        connection.execute("DELETE FROM triage_source_watermarks")
        connection.execute("DELETE FROM roster_gate_watermarks")
        connection.execute("DELETE FROM source_identity_mappings")
        connection.execute("DELETE FROM directory_snapshots")
        connection.execute("DELETE FROM saved_search_answers")
        connection.execute("DELETE FROM settings WHERE key='reviewWorkflowApprovals'")
    return counts


def save_search_answer(payload: dict) -> dict:
    initialize_gui_database()
    answer_id = payload.get("id") or f"search-{uuid.uuid4()}"
    created_at = payload.get("createdAt") or utc_now()
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO saved_search_answers
               (id, question, retrieval_query, answer, status, filters_json,
                citations_json, evidence_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                answer_id,
                str(payload.get("question") or ""),
                str(payload.get("retrievalQuery") or ""),
                str(payload.get("answer") or ""),
                str(payload.get("status") or "retrieval_only"),
                json.dumps(payload.get("filters") or {}, ensure_ascii=False),
                json.dumps(payload.get("citations") or [], ensure_ascii=False),
                json.dumps(payload.get("evidence") or [], ensure_ascii=False),
                created_at,
            ),
        )
    return get_saved_search_answer(answer_id)


def _saved_search_from_row(row) -> dict:
    item = dict(row)
    return {
        "id": item["id"],
        "question": item["question"],
        "retrievalQuery": item["retrieval_query"],
        "answer": item["answer"],
        "status": item["status"],
        "filters": json.loads(item["filters_json"] or "{}"),
        "citations": json.loads(item["citations_json"] or "[]"),
        "evidence": json.loads(item.get("evidence_json") or "[]"),
        "createdAt": item["created_at"],
    }


def list_saved_search_answers(limit: int = 50) -> list:
    initialize_gui_database()
    with connect_gui() as connection:
        rows = connection.execute(
            "SELECT * FROM saved_search_answers ORDER BY created_at DESC LIMIT ?",
            (max(1, min(int(limit), 10000)),),
        ).fetchall()
    return [_saved_search_from_row(row) for row in rows]


def get_saved_search_answer(answer_id: str) -> dict:
    initialize_gui_database()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT * FROM saved_search_answers WHERE id=?", (answer_id,)
        ).fetchone()
    if row is None:
        raise ValueError("saved search answer not found")
    return _saved_search_from_row(row)


def delete_saved_search_answer(answer_id: str) -> bool:
    initialize_gui_database()
    with connect_gui() as connection:
        cursor = connection.execute("DELETE FROM saved_search_answers WHERE id=?", (answer_id,))
    return cursor.rowcount > 0


def save_triage_segment(
    package: dict, result: dict, directory: dict, override_status: str = ""
) -> dict:
    """Persist routing metadata while source message bodies remain in the archive DB."""
    initialize_gui_database()
    now = utc_now()
    decision = result.get("decision") or "pending_triage" if override_status else result["decision"]
    exact_students = {str(item.get("name") or ""): item for item in directory.get("students") or []}
    linked = [
        exact_students[name] for name in result.get("studentNames") or [] if name in exact_students
    ]
    unmatched_names = list(
        dict.fromkeys(
            str(name).strip()
            for name in result.get("unmatchedStudentNames") or []
            if str(name).strip()
        )
    )
    with connect_gui() as connection:
        retired_names = {
            row[0]
            for row in connection.execute(
                "SELECT student_name FROM retired_student_identities"
            ).fetchall()
        }
    if override_status:
        status = override_status
    elif result.get("archiveAsPastStudent"):
        status = "retired_archived"
    elif decision == "student_related":
        if linked:
            status = "ready_delivery"
        elif unmatched_names and all(name in retired_names for name in unmatched_names):
            status = "retired_archived"
        else:
            status = "pending_alignment"
    elif decision == "other_important":
        status = "other_review"
    elif decision == "low_value":
        status = "archived_only"
    else:
        status = "needs_triage"
    message_ids = result.get("relevantMessageIds") or [
        item["id"] for item in package.get("messages") or []
    ]
    input_message_ids = [item["id"] for item in package.get("messages") or []]
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO triage_segments
               (id, source_id, source_watermark, conversation_id, conversation_title,
                time_start, time_end, message_ids_json, input_message_ids_json,
                fingerprint, decision, status,
                reason_codes_json, classifier, model_profile_id, model_name,
                directory_version, semester_id, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(fingerprint) DO UPDATE SET
                 decision=excluded.decision, status=excluded.status,
                 message_ids_json=excluded.message_ids_json,
                 input_message_ids_json=excluded.input_message_ids_json,
                 reason_codes_json=excluded.reason_codes_json,
                 classifier=excluded.classifier,
                 model_profile_id=excluded.model_profile_id, model_name=excluded.model_name,
                 directory_version=excluded.directory_version, updated_at=excluded.updated_at""",
            (
                package["id"],
                package.get("sourceId") or "wecom-local",
                int(package.get("sourceWatermark") or 0),
                package["conversation"]["id"],
                package["conversation"].get("title") or "",
                package.get("timeRange", {}).get("start"),
                package.get("timeRange", {}).get("end"),
                json.dumps(message_ids, ensure_ascii=False),
                json.dumps(input_message_ids, ensure_ascii=False),
                package["fingerprint"],
                decision,
                status,
                json.dumps(result.get("reasonCodes") or [], ensure_ascii=False),
                result.get("classifier") or "semantic-triage-v1",
                result.get("modelProfileId"),
                result.get("modelName"),
                directory.get("version"),
                _suggest_semester(package, directory),
                now,
                now,
            ),
        )
        connection.execute("DELETE FROM triage_student_links WHERE segment_id=?", (package["id"],))
        connection.execute(
            "DELETE FROM triage_unmatched_names WHERE segment_id=?", (package["id"],)
        )
        for student in linked:
            connection.execute(
                """INSERT INTO triage_student_links
                   (segment_id, student_id, student_business_id, student_name, class_id,
                    match_method, match_status) VALUES (?, ?, ?, ?, ?, 'exact_name', 'automatic')""",
                (
                    package["id"],
                    student["id"],
                    student.get("studentId") or "",
                    student["name"],
                    student.get("classId"),
                ),
            )
        for name in unmatched_names:
            connection.execute(
                """INSERT INTO triage_unmatched_names (segment_id, student_name)
                   VALUES (?, ?)""",
                (package["id"], name),
            )
    return get_triage_segment(package["id"])


def _suggest_semester(package: dict, directory: dict) -> Optional[str]:
    occurred = package.get("timeRange", {}).get("end") or ""
    date = occurred[:10]
    matches = [
        item
        for item in directory.get("semesters") or []
        if item.get("startDate", "") <= date <= item.get("endDate", "")
    ]
    return matches[0]["id"] if len(matches) == 1 else None


def get_triage_segment(segment_id: str, *, source_id: str = "", read_only: bool = False) -> dict:
    items = list_triage_segments(segment_id=segment_id, source_id=source_id, read_only=read_only)
    if not items:
        raise ValueError("triage segment not found")
    return items[0]


def list_triage_segments(
    status: str = "",
    segment_id: str = "",
    limit: int = 0,
    offset: int = 0,
    source_id: str = "",
    *,
    read_only: bool = False,
) -> list:
    if not read_only:
        initialize_gui_database()
    conditions, parameters = [], []
    if status:
        conditions.append("s.status=?")
        parameters.append(status)
    if segment_id:
        conditions.append("s.id=?")
        parameters.append(segment_id)
    if source_id:
        conditions.append("s.source_id=?")
        parameters.append(source_id)
    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    pagination = ""
    if limit > 0:
        pagination = " LIMIT ? OFFSET ?"
        parameters.extend((limit, max(0, offset)))
    with connect_gui(read_only=read_only) as connection:
        rows = connection.execute(
            f"SELECT s.* FROM triage_segments s {where} ORDER BY s.updated_at DESC{pagination}",
            parameters,
        ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            delivery = connection.execute(
                """SELECT status, attempt_count, remote_status, last_error, updated_at
                   FROM delivery_ledger WHERE segment_id=?""",
                (item["id"],),
            ).fetchone()
            links = connection.execute(
                "SELECT * FROM triage_student_links WHERE segment_id=? ORDER BY student_name",
                (item["id"],),
            ).fetchall()
            unmatched_names = [
                name_row["student_name"]
                for name_row in connection.execute(
                    """SELECT student_name FROM triage_unmatched_names
                       WHERE segment_id=? ORDER BY student_name""",
                    (item["id"],),
                ).fetchall()
            ]
            output.append(
                {
                    "id": item["id"],
                    "sourceId": item["source_id"],
                    "sourceWatermark": item["source_watermark"],
                    "conversationId": item["conversation_id"],
                    "conversationTitle": item["conversation_title"],
                    "timeStart": item["time_start"],
                    "timeEnd": item["time_end"],
                    "messageIds": json.loads(item["message_ids_json"]),
                    "inputMessageIds": json.loads(
                        item.get("input_message_ids_json") or item["message_ids_json"]
                    ),
                    "fingerprint": item["fingerprint"],
                    "decision": item["decision"],
                    "status": item["status"],
                    "reasonCodes": json.loads(item["reason_codes_json"]),
                    "classifier": item["classifier"],
                    "modelProfileId": item["model_profile_id"],
                    "modelName": item["model_name"],
                    "directoryVersion": item["directory_version"],
                    "semesterId": item["semester_id"],
                    "students": [
                        {
                            "id": link["student_id"],
                            "studentId": link["student_business_id"],
                            "name": link["student_name"],
                            "classId": link["class_id"],
                            "matchMethod": link["match_method"],
                            "matchStatus": link["match_status"],
                        }
                        for link in links
                    ],
                    "unmatchedStudentNames": unmatched_names,
                    "deferredAt": item["deferred_at"],
                    "trashedAt": item["trashed_at"],
                    "delivery": {
                        "status": delivery["status"],
                        "attemptCount": delivery["attempt_count"],
                        "remoteStatus": delivery["remote_status"],
                        "errorCode": delivery["last_error"],
                        "updatedAt": delivery["updated_at"],
                    }
                    if delivery
                    else None,
                    "createdAt": item["created_at"],
                    "updatedAt": item["updated_at"],
                }
            )
    return output


def triage_totals(source_id: str = "") -> dict:
    """Return aggregate counts without hydrating every triage relationship."""
    initialize_gui_database()
    source_clause = "WHERE source_id=?" if source_id else ""
    params = (source_id,) if source_id else ()
    with connect_gui() as connection:
        row = connection.execute(
            f"""SELECT COUNT(*) AS segment_count,
                       SUM(CASE WHEN reason_codes_json LIKE '%\"model_failed%' THEN 1 ELSE 0 END)
                           AS failed_count
                FROM triage_segments {source_clause}""",
            params,
        ).fetchone()
    return {
        "segmentCount": int(row["segment_count"] or 0),
        "failed": int(row["failed_count"] or 0),
    }


def list_triage_segment_references(
    statuses: Optional[set[str]] = None,
    *,
    source_id: str = "",
) -> list[dict]:
    """Return the small triage index needed by handoff/revision scans.

    Handoff candidate detection must not hydrate every segment's delivery ledger,
    student links, and unmatched names once per published lineage item.  Keep
    this query deliberately limited to the stable identity/state columns used to
    build the in-memory revision index.
    """
    initialize_gui_database()
    parameters: list = []
    conditions = []
    if statuses:
        ordered = sorted(statuses)
        placeholders = ",".join("?" for _ in ordered)
        conditions.append(f"status IN ({placeholders})")
        parameters.extend(ordered)
    if source_id:
        conditions.append("source_id=?")
        parameters.append(source_id)
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    with connect_gui() as connection:
        rows = connection.execute(
            "SELECT id, source_id, conversation_id, conversation_title, status, "
            "deferred_at, trashed_at, updated_at "
            f"FROM triage_segments{where} ORDER BY updated_at DESC",
            tuple(parameters),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "sourceId": row["source_id"],
            "conversationId": row["conversation_id"],
            "conversationTitle": row["conversation_title"],
            "status": row["status"],
            "deferredAt": row["deferred_at"],
            "trashedAt": row["trashed_at"],
            "updatedAt": row["updated_at"],
        }
        for row in rows
    ]


def set_segment_exception_state(
    segment_id: str,
    *,
    deferred: Optional[bool] = None,
    trashed: Optional[bool] = None,
    expected_source_id: str = "",
) -> dict:
    """Toggle the exception-center soft states (defer / trash) on a triage segment.

    Both flags are reversible and never delete the underlying message archive.
    `deferred` and `trashed` accept True/False/None (None = no change). The
    workflow status is deliberately preserved: active pipeline queries and
    handoff publication exclude rows while either soft-state flag is set, so
    clearing the flag returns the item to its exact previous workflow state.
    """
    initialize_gui_database()
    now = utc_now()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT id, source_id, status, deferred_at, trashed_at FROM triage_segments WHERE id=?",
            (segment_id,),
        ).fetchone()
        if row is None or (expected_source_id and row["source_id"] != expected_source_id):
            raise ValueError("triage segment not found")
        assignments = ["updated_at=?"]
        parameters: list = [now]
        deferred_at = row["deferred_at"]
        trashed_at = row["trashed_at"]
        if deferred is True:
            deferred_at = now
        elif deferred is False:
            deferred_at = None
        if trashed is True:
            trashed_at = now
        elif trashed is False:
            trashed_at = None
        assignments.extend(["deferred_at=?", "trashed_at=?"])
        parameters.extend([deferred_at, trashed_at, segment_id])
        connection.execute(
            f"UPDATE triage_segments SET {', '.join(assignments)} WHERE id=?",
            parameters,
        )
        refreshed = connection.execute(
            "SELECT * FROM triage_segments WHERE id=?", (segment_id,)
        ).fetchone()
    return dict(refreshed)


def bulk_set_segment_exception_state(
    segment_ids: list,
    *,
    deferred: Optional[bool] = None,
    trashed: Optional[bool] = None,
    expected_source_id: str = "",
) -> dict:
    """Apply the same defer/trash toggle to a batch of segments.

    Mirrors ``set_segment_exception_state`` but caps input at 200 ids per call
    to keep transaction time bounded.
    """
    initialize_gui_database()
    seen: list[str] = []
    for item in segment_ids:
        if not item or item in seen:
            continue
        seen.append(str(item).strip())
        if len(seen) >= 200:
            break
    if not seen:
        raise ValueError("at least one segment id is required")
    now = utc_now()
    updated_ids: list[str] = []
    with connect_gui() as connection:
        for segment_id in seen:
            row = connection.execute(
                "SELECT source_id, status, deferred_at, trashed_at FROM triage_segments WHERE id=?",
                (segment_id,),
            ).fetchone()
            if row is None:
                continue
            if expected_source_id and row["source_id"] != expected_source_id:
                raise ValueError("triage segment not found")
            assignments = ["updated_at=?"]
            parameters: list = [now]
            deferred_at = row["deferred_at"]
            trashed_at = row["trashed_at"]
            if deferred is True:
                deferred_at = now
            elif deferred is False:
                deferred_at = None
            if trashed is True:
                trashed_at = now
            elif trashed is False:
                trashed_at = None
            assignments.extend(["deferred_at=?", "trashed_at=?"])
            parameters.extend([deferred_at, trashed_at, segment_id])
            connection.execute(
                f"UPDATE triage_segments SET {', '.join(assignments)} WHERE id=?",
                parameters,
            )
            updated_ids.append(segment_id)
    return {"updated": len(updated_ids), "ids": updated_ids}


def list_retired_student_identities() -> list:
    initialize_gui_database()
    with connect_gui() as connection:
        rows = connection.execute(
            """SELECT student_name, last_message_at, threshold_months, archived_at
               FROM retired_student_identities ORDER BY archived_at DESC"""
        ).fetchall()
    return [
        {
            "studentName": row["student_name"],
            "lastMessageAt": row["last_message_at"],
            "thresholdMonths": row["threshold_months"],
            "archivedAt": row["archived_at"],
        }
        for row in rows
    ]


def archive_retired_student_identities(items: list, threshold_months: int) -> dict:
    initialize_gui_database()
    now = utc_now()
    names = list(dict.fromkeys(str(item["studentName"]).strip() for item in items))
    last_by_name = {str(item["studentName"]).strip(): str(item["lastMessageAt"]) for item in items}
    with connect_gui() as connection:
        for name in names:
            connection.execute(
                """INSERT INTO retired_student_identities
                   (student_name, last_message_at, threshold_months, archived_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(student_name) DO UPDATE SET
                     last_message_at=excluded.last_message_at,
                     threshold_months=excluded.threshold_months,
                     archived_at=excluded.archived_at""",
                (name, last_by_name[name], threshold_months, now),
            )
        if names:
            placeholders = ",".join("?" for _item in names)
            segment_rows = connection.execute(
                f"""SELECT DISTINCT segment_id FROM triage_unmatched_names
                    WHERE student_name IN ({placeholders})""",
                names,
            ).fetchall()
            segment_ids = [row["segment_id"] for row in segment_rows]
            if segment_ids:
                segment_placeholders = ",".join("?" for _item in segment_ids)
                rows = connection.execute(
                    f"""SELECT id, reason_codes_json FROM triage_segments
                        WHERE id IN ({segment_placeholders})""",
                    segment_ids,
                ).fetchall()
                for row in rows:
                    reasons = json.loads(row["reason_codes_json"])
                    if "past_student_archived" not in reasons:
                        reasons.append("past_student_archived")
                    connection.execute(
                        """UPDATE triage_segments
                           SET status='retired_archived', reason_codes_json=?, updated_at=?
                           WHERE id=?""",
                        (json.dumps(reasons, ensure_ascii=False), now, row["id"]),
                    )
    return {"archivedNames": len(names), "studentNames": names}


def retired_names_in_package(package: dict) -> list:
    initialize_gui_database()
    text = "\n".join(
        [
            package.get("conversation", {}).get("title") or "",
            *[item.get("content") or "" for item in package.get("messages") or []],
        ]
    )
    with connect_gui() as connection:
        names = [
            row["student_name"]
            for row in connection.execute(
                "SELECT student_name FROM retired_student_identities"
            ).fetchall()
        ]
    return [name for name in names if name and name in text]


def align_triage_segment(
    segment_id: str,
    student_ids: list,
    snapshot_version: str,
    remember_source: bool = False,
    identity_kind: str = "conversation",
    identity_key: str = "",
    expected_source_id: str = "",
) -> dict:
    snapshot = get_directory_snapshot(snapshot_version)
    indexed = {item["id"]: item for item in snapshot.get("students") or []}
    unique_ids = list(dict.fromkeys(student_ids))
    if not unique_ids or any(student_id not in indexed for student_id in unique_ids):
        raise ValueError("every aligned student must exist in the selected directory snapshot")
    now = utc_now()
    with connect_gui() as connection:
        row = connection.execute(
            "SELECT conversation_id, conversation_title, source_id FROM triage_segments WHERE id=?",
            (segment_id,),
        ).fetchone()
        if row is None or (expected_source_id and row["source_id"] != expected_source_id):
            raise ValueError("triage segment not found")
        connection.execute("DELETE FROM triage_student_links WHERE segment_id=?", (segment_id,))
        for student_id in unique_ids:
            student = indexed[student_id]
            connection.execute(
                """INSERT INTO triage_student_links
                   (segment_id, student_id, student_business_id, student_name, class_id,
                    match_method, match_status) VALUES (?, ?, ?, ?, ?, 'manual', 'confirmed')""",
                (
                    segment_id,
                    student["id"],
                    student.get("studentId") or "",
                    student["name"],
                    student.get("classId"),
                ),
            )
        connection.execute(
            "UPDATE triage_segments SET status='ready_delivery', directory_version=?, updated_at=? WHERE id=?",
            (snapshot_version, now, segment_id),
        )
        if remember_source and len(unique_ids) == 1:
            if identity_kind not in {"conversation", "sender"}:
                raise ValueError("identity kind must be conversation or sender")
            student = indexed[unique_ids[0]]
            stable_key = (
                identity_key.strip() if identity_kind == "sender" else row["conversation_id"]
            )
            if not stable_key:
                raise ValueError("sender identity requires a non-empty key")
            connection.execute(
                """INSERT INTO source_identity_mappings
                   (source_id, conversation_id, identity_kind, identity_key,
                    conversation_title, student_id, student_business_id, student_name,
                    snapshot_version, confirmed_at, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'valid')
                   ON CONFLICT(source_id, conversation_id, identity_kind, identity_key) DO UPDATE SET
                     conversation_title=excluded.conversation_title, student_id=excluded.student_id,
                     student_business_id=excluded.student_business_id, student_name=excluded.student_name,
                     snapshot_version=excluded.snapshot_version, confirmed_at=excluded.confirmed_at,
                     status='valid'""",
                (
                    row["source_id"],
                    row["conversation_id"],
                    identity_kind,
                    stable_key,
                    row["conversation_title"],
                    student["id"],
                    student.get("studentId") or "",
                    student["name"],
                    snapshot_version,
                    now,
                ),
            )
    return get_triage_segment(segment_id)


def remembered_student_ids(
    source_id: str, conversation_id: str, conversation_title: str, sender_keys: list = None
) -> list:
    initialize_gui_database()
    with connect_gui() as connection:
        rows = connection.execute(
            """SELECT student_id, conversation_title, identity_kind, identity_key
               FROM source_identity_mappings
               WHERE source_id=? AND conversation_id=? AND status='valid'""",
            (source_id, conversation_id),
        ).fetchall()
    senders = set(sender_keys or [])
    return [
        row["student_id"]
        for row in rows
        if row["conversation_title"] == conversation_title
        and (
            row["identity_kind"] == "conversation"
            or (row["identity_kind"] == "sender" and row["identity_key"] in senders)
        )
    ]


def valid_source_identity_mapping_count(student_id: str, *, source_id: str = "") -> int:
    """Count distinct confirmed conversations for one Student Track identity."""
    initialize_gui_database()
    source_clause = " AND source_id=?" if source_id else ""
    parameters = (student_id, source_id) if source_id else (student_id,)
    with connect_gui() as connection:
        row = connection.execute(
            f"""SELECT COUNT(DISTINCT conversation_id) AS count
               FROM source_identity_mappings
               WHERE student_id=? AND status='valid'{source_clause}""",
            parameters,
        ).fetchone()
    return int(row["count"] if row is not None else 0)


def valid_source_identity_student_ids(conversation_id: str, *, source_id: str = "") -> list[str]:
    """Return confirmed Student Track identities already bound to a conversation."""
    initialize_gui_database()
    source_clause = " AND source_id=?" if source_id else ""
    parameters = (conversation_id, source_id) if source_id else (conversation_id,)
    with connect_gui() as connection:
        rows = connection.execute(
            f"""SELECT DISTINCT student_id
               FROM source_identity_mappings
               WHERE conversation_id=? AND status='valid'
               {source_clause}
               ORDER BY student_id""",
            parameters,
        ).fetchall()
    return [str(row["student_id"]) for row in rows]


def save_source_identity_mapping(
    source_id: str,
    conversation_id: str,
    conversation_title: str,
    student: dict,
    snapshot_version: str,
    replace_student_conversations: bool = False,
) -> dict:
    """Remember one exact roster identity without changing archived segment state."""
    get_directory_snapshot(snapshot_version)
    now = utc_now()
    with connect_gui() as connection:
        if replace_student_conversations:
            connection.execute(
                """UPDATE source_identity_mappings SET status='superseded'
                   WHERE source_id=? AND student_id=? AND identity_kind='conversation'
                     AND conversation_id<>? AND status='valid'""",
                (source_id, student["id"], conversation_id),
            )
        connection.execute(
            """INSERT INTO source_identity_mappings
               (source_id, conversation_id, identity_kind, identity_key,
                conversation_title, student_id, student_business_id, student_name,
                snapshot_version, confirmed_at, status)
               VALUES (?, ?, 'conversation', ?, ?, ?, ?, ?, ?, ?, 'valid')
               ON CONFLICT(source_id, conversation_id, identity_kind, identity_key) DO UPDATE SET
                 conversation_title=excluded.conversation_title,
                 student_id=excluded.student_id,
                 student_business_id=excluded.student_business_id,
                 student_name=excluded.student_name,
                 snapshot_version=excluded.snapshot_version,
                 confirmed_at=excluded.confirmed_at,
                 status='valid'""",
            (
                source_id,
                conversation_id,
                conversation_id,
                conversation_title,
                student["id"],
                student.get("studentId") or "",
                student["name"],
                snapshot_version,
                now,
            ),
        )
    return {
        "sourceId": source_id,
        "conversationId": conversation_id,
        "conversationTitle": conversation_title,
        "studentId": student["id"],
        "studentBusinessId": student.get("studentId") or "",
        "studentName": student["name"],
        "snapshotVersion": snapshot_version,
        "confirmedAt": now,
        "status": "valid",
    }


def record_delivery(
    segment_id: str, batch_id: str, status: str, remote_status: str = "", error: str = ""
) -> dict:
    initialize_gui_database()
    now = utc_now()
    delivered_at = now if status == "delivered" else None
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO delivery_ledger
               (segment_id, batch_id, status, attempt_count, remote_status, last_error,
                delivered_at, updated_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)
               ON CONFLICT(segment_id) DO UPDATE SET
                 status=excluded.status, attempt_count=delivery_ledger.attempt_count+1,
                 remote_status=excluded.remote_status, last_error=excluded.last_error,
                 delivered_at=COALESCE(excluded.delivered_at, delivery_ledger.delivered_at),
                 updated_at=excluded.updated_at""",
            (segment_id, batch_id, status, remote_status, error[:500], delivered_at, now),
        )
        next_segment_status = {
            "delivered": "delivered",
            "delivery_failed": "delivery_failed",
            "pending_alignment": "pending_alignment",
            "handoff_published": "handoff_published",
        }.get(status)
        if next_segment_status:
            connection.execute(
                "UPDATE triage_segments SET status=?, updated_at=? WHERE id=?",
                (next_segment_status, now, segment_id),
            )
        row = connection.execute(
            "SELECT * FROM delivery_ledger WHERE segment_id=?", (segment_id,)
        ).fetchone()
    return dict(row)


def batch_update_triage_status(
    segment_ids: list[str],
    status: str,
    reason_code: str = "",
    *,
    expected_source_id: str = "",
) -> dict:
    """Apply a status and optional reason code to a batch of triage segments."""
    allowed = {"archived_only", "needs_triage"}
    if status not in allowed:
        raise ValueError(f"batch status must be one of {allowed}")
    initialize_gui_database()
    ids = list(dict.fromkeys(str(item).strip() for item in segment_ids if item))[:200]
    if not ids:
        raise ValueError("at least one segment ID is required")
    now = utc_now()
    with connect_gui() as connection:
        placeholders = ",".join("?" for _item in ids)
        if expected_source_id:
            source_rows = connection.execute(
                f"SELECT id, source_id FROM triage_segments WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
            if any(row["source_id"] != expected_source_id for row in source_rows):
                raise ValueError("triage segment not found")
        source_clause = " AND source_id=?" if expected_source_id else ""
        source_parameters = (expected_source_id,) if expected_source_id else ()
        connection.execute(
            f"UPDATE triage_segments SET status=?, updated_at=? "
            f"WHERE id IN ({placeholders}){source_clause}",
            (status, now, *ids, *source_parameters),
        )
        if reason_code:
            rows = connection.execute(
                f"SELECT id, reason_codes_json FROM triage_segments "
                f"WHERE id IN ({placeholders}){source_clause}",
                (*ids, *source_parameters),
            ).fetchall()
            for row in rows:
                codes = json.loads(row["reason_codes_json"])
                if reason_code not in codes:
                    codes.append(reason_code)
                connection.execute(
                    "UPDATE triage_segments SET reason_codes_json=?, updated_at=? WHERE id=?",
                    (json.dumps(codes, ensure_ascii=False), now, row["id"]),
                )
        count_row = connection.execute(
            f"SELECT COUNT(*) AS cnt FROM triage_segments "
            f"WHERE id IN ({placeholders}){source_clause}",
            (*ids, *source_parameters),
        ).fetchone()
    return {"updated": int(count_row["cnt"]), "status": status, "reasonCode": reason_code}


def triage_incomplete_summary(
    source_id: str = "",
    *,
    active_only: bool = False,
    excluded_conversation_ids: Optional[set[str]] = None,
) -> dict:
    """Return per-status counts for the triage pipeline overview.

    Deferred and trashed rows remain queryable history, but they are not active
    pipeline work. Progress and completion callers use ``active_only=True`` so
    a teacher pause cannot leave the pipeline looking permanently busy.
    """
    initialize_gui_database()
    conditions = []
    params: list = []
    if source_id:
        conditions.append("source_id=?")
        params.append(source_id)
    if active_only:
        conditions.extend(("deferred_at IS NULL", "trashed_at IS NULL"))
    excluded = sorted(str(item) for item in (excluded_conversation_ids or set()) if item)
    if excluded:
        placeholders = ",".join("?" for _ in excluded)
        conditions.append(f"conversation_id NOT IN ({placeholders})")
        params.extend(excluded)
    where = "WHERE " + " AND ".join(conditions) if conditions else ""
    with connect_gui() as connection:
        rows = connection.execute(
            f"SELECT status, COUNT(*) AS cnt FROM triage_segments {where} GROUP BY status",
            params,
        ).fetchall()
    counts = {row["status"]: row["cnt"] for row in rows}
    return {
        "pendingTriage": counts.get("pending_triage", 0),
        "pendingAlignment": counts.get("pending_alignment", 0),
        "readyDelivery": counts.get("ready_delivery", 0),
        "otherReview": counts.get("other_review", 0),
        "needsTriage": counts.get("needs_triage", 0),
        "deliveryFailed": counts.get("delivery_failed", 0),
        "archivedOnly": counts.get("archived_only", 0),
        "retiredArchived": counts.get("retired_archived", 0),
        "delivered": counts.get("delivered", 0),
    }


def _safe_pipeline_text(value: str, max_length: int = 120) -> str:
    text = str(value or "")[:max_length]
    if text and not all(
        character.isalnum() or character in {"_", "-", ".", ":", "/"} for character in text
    ):
        raise ValueError("pipeline log text contains unsupported characters")
    return text


def _sanitize_pipeline_metrics(metrics: dict) -> dict:
    sanitized = {}
    for key, value in (metrics or {}).items():
        if key not in PIPELINE_SAFE_METRIC_KEYS:
            raise ValueError(f"pipeline metric is not allowed: {key}")
        if isinstance(value, bool):
            sanitized[key] = value
        elif isinstance(value, int):
            sanitized[key] = max(0, value)
        elif isinstance(value, float):
            sanitized[key] = max(0.0, round(value, 3))
        elif key == "resultingStatus":
            sanitized[key] = _safe_pipeline_text(value, 80)
        else:
            raise ValueError(f"pipeline metric has an unsupported value: {key}")
    return sanitized


def start_pipeline_run(
    source_id: str,
    trigger: str = "gui",
    model_profile_id: str = "",
    model_name: str = "",
) -> dict:
    """Start a privacy-safe processing run without storing conversation identifiers."""
    initialize_gui_database()
    now = utc_now()
    run_id = "pipeline-" + uuid.uuid4().hex
    source = _safe_pipeline_text(source_id, 80)
    safe_trigger = _safe_pipeline_text(trigger, 40)
    profile = _safe_pipeline_text(model_profile_id, 80)
    model = _safe_pipeline_text(model_name, 120)
    cutoff = (datetime.now(timezone.utc) - timedelta(days=180)).isoformat()
    with connect_gui() as connection:
        connection.execute("DELETE FROM pipeline_events WHERE created_at < ?", (cutoff,))
        connection.execute(
            """DELETE FROM pipeline_runs
               WHERE updated_at < ? AND status IN ('completed', 'failed', 'noop')""",
            (cutoff,),
        )
        connection.execute(
            """INSERT INTO pipeline_runs
               (id, source_id, trigger, status, model_profile_id, model_name,
                started_at, updated_at)
               VALUES (?, ?, ?, 'running', ?, ?, ?, ?)""",
            (run_id, source, safe_trigger, profile or None, model or None, now, now),
        )
        row = connection.execute("SELECT * FROM pipeline_runs WHERE id=?", (run_id,)).fetchone()
    return dict(row)


def latest_open_pipeline_run(source_id: str) -> Optional[dict]:
    """Return only a recent run so a restart cannot attach work to an old session."""
    initialize_gui_database()
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    with connect_gui() as connection:
        row = connection.execute(
            """SELECT * FROM pipeline_runs
               WHERE source_id=? AND status IN ('running', 'checkpoint', 'failed')
                 AND updated_at>=?
               ORDER BY started_at DESC LIMIT 1""",
            (_safe_pipeline_text(source_id, 80), cutoff),
        ).fetchone()
    return dict(row) if row else None


def update_pipeline_run(
    run_id: str,
    status: str,
    *,
    gated_count: Optional[int] = None,
    processed_delta: int = 0,
    pending_count: Optional[int] = None,
    ready_count: Optional[int] = None,
    archived_count: Optional[int] = None,
    needs_triage_count: Optional[int] = None,
    pending_alignment_count: Optional[int] = None,
    delivered_count: Optional[int] = None,
    failed_delta: int = 0,
    duration_delta_ms: int = 0,
    error_code: str = "",
) -> dict:
    if status not in PIPELINE_RUN_STATUSES:
        raise ValueError("invalid pipeline run status")
    initialize_gui_database()
    now = utc_now()
    completed_at = now if status in {"completed", "failed", "noop"} else None
    safe_error = _safe_pipeline_text(error_code, 120) if error_code else ""
    values = {
        "gated_count": gated_count,
        "pending_count": pending_count,
        "ready_count": ready_count,
        "archived_count": archived_count,
        "needs_triage_count": needs_triage_count,
        "pending_alignment_count": pending_alignment_count,
        "delivered_count": delivered_count,
    }
    assignments = ["status=?", "updated_at=?", "completed_at=?"]
    parameters = [status, now, completed_at]
    for column, value in values.items():
        if value is not None:
            assignments.append(f"{column}=?")
            parameters.append(max(0, int(value)))
    assignments.extend(
        [
            "processed_count=processed_count+?",
            "failed_count=failed_count+?",
            "duration_ms=duration_ms+?",
            "last_error_code=?",
        ]
    )
    parameters.extend(
        [
            max(0, int(processed_delta)),
            max(0, int(failed_delta)),
            max(0, int(duration_delta_ms)),
            safe_error or None,
            run_id,
        ]
    )
    with connect_gui() as connection:
        cursor = connection.execute(
            f"UPDATE pipeline_runs SET {', '.join(assignments)} WHERE id=?",
            parameters,
        )
        if cursor.rowcount != 1:
            raise ValueError("pipeline run not found")
        row = connection.execute("SELECT * FROM pipeline_runs WHERE id=?", (run_id,)).fetchone()
    return dict(row)


def record_pipeline_event(
    operation: str,
    outcome: str,
    *,
    source_id: str,
    run_id: str = "",
    item_count: int = 0,
    duration_ms: int = 0,
    metrics: dict = None,
    error_code: str = "",
) -> dict:
    """Append a privacy-safe event. Message bodies and business identifiers are rejected."""
    if operation not in PIPELINE_EVENT_OPERATIONS:
        raise ValueError("invalid pipeline event operation")
    if outcome not in PIPELINE_EVENT_OUTCOMES:
        raise ValueError("invalid pipeline event outcome")
    initialize_gui_database()
    event_id = "event-" + uuid.uuid4().hex
    now = utc_now()
    safe_error = _safe_pipeline_text(error_code, 120) if error_code else ""
    sanitized_metrics = _sanitize_pipeline_metrics(metrics or {})
    with connect_gui() as connection:
        connection.execute(
            """INSERT INTO pipeline_events
               (id, run_id, source_id, operation, outcome, item_count, duration_ms,
                metrics_json, error_code, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                event_id,
                run_id or None,
                _safe_pipeline_text(source_id, 80),
                operation,
                outcome,
                max(0, int(item_count)),
                max(0, int(duration_ms)),
                json.dumps(sanitized_metrics, ensure_ascii=False, sort_keys=True),
                safe_error or None,
                now,
            ),
        )
        row = connection.execute("SELECT * FROM pipeline_events WHERE id=?", (event_id,)).fetchone()
    result = dict(row)
    result["metrics"] = json.loads(result.pop("metrics_json"))
    return result


def pipeline_log_snapshot(run_limit: int = 20, event_limit: int = 100) -> dict:
    """Return recent structured records for CLI/agent inspection."""
    initialize_gui_database()
    safe_run_limit = max(1, min(int(run_limit), 100))
    safe_event_limit = max(0, min(int(event_limit), 1000))
    with connect_gui() as connection:
        run_rows = connection.execute(
            "SELECT * FROM pipeline_runs ORDER BY started_at DESC LIMIT ?",
            (safe_run_limit,),
        ).fetchall()
        event_rows = (
            connection.execute(
                "SELECT * FROM pipeline_events ORDER BY created_at DESC LIMIT ?",
                (safe_event_limit,),
            ).fetchall()
            if safe_event_limit
            else []
        )
    runs = [dict(row) for row in run_rows]
    events = []
    for row in event_rows:
        event = dict(row)
        event["metrics"] = json.loads(event.pop("metrics_json"))
        events.append(event)
    return {
        "generatedAt": utc_now(),
        "privacy": {
            "containsMessageBodies": False,
            "containsStudentOrConversationIdentifiers": False,
            "retentionDays": 180,
        },
        "runs": runs,
        "events": events,
    }
