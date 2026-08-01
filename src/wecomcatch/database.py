import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from difflib import SequenceMatcher

from .paths import DATABASE_PATH, ensure_layout

_INITIALIZATION_LOCK = threading.RLock()
_INITIALIZED_DATABASES = set()
_VIEW_SCHEMA_VERSION = "2026-07-22.1"


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    report_path TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversation_registry(registry_id),
    sent_at TEXT,
    time_context TEXT,
    sender TEXT,
    direction TEXT,
    message_type TEXT NOT NULL,
    content TEXT NOT NULL,
    source_image TEXT,
    source_region_json TEXT,
    confidence REAL,
    sequence_order REAL,
    source_row INTEGER,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conversation_time
ON messages(conversation_id, sent_at);

CREATE TABLE IF NOT EXISTS checkpoints (
    conversation_id TEXT PRIMARY KEY REFERENCES conversation_registry(registry_id),
    phase TEXT NOT NULL,
    cursor_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversation_registry (
    registry_id TEXT PRIMARY KEY,
    identity_hint TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    is_filtered INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS conversation_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scan_id TEXT NOT NULL,
    registry_id TEXT NOT NULL,
    observed_title TEXT NOT NULL,
    observed_subtitle TEXT,
    observed_visible_time TEXT,
    observed_message_at TEXT,
    observed_time_precision TEXT,
    observed_row_index INTEGER,
    observed_unread_count_hint INTEGER DEFAULT 0,
    observed_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_observations_scan ON conversation_observations(scan_id);
CREATE INDEX IF NOT EXISTS idx_observations_registry ON conversation_observations(registry_id);

CREATE TABLE IF NOT EXISTS conversation_archive_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    registry_id TEXT NOT NULL,
    archive_status TEXT NOT NULL,
    last_archived_at TEXT,
    last_message_anchor TEXT,
    last_observed_message_at TEXT,
    last_observed_time_precision TEXT,
    last_observed_subtitle TEXT,
    message_count INTEGER DEFAULT 0,
    last_error TEXT,
    transitioned_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_archive_log_registry ON conversation_archive_log(registry_id);

CREATE TABLE IF NOT EXISTS schema_metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE VIEW IF NOT EXISTS conversation_archive_state AS
SELECT
    a.registry_id,
    a.archive_status,
    a.last_archived_at,
    a.last_message_anchor,
    a.last_observed_message_at,
    a.last_observed_time_precision,
    a.last_observed_subtitle,
    a.message_count,
    a.last_error,
    a.transitioned_at
FROM conversation_archive_log a
WHERE a.id IN (
    SELECT MAX(a2.id) FROM conversation_archive_log a2
    GROUP BY a2.registry_id
);

CREATE VIEW IF NOT EXISTS conversation_current_state AS
SELECT
    r.registry_id AS id,
    r.identity_hint,
    r.first_seen_at,
    r.is_filtered,
    o.observed_title AS title,
    o.observed_subtitle AS subtitle,
    o.observed_visible_time AS visible_time,
    o.observed_message_at AS observed_message_at,
    o.observed_time_precision AS observed_time_precision,
    o.observed_row_index AS row_index,
    o.observed_unread_count_hint AS unread_count_hint,
    o.observed_at AS last_seen_at,
    o.scan_id AS latest_scan_id,
    s.archive_status,
    s.last_archived_at,
    s.last_message_anchor,
    s.last_observed_message_at,
    s.last_observed_time_precision,
    s.last_observed_subtitle,
    s.message_count
FROM conversation_registry r
LEFT JOIN conversation_observations o ON o.id = (
    SELECT o2.id FROM conversation_observations o2
    WHERE o2.registry_id = r.registry_id
    ORDER BY o2.observed_at DESC, o2.id DESC LIMIT 1
)
LEFT JOIN conversation_archive_state s ON r.registry_id = s.registry_id;
"""


@contextmanager
def connect():
    ensure_layout()
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def initialize() -> None:
    database_key = str(DATABASE_PATH.resolve())
    with _INITIALIZATION_LOCK:
        if database_key in _INITIALIZED_DATABASES and DATABASE_PATH.exists():
            # Legacy rows can still be added by repair/import code after process
            # startup, so retain the idempotent data backfill without rerunning DDL.
            with connect() as connection:
                _backfill_archive_observation_baselines(connection)
            return
        with connect() as connection:
            connection.executescript(SCHEMA)
            columns = {row[1] for row in connection.execute("PRAGMA table_info(messages)")}
            if "sequence_order" not in columns:
                connection.execute("ALTER TABLE messages ADD COLUMN sequence_order REAL")
            if "source_row" not in columns:
                connection.execute("ALTER TABLE messages ADD COLUMN source_row INTEGER")
            if "time_context" not in columns:
                connection.execute("ALTER TABLE messages ADD COLUMN time_context TEXT")
            observation_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(conversation_observations)")
            }
            if "observed_message_at" not in observation_columns:
                connection.execute(
                    "ALTER TABLE conversation_observations ADD COLUMN observed_message_at TEXT"
                )
            if "observed_time_precision" not in observation_columns:
                connection.execute(
                    "ALTER TABLE conversation_observations ADD COLUMN observed_time_precision TEXT"
                )
            archive_columns = {
                row[1] for row in connection.execute("PRAGMA table_info(conversation_archive_log)")
            }
            if "last_observed_message_at" not in archive_columns:
                connection.execute(
                    "ALTER TABLE conversation_archive_log ADD COLUMN last_observed_message_at TEXT"
                )
            if "last_observed_time_precision" not in archive_columns:
                connection.execute(
                    "ALTER TABLE conversation_archive_log ADD COLUMN last_observed_time_precision TEXT"
                )
            if "last_observed_subtitle" not in archive_columns:
                connection.execute(
                    "ALTER TABLE conversation_archive_log ADD COLUMN last_observed_subtitle TEXT"
                )

            # View replacement must be atomic. Otherwise a concurrent GUI request can
            # observe the gap between DROP VIEW and CREATE VIEW.
            connection.commit()
            connection.execute("BEGIN IMMEDIATE")
            view_version = connection.execute(
                "SELECT value FROM schema_metadata WHERE key='view_schema_version'"
            ).fetchone()
            if view_version is None or view_version["value"] != _VIEW_SCHEMA_VERSION:
                _recreate_views(connection)
                connection.execute(
                    """INSERT INTO schema_metadata (key, value) VALUES ('view_schema_version', ?)
                       ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                    (_VIEW_SCHEMA_VERSION,),
                )
            _backfill_archive_observation_baselines(connection)
        migrate_schema()
        _INITIALIZED_DATABASES.add(database_key)


def _recreate_views(connection) -> None:
    connection.execute("DROP VIEW IF EXISTS conversation_current_state")
    connection.execute("DROP VIEW IF EXISTS conversation_archive_state")
    connection.execute(
        """CREATE VIEW conversation_archive_state AS
        SELECT
            a.registry_id,
            a.archive_status,
            a.last_archived_at,
            a.last_message_anchor,
            a.last_observed_message_at,
            a.last_observed_time_precision,
            a.last_observed_subtitle,
            a.message_count,
            a.last_error,
            a.transitioned_at
        FROM conversation_archive_log a
        WHERE a.id IN (
            SELECT MAX(a2.id) FROM conversation_archive_log a2
            GROUP BY a2.registry_id
        )"""
    )
    connection.execute(
        """CREATE VIEW conversation_current_state AS
        SELECT
            r.registry_id AS id,
            r.identity_hint,
            r.first_seen_at,
            r.is_filtered,
            o.observed_title AS title,
            o.observed_subtitle AS subtitle,
            o.observed_visible_time AS visible_time,
            o.observed_message_at,
            o.observed_time_precision,
            o.observed_row_index AS row_index,
            o.observed_unread_count_hint AS unread_count_hint,
            o.observed_at AS last_seen_at,
            o.scan_id AS latest_scan_id,
            s.archive_status,
            s.last_archived_at,
            s.last_message_anchor,
            s.last_observed_message_at,
            s.last_observed_time_precision,
            s.last_observed_subtitle,
            s.message_count
        FROM conversation_registry r
        LEFT JOIN conversation_observations o ON o.id = (
            SELECT o2.id FROM conversation_observations o2
            WHERE o2.registry_id = r.registry_id
            ORDER BY o2.observed_at DESC, o2.id DESC LIMIT 1
        )
        LEFT JOIN conversation_archive_state s ON r.registry_id = s.registry_id"""
    )


def _backfill_archive_observation_baselines(connection) -> None:
    """Populate absolute baselines for archives created before these columns existed."""
    rows = connection.execute(
        """
        SELECT id, registry_id, last_archived_at
        FROM conversation_archive_log
        WHERE archive_status IN ('complete', 'client_limit')
          AND last_archived_at IS NOT NULL
          AND last_observed_message_at IS NULL
        """
    ).fetchall()
    for row in rows:
        observation = connection.execute(
            """
            SELECT observed_subtitle, observed_visible_time, observed_message_at,
                   observed_time_precision, observed_at
            FROM conversation_observations
            WHERE registry_id = ? AND observed_at <= ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
            """,
            (row["registry_id"], row["last_archived_at"]),
        ).fetchone()
        if observation is None:
            continue
        message_at = observation["observed_message_at"]
        precision = observation["observed_time_precision"]
        if message_at is None and observation["observed_visible_time"]:
            message_at, precision = _resolve_observed_message_time(
                observation["observed_visible_time"], observation["observed_at"]
            )
        if message_at is None:
            message_row = connection.execute(
                """
                SELECT MAX(sent_at) AS latest_message_at
                FROM messages
                WHERE conversation_id=? AND sent_at IS NOT NULL
                """,
                (row["registry_id"],),
            ).fetchone()
            if message_row and message_row["latest_message_at"]:
                message_at = message_row["latest_message_at"]
                precision = "minute"
        connection.execute(
            """
            UPDATE conversation_archive_log
            SET last_observed_message_at=?, last_observed_time_precision=?,
                last_observed_subtitle=?
            WHERE id=?
            """,
            (message_at, precision, observation["observed_subtitle"], row["id"]),
        )


def migrate_schema() -> None:
    """Import a pre-registry database when a legacy table is present."""
    with connect() as connection:
        has_new_data = connection.execute("SELECT COUNT(*) FROM conversation_registry").fetchone()[
            0
        ]
        has_legacy_table = _table_exists(connection, "conversations")
        if has_new_data > 0 or not has_legacy_table:
            _migrate_foreign_keys_to_registry(connection)
            return

        old_rows = connection.execute(
            "SELECT id, title, subtitle, identity_hint, first_seen_at, last_seen_at, "
            "archive_status, earliest_anchor, latest_anchor, metadata_json FROM conversations"
        ).fetchall()

        migration_scan_id = "migration-20260616"
        migrated = 0

        for row in old_rows:
            meta = json.loads(row["metadata_json"])
            rid = row["id"]
            old_status = row["archive_status"]

            # registry
            is_filtered = 1 if old_status == "ignored" else 0
            connection.execute(
                "INSERT INTO conversation_registry (registry_id, identity_hint, first_seen_at, is_filtered) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(registry_id) DO NOTHING",
                (rid, row["identity_hint"], row["first_seen_at"], is_filtered),
            )

            # observation (use original first_seen_at as observed_at)
            connection.execute(
                """INSERT INTO conversation_observations
                   (scan_id, registry_id, observed_title, observed_subtitle,
                    observed_visible_time, observed_row_index,
                    observed_unread_count_hint, observed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    migration_scan_id,
                    rid,
                    row["title"],
                    row["subtitle"],
                    meta.get("visible_time"),
                    meta.get("row_index"),
                    meta.get("unread_count_hint", 0),
                    row["last_seen_at"],
                ),
            )

            # archive_log
            msg_count = connection.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
                (rid,),
            ).fetchone()[0]
            connection.execute(
                """INSERT INTO conversation_archive_log
                   (registry_id, archive_status, last_archived_at,
                    last_message_anchor, message_count, transitioned_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    rid,
                    row["archive_status"],
                    row["last_seen_at"],
                    row["latest_anchor"],
                    msg_count,
                    row["first_seen_at"],
                ),
            )
            migrated += 1

        if migrated > 0:
            import sys as _sys

            _sys.stderr.write(f"wecomcatch: migrated {migrated} conversations to new tables\n")
        _backfill_archive_observation_baselines(connection)
        _migrate_foreign_keys_to_registry(connection)
        return migrated


def _migrate_foreign_keys_to_registry(connection) -> None:
    """Point runtime foreign keys at the registry model."""
    _ensure_registry_rows_for_existing_messages(connection)
    if _table_references(connection, "messages", "conversations"):
        connection.execute("DROP TABLE IF EXISTS messages_new")
        connection.execute(
            """
            CREATE TABLE messages_new (
                id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL REFERENCES conversation_registry(registry_id),
                sent_at TEXT,
                time_context TEXT,
                sender TEXT,
                direction TEXT,
                message_type TEXT NOT NULL,
                content TEXT NOT NULL,
                source_image TEXT,
                source_region_json TEXT,
                confidence REAL,
                sequence_order REAL,
                source_row INTEGER,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO messages_new (
                id, conversation_id, sent_at, time_context, sender, direction, message_type,
                content, source_image, source_region_json, confidence, sequence_order,
                source_row, created_at
            )
            SELECT
                id, conversation_id, sent_at, time_context, sender, direction, message_type,
                content, source_image, source_region_json, confidence, sequence_order,
                source_row, created_at
            FROM messages
            """
        )
        connection.execute("DROP TABLE messages")
        connection.execute("ALTER TABLE messages_new RENAME TO messages")
        connection.execute(
            """CREATE INDEX IF NOT EXISTS idx_messages_conversation_time
               ON messages(conversation_id, sent_at)"""
        )
    if _table_references(connection, "checkpoints", "conversations"):
        connection.execute("DROP TABLE IF EXISTS checkpoints_new")
        connection.execute(
            """
            CREATE TABLE checkpoints_new (
                conversation_id TEXT PRIMARY KEY REFERENCES conversation_registry(registry_id),
                phase TEXT NOT NULL,
                cursor_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.execute(
            """
            INSERT INTO checkpoints_new (conversation_id, phase, cursor_json, updated_at)
            SELECT conversation_id, phase, cursor_json, updated_at FROM checkpoints
            """
        )
        connection.execute("DROP TABLE checkpoints")
        connection.execute("ALTER TABLE checkpoints_new RENAME TO checkpoints")


def _ensure_registry_rows_for_existing_messages(connection) -> None:
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT OR IGNORE INTO conversation_registry (registry_id, identity_hint, first_seen_at)
        SELECT conversation_id, conversation_id, COALESCE(MIN(created_at), ?)
        FROM messages
        GROUP BY conversation_id
        """,
        (now,),
    )
    connection.execute(
        """
        INSERT OR IGNORE INTO conversation_registry (registry_id, identity_hint, first_seen_at)
        SELECT conversation_id, conversation_id, COALESCE(MIN(updated_at), ?)
        FROM checkpoints
        GROUP BY conversation_id
        """,
        (now,),
    )


def _table_references(connection, table_name: str, referenced_table: str) -> bool:
    rows = connection.execute(f"PRAGMA foreign_key_list({table_name})").fetchall()
    return any(row["table"] == referenced_table for row in rows)


def _table_exists(connection, table_name: str) -> bool:
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        is not None
    )


def record_scan(candidates: list, scan_id: str = None) -> dict:
    """追加观测记录到 registry + observations，不修改归档状态。返回覆盖度报告。"""
    now = datetime.now(timezone.utc).isoformat()
    if scan_id is None:
        scan_id = f"scan-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    seen_count = 0
    new_count = 0
    new_registration_ids = []
    with connect() as connection:
        for candidate in candidates:
            rid = candidate["id"]
            observed_message_at, observed_time_precision = _resolve_observed_message_time(
                candidate.get("visible_time"), now
            )
            seen_count += 1
            existing = connection.execute(
                "SELECT 1 FROM conversation_registry WHERE registry_id = ?",
                (rid,),
            ).fetchone()
            if existing:
                connection.execute(
                    """INSERT INTO conversation_observations
                       (scan_id, registry_id, observed_title, observed_subtitle,
                        observed_visible_time, observed_message_at,
                        observed_time_precision, observed_row_index,
                        observed_unread_count_hint, observed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        scan_id,
                        rid,
                        candidate["title"],
                        candidate.get("subtitle"),
                        candidate.get("visible_time"),
                        observed_message_at,
                        observed_time_precision,
                        candidate.get("row_index"),
                        candidate.get("unread_count_hint", 0),
                        now,
                    ),
                )
            else:
                new_count += 1
                new_registration_ids.append(rid)
                connection.execute(
                    "INSERT INTO conversation_registry (registry_id, identity_hint, first_seen_at) "
                    "VALUES (?, ?, ?) ON CONFLICT(registry_id) DO NOTHING",
                    (rid, candidate["identity_hint"], now),
                )
                connection.execute(
                    """INSERT INTO conversation_observations
                       (scan_id, registry_id, observed_title, observed_subtitle,
                        observed_visible_time, observed_message_at,
                        observed_time_precision, observed_row_index,
                        observed_unread_count_hint, observed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        scan_id,
                        rid,
                        candidate["title"],
                        candidate.get("subtitle"),
                        candidate.get("visible_time"),
                        observed_message_at,
                        observed_time_precision,
                        candidate.get("row_index"),
                        candidate.get("unread_count_hint", 0),
                        now,
                    ),
                )
                connection.execute(
                    "INSERT INTO conversation_archive_log (registry_id, archive_status, transitioned_at) "
                    "VALUES (?, 'pending', ?)",
                    (rid, now),
                )
            filter_result = candidate.get("archive_filter") or {}
            connection.execute(
                "UPDATE conversation_registry SET is_filtered = ? WHERE registry_id = ?",
                (1 if filter_result.get("excluded") else 0, rid),
            )
    return {
        "scan_id": scan_id,
        "observed": seen_count,
        "new_registrations": new_count,
        "new_registration_ids": new_registration_ids,
    }


def _resolve_observed_message_time(label, observed_at):
    if not label:
        return None, None
    from .time_resolver import resolve_time_context, time_label_precision

    try:
        reference = datetime.fromisoformat(observed_at)
        resolved = resolve_time_context(label, reference)
        precision = time_label_precision(label, reference)
    except (TypeError, ValueError):
        return None, None
    return (resolved.isoformat(), precision) if resolved else (None, None)


def scan_coverage(scan_id: str) -> dict:
    """生成一次 scan 的覆盖度报告"""
    with connect() as connection:
        registry_total = connection.execute(
            "SELECT COUNT(*) FROM conversation_registry WHERE is_filtered = 0"
        ).fetchone()[0]
        filtered_count = connection.execute(
            "SELECT COUNT(*) FROM conversation_registry WHERE is_filtered = 1"
        ).fetchone()[0]
        observed_this_scan = connection.execute(
            "SELECT COUNT(DISTINCT registry_id) FROM conversation_observations WHERE scan_id = ?",
            (scan_id,),
        ).fetchone()[0]
        missing_from_registry = connection.execute(
            """SELECT COUNT(*) FROM (
                SELECT registry_id FROM conversation_registry WHERE is_filtered = 0
                EXCEPT
                SELECT DISTINCT registry_id FROM conversation_observations WHERE scan_id = ?
            )""",
            (scan_id,),
        ).fetchone()[0]
    return {
        "scan_id": scan_id,
        "registry_total": registry_total,
        "observed_this_scan": observed_this_scan,
        "missing_from_registry": missing_from_registry,
        "filtered_count": filtered_count,
    }


def replace_discovered_conversations(candidates: list) -> None:
    record_scan(
        candidates,
        scan_id=f"legacy-replace-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
    )
    with connect() as connection:
        for candidate in candidates:
            has_messages = connection.execute(
                "SELECT COUNT(*) FROM messages WHERE conversation_id=?",
                (candidate["id"],),
            ).fetchone()[0]
            if has_messages:
                _append_archive_status(
                    connection,
                    candidate["id"],
                    "complete",
                    datetime.now(timezone.utc).isoformat(),
                    has_messages,
                )


def status() -> dict:
    initialize()
    with connect() as connection:
        conversations = connection.execute(
            """SELECT
                CASE WHEN r.is_filtered = 1 THEN 'ignored'
                     ELSE COALESCE(s.archive_status, 'pending')
                END AS archive_status,
                COUNT(*) AS count
               FROM conversation_registry r
               LEFT JOIN conversation_archive_state s ON r.registry_id = s.registry_id
               GROUP BY
                CASE WHEN r.is_filtered = 1 THEN 'ignored'
                     ELSE COALESCE(s.archive_status, 'pending')
                END"""
        ).fetchall()
        messages = connection.execute("SELECT COUNT(*) count FROM messages").fetchone()["count"]
        runs = connection.execute(
            "SELECT id, mode, status, started_at FROM runs ORDER BY started_at DESC LIMIT 5"
        ).fetchall()
    return {
        "conversations": {row["archive_status"]: row["count"] for row in conversations},
        "messages": messages,
        "recent_runs": [dict(row) for row in runs],
    }


def merge_messages(messages: list, canonical_order: bool = True) -> dict:
    if not messages:
        return {"inserted": 0, "updated": 0, "matched": 0, "skipped": 0}
    conversation_id = messages[0]["conversation_id"]
    if any(message["conversation_id"] != conversation_id for message in messages):
        raise ValueError("all messages in a snapshot must belong to one conversation")
    inserted = updated = matched = skipped = 0
    with connect() as connection:
        _ensure_registry_row(connection, conversation_id)
        existing = connection.execute(
            """
            SELECT id, content, message_type, direction, confidence, sequence_order,
                   source_row, time_context, sent_at
            FROM messages WHERE conversation_id = ?
            ORDER BY sequence_order, created_at, rowid
            """,
            (conversation_id,),
        ).fetchall()
        existing_keys = [(row["message_type"], row["content"]) for row in existing]
        snapshot_keys = [(message["message_type"], message["content"]) for message in messages]
        snapshot_to_existing = {}
        if canonical_order:
            matcher = SequenceMatcher(a=existing_keys, b=snapshot_keys, autojunk=False)
            for block in matcher.get_matching_blocks():
                for offset in range(block.size):
                    snapshot_to_existing[block.b + offset] = block.a + offset
        else:
            existing_by_row = {}
            for index, row in enumerate(existing):
                if row["source_row"] is not None:
                    existing_by_row.setdefault(row["source_row"], []).append(index)
            consumed = set()
            for index, message in enumerate(messages):
                row_candidates = existing_by_row.get(message.get("source_row"), [])
                existing_index = next(
                    (
                        candidate_index
                        for candidate_index in row_candidates
                        if candidate_index not in consumed
                        and existing_keys[candidate_index] == snapshot_keys[index]
                    ),
                    None,
                )
                if existing_index is not None:
                    snapshot_to_existing[index] = existing_index
                    consumed.add(existing_index)

        next_orders = _orders_for_unmatched(existing, len(messages), snapshot_to_existing)
        for snapshot_index, message in enumerate(messages):
            existing_index = snapshot_to_existing.get(snapshot_index)
            if existing_index is not None:
                matched += 1
                row = existing[existing_index]
                better = (message.get("confidence") or 0) > (row["confidence"] or 0)
                if better or canonical_order:
                    connection.execute(
                        """
                        UPDATE messages SET direction=?, confidence=?, source_image=?,
                            source_region_json=?, sequence_order=?, source_row=?, time_context=?,
                            sent_at=COALESCE(?, sent_at) WHERE id=?
                        """,
                        (
                            message.get("direction") if better else row["direction"],
                            message.get("confidence") if better else row["confidence"],
                            message.get("source_snapshot"),
                            json.dumps({"row": message.get("source_row")}),
                            float(snapshot_index) if canonical_order else row["sequence_order"],
                            message.get("source_row") if canonical_order else row["source_row"],
                            message.get("time_context") or row["time_context"],
                            message.get("sent_at"),
                            row["id"],
                        ),
                    )
                    updated += int(better)
                continue
            if not canonical_order:
                skipped += 1
                continue
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO messages (
                    id, conversation_id, sent_at, sender, direction, message_type,
                    time_context, content, source_image, source_region_json, confidence, sequence_order,
                    source_row, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message["id"],
                    message["conversation_id"],
                    message.get("sent_at"),
                    message.get("sender"),
                    message.get("direction"),
                    message["message_type"],
                    message.get("time_context"),
                    message["content"],
                    message.get("source_snapshot"),
                    json.dumps({"row": message.get("source_row")}),
                    message.get("confidence"),
                    float(snapshot_index) if canonical_order else next_orders[snapshot_index],
                    message.get("source_row"),
                    message["extracted_at"],
                ),
            )
            inserted += cursor.rowcount
    return {"inserted": inserted, "updated": updated, "matched": matched, "skipped": skipped}


def rebuild_messages_from_snapshots(snapshots: list) -> dict:
    initialize()
    with connect() as connection:
        connection.execute("DELETE FROM messages")
    totals = {"inserted": 0, "updated": 0, "matched": 0}
    for messages in snapshots:
        result = merge_messages(messages)
        for key in totals:
            totals[key] += result[key]
    return totals


def direction_counts(conversation_id: str) -> dict:
    initialize()
    with connect() as connection:
        rows = connection.execute(
            "SELECT direction, COUNT(*) count FROM messages WHERE conversation_id=? GROUP BY direction",
            (conversation_id,),
        ).fetchall()
    return {row["direction"]: row["count"] for row in rows}


def direction_coverage(conversation_id: str) -> dict:
    initialize()
    with connect() as connection:
        row = connection.execute(
            """
            SELECT
                SUM(CASE WHEN message_type = 'text' THEN 1 ELSE 0 END) AS text_total,
                SUM(CASE WHEN message_type = 'text' AND direction IN ('incoming', 'outgoing')
                    THEN 1 ELSE 0 END) AS text_known,
                SUM(CASE WHEN message_type = 'text' AND COALESCE(direction, 'unknown') = 'unknown'
                    THEN 1 ELSE 0 END) AS text_unknown,
                SUM(CASE WHEN message_type != 'text' THEN 1 ELSE 0 END) AS non_text_total
            FROM messages WHERE conversation_id=?
            """,
            (conversation_id,),
        ).fetchone()
    return {key: int(row[key] or 0) for key in row.keys()}


def unknown_text_count(conversation_id: str) -> int:
    return direction_coverage(conversation_id)["text_unknown"]


def _ensure_registry_row(connection, conversation_id: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """INSERT OR IGNORE INTO conversation_registry
           (registry_id, identity_hint, first_seen_at)
           VALUES (?, ?, ?)""",
        (conversation_id, conversation_id, now),
    )


def _append_archive_status(
    connection,
    conversation_id: str,
    archive_status: str,
    transitioned_at: str,
    message_count: int,
    observed_message_at=None,
    observed_time_precision=None,
    observed_subtitle=None,
) -> None:
    _ensure_registry_row(connection, conversation_id)
    last_archived_at = transitioned_at if archive_status in {"complete", "client_limit"} else None
    connection.execute(
        """INSERT INTO conversation_archive_log
           (registry_id, archive_status, last_archived_at,
            last_observed_message_at, last_observed_time_precision,
            last_observed_subtitle, message_count, transitioned_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            conversation_id,
            archive_status,
            last_archived_at,
            observed_message_at if last_archived_at else None,
            observed_time_precision if last_archived_at else None,
            observed_subtitle if last_archived_at else None,
            message_count,
            transitioned_at,
        ),
    )


def set_conversation_status(conversation_id: str, archive_status: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    with connect() as connection:
        _ensure_registry_row(connection, conversation_id)
        msg_count = connection.execute(
            "SELECT COUNT(*) FROM messages WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()[0]
        observation = connection.execute(
            """
            SELECT observed_message_at, observed_time_precision, subtitle
            FROM conversation_current_state WHERE id=?
            """,
            (conversation_id,),
        ).fetchone()
        _append_archive_status(
            connection,
            conversation_id,
            archive_status,
            now,
            msg_count,
            observation["observed_message_at"] if observation else None,
            observation["observed_time_precision"] if observation else None,
            observation["subtitle"] if observation else None,
        )


def get_conversation_state(conversation_id: str) -> dict:
    """Return the latest archived identity used for guarded desktop operations."""
    initialize()
    with connect() as connection:
        row = connection.execute(
            """
            SELECT id, title, subtitle, identity_hint, row_index, visible_time,
                   unread_count_hint, is_filtered
            FROM conversation_current_state
            WHERE id = ?
            """,
            (conversation_id,),
        ).fetchone()
    if row is None:
        raise ValueError("conversation not found")
    return {
        "id": row["id"],
        "title": row["title"] or "",
        "subtitle": row["subtitle"],
        "identity_hint": row["identity_hint"],
        "row_index": int(row["row_index"]) if row["row_index"] is not None else 0,
        "visible_time": row["visible_time"],
        "unread_count_hint": int(row["unread_count_hint"] or 0),
        "is_filtered": bool(row["is_filtered"]),
    }


def update_conversation_row_index(conversation_id: str, row_index: int) -> None:
    now = datetime.now(timezone.utc).isoformat()
    scan_id = f"row-index-update-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    with connect() as connection:
        _ensure_registry_row(connection, conversation_id)
        current = connection.execute(
            """
            SELECT id, title, subtitle, visible_time, observed_message_at,
                   observed_time_precision, unread_count_hint
            FROM conversation_current_state
            WHERE id = ?
            """,
            (conversation_id,),
        ).fetchone()
        if current is not None:
            connection.execute(
                """INSERT INTO conversation_observations
                   (scan_id, registry_id, observed_title, observed_subtitle,
                    observed_visible_time, observed_message_at,
                    observed_time_precision, observed_row_index,
                    observed_unread_count_hint, observed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    scan_id,
                    conversation_id,
                    current["title"] or "",
                    current["subtitle"],
                    current["visible_time"],
                    current["observed_message_at"],
                    current["observed_time_precision"],
                    row_index,
                    current["unread_count_hint"] or 0,
                    now,
                ),
            )


def pending_conversations(limit: int = 0) -> list:
    initialize()
    query = """
        SELECT c.id, c.title, c.subtitle, c.identity_hint,
               c.row_index, c.visible_time, c.unread_count_hint
        FROM conversation_current_state c
        WHERE c.is_filtered = 0
          AND (c.archive_status IS NULL
               OR c.archive_status = 'pending'
               OR c.archive_status = 'failed'
               OR c.archive_status = 'partial'
               OR (c.archive_status = 'client_limit'
                   AND NOT EXISTS (
                       SELECT 1 FROM messages WHERE messages.conversation_id = c.id
                   )))
        ORDER BY c.row_index
    """
    parameters = ()
    if limit > 0:
        query += " LIMIT ?"
        parameters = (limit,)
    with connect() as connection:
        rows = connection.execute(query, parameters).fetchall()
    result = []
    for row in rows:
        result.append(
            {
                "id": row["id"],
                "title": row["title"],
                "subtitle": row["subtitle"],
                "identity_hint": row["identity_hint"],
                "row_index": int(row["row_index"]) if row["row_index"] is not None else 0,
                "identity_ambiguous": False,
                "visible_time": row["visible_time"],
                "unread_count_hint": int(row["unread_count_hint"] or 0),
            }
        )
    return result


def detect_and_mark_stale(scan_id: str = None) -> dict:
    """Mark conversations whose persisted absolute sidebar timestamp advanced."""
    initialize()
    marked = []
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT
                reg.registry_id AS id,
                current_state.title,
                current_state.subtitle AS current_subtitle,
                archive.last_observed_subtitle AS baseline_subtitle,
                current_state.observed_message_at AS current_message_at,
                archive.last_observed_message_at AS baseline_message_at,
                current_state.observed_time_precision AS current_time_precision,
                archive.last_observed_time_precision AS baseline_time_precision,
                current_state.unread_count_hint AS current_unread_count,
                current_state.last_seen_at AS current_observed_at
            FROM conversation_registry reg
            JOIN conversation_archive_state archive
              ON archive.registry_id = reg.registry_id
            JOIN conversation_current_state current_state
              ON current_state.id = reg.registry_id
            WHERE reg.is_filtered = 0
              AND archive.archive_status IN ('complete', 'client_limit')
              AND archive.last_archived_at IS NOT NULL
              AND current_state.last_seen_at > archive.last_archived_at
              AND (? IS NULL OR current_state.latest_scan_id = ?)
        """,
            (scan_id, scan_id),
        ).fetchall()

        for row in rows:
            reasons = _observation_change_reasons(row)
            if not reasons:
                continue
            now = datetime.now(timezone.utc).isoformat()
            _append_archive_status(connection, row["id"], "pending", now, 0)
            marked.append(
                {
                    "id": row["id"],
                    "title": row["title"],
                    "previous_preview": row["baseline_subtitle"],
                    "current_preview": row["current_subtitle"],
                    "previous_message_at": row["baseline_message_at"],
                    "current_message_at": row["current_message_at"],
                    "reasons": reasons,
                }
            )
    return {
        "marked_count": len(marked),
        "stale_conversations": marked,
    }


def _observation_change_reasons(row) -> list:
    reasons = []
    time_comparison = _compare_observed_message_time(
        row["current_message_at"],
        row["current_time_precision"],
        row["baseline_message_at"],
        row["baseline_time_precision"],
    )
    if time_comparison > 0:
        reasons.append("latest_message_at_advanced")
    elif row["current_message_at"] and not row["baseline_message_at"]:
        reasons.append("absolute_time_baseline_missing")

    # Minute and day-only labels can hide multiple messages in one bucket.
    if (row["current_subtitle"] or "") != (row["baseline_subtitle"] or ""):
        reasons.append("preview_changed")
    if int(row["current_unread_count"] or 0) > 0:
        reasons.append("unread_messages")
    return reasons


def _compare_observed_message_time(
    current_value,
    current_precision,
    baseline_value,
    baseline_precision,
) -> int:
    if not current_value or not baseline_value:
        return 0
    try:
        current_time = datetime.fromisoformat(current_value)
        baseline_time = datetime.fromisoformat(baseline_value)
    except (TypeError, ValueError):
        return 0
    if "day" in {current_precision, baseline_precision}:
        current_time = current_time.date()
        baseline_time = baseline_time.date()
    else:
        current_time = current_time.replace(second=0, microsecond=0)
        baseline_time = baseline_time.replace(second=0, microsecond=0)
    return (current_time > baseline_time) - (current_time < baseline_time)


def repair_time_context(batch_size: int = 500) -> dict:
    """回修已有消息的 sent_at 字段。

    对所有 sent_at IS NULL 的消息，用 resolve_time_context() 解析
    time_context 文本（以 created_at 为参考时间），更新 sent_at。
    每批 batch_size 条，分批执行避免长事务。
    """
    from .time_resolver import resolve_time_context

    initialize()
    total = 0
    updated = 0
    skipped = 0
    errors = 0
    last_id = ""
    while True:
        with connect() as connection:
            rows = connection.execute(
                "SELECT id, time_context, created_at FROM messages "
                "WHERE sent_at IS NULL AND time_context IS NOT NULL AND time_context != '' "
                "AND id > ? ORDER BY id LIMIT ?",
                (last_id, batch_size),
            ).fetchall()
            if not rows:
                break
            total += len(rows)
            for row in rows:
                try:
                    created = (
                        datetime.fromisoformat(row["created_at"]) if row["created_at"] else None
                    )
                    resolved = resolve_time_context(row["time_context"], created)
                    if resolved is not None:
                        cursor = connection.execute(
                            "UPDATE messages SET sent_at = ? WHERE id = ? AND sent_at IS NULL",
                            (resolved.isoformat(), row["id"]),
                        )
                        updated += cursor.rowcount if cursor.rowcount > 0 else 1
                    else:
                        skipped += 1
                except Exception:
                    errors += 1
            last_id = rows[-1]["id"]
    return {
        "total_checked": total,
        "updated": updated,
        "skipped_unrecognized": skipped,
        "errors": errors,
    }


def _orders_for_unmatched(existing, snapshot_length, mapping):
    existing_orders = [
        row["sequence_order"] if row["sequence_order"] is not None else float(index)
        for index, row in enumerate(existing)
    ]
    orders = {}
    for snapshot_index in range(snapshot_length):
        if snapshot_index in mapping:
            orders[snapshot_index] = existing_orders[mapping[snapshot_index]]
            continue
        left = next(
            (index for index in range(snapshot_index - 1, -1, -1) if index in mapping), None
        )
        right = next(
            (index for index in range(snapshot_index + 1, snapshot_length) if index in mapping),
            None,
        )
        if left is None and right is None:
            orders[snapshot_index] = float(snapshot_index)
        elif left is None:
            right_order = existing_orders[mapping[right]]
            orders[snapshot_index] = right_order - (right - snapshot_index)
        elif right is None:
            left_order = orders[left]
            orders[snapshot_index] = left_order + (snapshot_index - left)
        else:
            left_order = orders[left]
            right_order = existing_orders[mapping[right]]
            fraction = (snapshot_index - left) / (right - left)
            orders[snapshot_index] = left_order + (right_order - left_order) * fraction
    return orders
