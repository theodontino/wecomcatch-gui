"""Local-first semantic index, hybrid retrieval, and grounded search answers.

The index is deliberately disposable: the archive database remains the source of truth and
``semantic.sqlite3`` can be rebuilt at any time.  LM Studio is used only through its loopback
OpenAI-compatible and management APIs; a missing service degrades to FTS-only retrieval.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import struct
from contextlib import contextmanager
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .keychain import ModelKeychain
from .openai_compat import load_api_secret, request_headers
from .paths import DATABASE_PATH, SEMANTIC_DATABASE_PATH

try:  # sqlite-vec is bundled for packaged builds.
    import sqlite_vec  # type: ignore
except ImportError:  # pragma: no cover - exercised only in minimal source environments
    sqlite_vec = None

DEFAULT_LM_BASE_URL = "http://127.0.0.1:1234/v1"
DEFAULT_LM_MANAGEMENT_URL = "http://127.0.0.1:1234"
MAX_EMBED_BATCH = 32
RRF_K = 60


@contextmanager
def _connect(path=None):
    path = path or SEMANTIC_DATABASE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        if sqlite_vec is not None and hasattr(connection, "enable_load_extension"):
            try:
                connection.enable_load_extension(True)
                sqlite_vec.load(connection)
                connection.enable_load_extension(False)
            except (OSError, sqlite3.Error):
                try:
                    connection.enable_load_extension(False)
                except sqlite3.Error:
                    pass
                pass
        _initialize(connection)
        yield connection
        connection.commit()
    finally:
        connection.close()


def _initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS semantic_messages (
            message_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            content TEXT NOT NULL,
            sender TEXT,
            direction TEXT NOT NULL DEFAULT 'unknown',
            sent_at TEXT,
            created_at TEXT,
            sequence_order REAL,
            content_fingerprint TEXT NOT NULL,
            indexed_at TEXT NOT NULL,
            embedding_model TEXT,
            embedding_dim INTEGER,
            embedding BLOB
        );
        CREATE INDEX IF NOT EXISTS idx_semantic_conversation
            ON semantic_messages(conversation_id, sequence_order);
        CREATE TABLE IF NOT EXISTS semantic_metadata (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        """
    )
    try:
        connection.execute(
            """CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                message_id UNINDEXED, conversation_id UNINDEXED, content,
                tokenize='trigram'
            )"""
        )
    except sqlite3.OperationalError:
        # Older SQLite builds can lack the trigram tokenizer.  The same table without a
        # tokenizer still gives a useful fallback for Latin text and LIKE covers Chinese.
        connection.execute(
            """CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                message_id UNINDEXED, conversation_id UNINDEXED, content
            )"""
        )


def _set_metadata(connection, key: str, value) -> None:
    connection.execute(
        "INSERT INTO semantic_metadata(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value, ensure_ascii=False)),
    )


def _metadata(connection) -> dict:
    result = {}
    for row in connection.execute("SELECT key, value FROM semantic_metadata"):
        try:
            result[row["key"]] = json.loads(row["value"])
        except (TypeError, ValueError, json.JSONDecodeError):
            result[row["key"]] = row["value"]
    return result


def _http_json(url: str, *, method: str = "GET", payload: dict | None = None, timeout=8) -> dict:
    request = Request(
        url,
        method=method,
        headers={"Content-Type": "application/json"},
        data=(
            json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        ),
    )
    with urlopen(request, timeout=timeout) as response:
        value = json.loads(response.read().decode("utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError("LM Studio returned an invalid response")
    return value


def _loopback(url: str) -> bool:
    parsed = urlparse(str(url or ""))
    return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}


def _management_url(profile: dict) -> str:
    value = str(profile.get("managementBaseUrl") or DEFAULT_LM_MANAGEMENT_URL).rstrip("/")
    if not _loopback(value):
        raise RuntimeError("LM Studio management address must be loopback HTTP")
    return value


def _embedding_base_url(profile: dict) -> str:
    value = str(profile.get("baseUrl") or DEFAULT_LM_BASE_URL).rstrip("/")
    if not _loopback(value):
        raise RuntimeError("embedding service address must be loopback HTTP")
    return value


def _models_payload_models(payload: dict) -> list[dict]:
    models = payload.get("models") or payload.get("data")
    if not isinstance(models, list):
        return []
    return [item for item in models if isinstance(item, dict)]


def ensure_embedding_model(profile: dict) -> dict:
    """Discover and, when requested, load an existing LM Studio embedding model."""
    if str(profile.get("capability") or "embedding") != "embedding":
        raise RuntimeError("embedding profile has the wrong capability")
    management = _management_url(profile)
    timeout = max(5, min(int(profile.get("timeoutSeconds") or 60), 120))
    wanted = str(profile.get("model") or "").strip()
    if not wanted:
        raise RuntimeError("embedding model key is not configured")
    payload = _http_json(management + "/api/v1/models", timeout=timeout)
    models = _models_payload_models(payload)
    match = next((item for item in models if item.get("key") == wanted), None)
    if match is None:
        # Some LM Studio versions expose a model id rather than key; accept an exact id
        # match but never pick an arbitrary model.
        match = next((item for item in models if item.get("id") == wanted), None)
    if match is None:
        raise RuntimeError("configured embedding model was not found in LM Studio")
    model_type = str(match.get("type") or "").lower()
    if model_type != "embedding":
        raise RuntimeError("configured LM Studio model is not an embedding model")
    instances = match.get("loaded_instances") or match.get("loadedInstances") or []
    if not instances:
        top_instances = payload.get("loaded_instances") or payload.get("loadedInstances") or []
        instances = [
            item
            for item in top_instances
            if isinstance(item, dict) and item.get("model") in {wanted, match.get("id")}
        ]
    loaded = bool(instances)
    if not loaded and bool(profile.get("autoLoad", True)):
        loaded_payload = _http_json(
            management + "/api/v1/models/load",
            method="POST",
            payload={"model": wanted},
            timeout=timeout,
        )
        loaded_type = str(loaded_payload.get("type") or "").lower()
        loaded_status = str(loaded_payload.get("status") or "").lower()
        if loaded_type != "embedding" or loaded_status != "loaded":
            raise RuntimeError("LM Studio did not load an embedding model")
        loaded = True
    if not loaded:
        raise RuntimeError("embedding model is not loaded")
    return {"model": wanted, "type": "embedding", "status": "loaded"}


def check_embedding_model(profile: dict | None) -> dict:
    """Detect/load the configured local embedding model without indexing or answering."""
    status = index_status()
    if not profile:
        return {
            "status": "not_configured",
            "modelKey": None,
            "loaded": False,
            "embeddingDimension": status.get("embeddingDimension"),
            "lastError": "embedding profile is not configured",
        }
    try:
        state = ensure_embedding_model(profile)
        return {
            "status": "loaded",
            "modelKey": state.get("model"),
            "loaded": True,
            "embeddingDimension": status.get("embeddingDimension"),
            "lastError": None,
        }
    except (HTTPError, URLError, OSError, RuntimeError, ValueError, TypeError) as error:
        return {
            "status": "error",
            "modelKey": str(profile.get("model") or "") or None,
            "loaded": False,
            "embeddingDimension": status.get("embeddingDimension"),
            "lastError": _safe_error(error),
        }


def _embedding_request(profile: dict, texts: list[str]) -> tuple[list[list[float]], str]:
    state = ensure_embedding_model(profile)
    base_url = _embedding_base_url(profile)
    secret = load_api_secret(ModelKeychain(str(profile.get("id") or "embedding")), base_url)
    request = Request(
        base_url + "/embeddings",
        method="POST",
        headers=request_headers(secret),
        data=json.dumps({"model": state["model"], "input": texts}, ensure_ascii=False).encode(
            "utf-8"
        ),
    )
    with urlopen(request, timeout=int(profile.get("timeoutSeconds") or 60)) as response:
        payload = json.loads(response.read().decode("utf-8"))
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list) or len(data) != len(texts):
        raise RuntimeError("LM Studio returned an invalid embedding response")
    vectors = []
    if any(not isinstance(item, dict) for item in data):
        raise RuntimeError("LM Studio returned an invalid embedding item")
    for item in sorted(data, key=lambda row: int(row.get("index", 0))):
        vector = item.get("embedding") if isinstance(item, dict) else None
        if not isinstance(vector, list) or not vector:
            raise RuntimeError("LM Studio returned an empty embedding")
        vectors.append([float(value) for value in vector])
    dimension = len(vectors[0])
    if any(len(vector) != dimension for vector in vectors):
        raise RuntimeError("LM Studio returned inconsistent embedding dimensions")
    return vectors, state["model"]


def _message_fingerprint(row: dict) -> str:
    value = "\x1f".join(
        str(row.get(key) or "")
        for key in (
            "message_id",
            "conversation_id",
            "content",
            "sender",
            "direction",
            "sent_at",
            "created_at",
        )
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _embedding_blob(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _decode_embedding(blob: bytes | None) -> list[float]:
    if not blob:
        return []
    size = len(blob) // 4
    return list(struct.unpack(f"<{size}f", blob))


def _sync_sqlite_vec(connection: sqlite3.Connection, dimension: int | None) -> bool:
    """Synchronize the disposable vec0 table with semantic_messages."""
    if sqlite_vec is None or not dimension:
        return False
    try:
        table = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='semantic_vectors'"
        ).fetchone()
        if table is None:
            connection.execute(
                "CREATE VIRTUAL TABLE semantic_vectors USING "
                f"vec0(embedding float[{int(dimension)}] distance_metric=cosine)"
            )
        rows = connection.execute(
            "SELECT rowid, embedding FROM semantic_messages WHERE embedding IS NOT NULL"
        ).fetchall()
        expected = {int(row["rowid"]): row["embedding"] for row in rows}
        existing = {
            int(row["rowid"])
            for row in connection.execute("SELECT rowid FROM semantic_vectors").fetchall()
        }
        for rowid in existing - expected.keys():
            connection.execute("DELETE FROM semantic_vectors WHERE rowid=?", (rowid,))
        existing_rows = {
            int(row["rowid"]): row["embedding"]
            for row in connection.execute("SELECT rowid, embedding FROM semantic_vectors")
        }
        for rowid, embedding in expected.items():
            if rowid in existing_rows and bytes(existing_rows[rowid]) == bytes(embedding):
                continue
            if rowid in existing_rows:
                connection.execute("DELETE FROM semantic_vectors WHERE rowid=?", (rowid,))
            connection.execute(
                "INSERT INTO semantic_vectors(rowid, embedding) VALUES(?, ?)",
                (rowid, embedding),
            )
        return True
    except (sqlite3.Error, OSError, TypeError, ValueError):
        _drop_vector_table(connection)
        return False


def _drop_vector_table(connection: sqlite3.Connection) -> None:
    """Best-effort cleanup when the optional sqlite-vec extension is unavailable."""
    try:
        connection.execute("DROP TABLE IF EXISTS semantic_vectors")
    except sqlite3.Error:
        # A vec0 table cannot be parsed after its extension is unavailable. Keep the
        # disposable table in place; a later run can load the extension and replace it.
        pass


def _sqlite_vec_ready(connection: sqlite3.Connection) -> bool:
    if sqlite_vec is None:
        return False
    return (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='semantic_vectors'"
        ).fetchone()
        is not None
    )


def _archive_rows() -> list[dict]:
    connection = sqlite3.connect(DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            """SELECT messages.id AS message_id, messages.conversation_id,
                      messages.content, messages.sender, messages.direction,
                      messages.sent_at, messages.created_at, messages.sequence_order
               FROM messages
               JOIN conversation_current_state state ON state.id=messages.conversation_id
               WHERE TRIM(COALESCE(messages.content, '')) <> ''
                 AND state.is_filtered=0
                 AND state.archive_status IN ('complete', 'client_limit')
               ORDER BY messages.conversation_id, messages.sequence_order,
                        messages.created_at, messages.id"""
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def run_index_update(profile: dict | None = None, rebuild: bool = False) -> dict:
    """Refresh FTS and best-effort embeddings; never mutates the archive database."""
    rows = _archive_rows()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    pending: list[dict] = []
    pending_ids: set[str] = set()
    with _connect() as connection:
        if rebuild:
            connection.execute("DELETE FROM semantic_messages")
            connection.execute("DELETE FROM messages_fts")
        existing = {
            row["message_id"]: dict(row)
            for row in connection.execute(
                "SELECT message_id, content_fingerprint, embedding_model, embedding_dim, embedding "
                "FROM semantic_messages"
            )
        }
        metadata = _metadata(connection)
        requested_model = str((profile or {}).get("model") or "").strip()
        model_changed = bool(
            profile
            and requested_model
            and metadata.get("embeddingModel") not in {None, requested_model}
        )
        if model_changed:
            # A model switch invalidates every vector, while FTS remains reusable.
            connection.execute(
                "UPDATE semantic_messages SET embedding_model=NULL, embedding_dim=NULL, embedding=NULL"
            )
            existing = {
                key: {**value, "embedding": None, "embedding_model": None, "embedding_dim": None}
                for key, value in existing.items()
            }
        seen = set()
        for row in rows:
            message = dict(row)
            fingerprint = _message_fingerprint(message)
            message["direction"] = message.get("direction") or "unknown"
            previous = existing.get(message["message_id"])
            changed = not previous or previous.get("content_fingerprint") != fingerprint
            needs_vector = bool(
                model_changed
                or changed
                or not previous
                or not previous.get("embedding")
                or not previous.get("embedding_dim")
                or (
                    previous
                    and metadata.get("embeddingDimension") is not None
                    and previous.get("embedding_dim") != int(metadata.get("embeddingDimension"))
                )
                or (
                    profile
                    and requested_model
                    and previous.get("embedding_model") != requested_model
                )
            )
            if needs_vector:
                message["embedding"] = None
                message["embedding_model"] = None
                message["embedding_dim"] = None
                if message["message_id"] not in pending_ids:
                    pending.append(message)
                    pending_ids.add(message["message_id"])
            else:
                message["embedding"] = previous.get("embedding")
                message["embedding_model"] = previous.get("embedding_model")
                message["embedding_dim"] = previous.get("embedding_dim")
            message["content_fingerprint"] = fingerprint
            message["indexed_at"] = now
            connection.execute(
                """INSERT INTO semantic_messages(
                    message_id, conversation_id, content, sender, direction, sent_at, created_at,
                    sequence_order, content_fingerprint, indexed_at, embedding_model,
                    embedding_dim, embedding
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(message_id) DO UPDATE SET
                    conversation_id=excluded.conversation_id, content=excluded.content,
                    sender=excluded.sender, direction=excluded.direction, sent_at=excluded.sent_at,
                    created_at=excluded.created_at, sequence_order=excluded.sequence_order,
                    content_fingerprint=excluded.content_fingerprint, indexed_at=excluded.indexed_at,
                    embedding_model=excluded.embedding_model, embedding_dim=excluded.embedding_dim,
                    embedding=excluded.embedding""",
                (
                    message["message_id"],
                    message["conversation_id"],
                    message["content"],
                    message.get("sender"),
                    message["direction"],
                    message.get("sent_at"),
                    message.get("created_at"),
                    message.get("sequence_order"),
                    message["content_fingerprint"],
                    message["indexed_at"],
                    message.get("embedding_model"),
                    message.get("embedding_dim"),
                    message.get("embedding"),
                ),
            )
            connection.execute(
                "DELETE FROM messages_fts WHERE message_id=?", (message["message_id"],)
            )
            connection.execute(
                "INSERT INTO messages_fts(message_id, conversation_id, content) VALUES(?,?,?)",
                (message["message_id"], message["conversation_id"], message["content"]),
            )
            seen.add(message["message_id"])
        if rows:
            placeholders = ",".join("?" for _ in seen)
            if placeholders:
                connection.execute(
                    f"DELETE FROM semantic_messages WHERE message_id NOT IN ({placeholders})",
                    tuple(seen),
                )
                connection.execute(
                    f"DELETE FROM messages_fts WHERE message_id NOT IN ({placeholders})",
                    tuple(seen),
                )
        else:
            connection.execute("DELETE FROM semantic_messages")
            connection.execute("DELETE FROM messages_fts")

        vector_status = "ready"
        error = None
        vector_model = metadata.get("embeddingModel")
        vector_dimension = metadata.get("embeddingDimension")
        if profile and not pending and rows and vector_dimension:
            try:
                probe_vectors, probe_model = _embedding_request(profile, ["WCG embedding probe"])
                probe_dimension = len(probe_vectors[0])
                if probe_model != vector_model or int(vector_dimension) != probe_dimension:
                    connection.execute(
                        "UPDATE semantic_messages "
                        "SET embedding_model=NULL, embedding_dim=NULL, embedding=NULL"
                    )
                    pending = [dict(row) for row in rows]
                    pending_ids = {item["message_id"] for item in pending}
                    metadata["embeddingModel"] = probe_model
                    metadata["embeddingDimension"] = probe_dimension
                    vector_model = probe_model
                    vector_dimension = probe_dimension
                    _drop_vector_table(connection)
            except (HTTPError, URLError, OSError, RuntimeError, ValueError, TypeError) as caught:
                vector_status = "degraded"
                error = _safe_error(caught)
        if profile and pending:
            try:
                vectors_by_id = {}
                model = requested_model
                for offset in range(0, len(pending), MAX_EMBED_BATCH):
                    batch = pending[offset : offset + MAX_EMBED_BATCH]
                    texts = [_embedding_text(item) for item in batch]
                    vectors, model = _embedding_request(profile, texts)
                    for item, vector in zip(batch, vectors):
                        vectors_by_id[item["message_id"]] = (vector, model)
                dimensions = {len(vector) for vector, _ in vectors_by_id.values()}
                if len(dimensions) != 1:
                    raise RuntimeError("embedding dimensions changed within one batch")
                dimension = dimensions.pop() if dimensions else None
                previous_dimension = metadata.get("embeddingDimension")
                if previous_dimension and dimension and int(previous_dimension) != int(dimension):
                    # Re-embed the complete archive when the local model changes dimension.
                    vectors_by_id = {}
                    for offset in range(0, len(rows), MAX_EMBED_BATCH):
                        batch = rows[offset : offset + MAX_EMBED_BATCH]
                        vectors, model = _embedding_request(
                            profile, [_embedding_text(item) for item in batch]
                        )
                        for item, vector in zip(batch, vectors):
                            vectors_by_id[item["message_id"]] = (vector, model)
                    dimension = (
                        len(next(iter(vectors_by_id.values()))[0]) if vectors_by_id else dimension
                    )
                for message_id, (vector, model) in vectors_by_id.items():
                    connection.execute(
                        "UPDATE semantic_messages SET embedding_model=?, embedding_dim=?, embedding=? "
                        "WHERE message_id=?",
                        (model, len(vector), _embedding_blob(vector), message_id),
                    )
                vector_model = model if vectors_by_id else vector_model
                vector_dimension = dimension or vector_dimension
            except (HTTPError, URLError, OSError, RuntimeError, ValueError, TypeError) as caught:
                vector_status = "degraded"
                error = _safe_error(caught)
                _drop_vector_table(connection)
        elif pending:
            vector_status = "pending"
            _drop_vector_table(connection)

        vector_count = int(
            connection.execute(
                "SELECT COUNT(*) FROM semantic_messages WHERE embedding IS NOT NULL"
            ).fetchone()[0]
        )
        total = int(connection.execute("SELECT COUNT(*) FROM semantic_messages").fetchone()[0])
        backend_ready = False
        if vector_count and vector_dimension:
            vec_table_exists = (
                connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='semantic_vectors'"
                ).fetchone()
                is not None
            )
            if vec_table_exists and (
                metadata.get("vectorBackend") != "sqlite-vec"
                or (metadata.get("embeddingDimension") != int(vector_dimension))
            ):
                _drop_vector_table(connection)
            backend_ready = _sync_sqlite_vec(connection, int(vector_dimension))
        else:
            _drop_vector_table(connection)
        if vector_count < total:
            if profile and error is None:
                vector_status = "degraded" if not backend_ready else "pending"
            elif not profile:
                vector_status = "pending"
        elif not backend_ready:
            vector_status = "degraded" if profile else "fts_only"
            if error is None and profile:
                error = "sqlite-vec unavailable; FTS-only retrieval"
        _set_metadata(connection, "embeddingModel", vector_model)
        _set_metadata(connection, "embeddingDimension", vector_dimension)
        _set_metadata(connection, "vectorBackend", "sqlite-vec" if backend_ready else "fts-only")
        _set_metadata(connection, "lastIndexedAt", now)
        _set_metadata(connection, "lastError", error)
        _set_metadata(connection, "state", vector_status)
        fts_count = int(connection.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0])
        return {
            "state": vector_status,
            "total": total,
            "ftsCount": fts_count,
            "vectorCount": vector_count,
            "pending": max(0, total - vector_count),
            "embeddingModel": vector_model,
            "embeddingDimension": vector_dimension,
            "vectorBackend": "sqlite-vec" if backend_ready else "fts-only",
            "lastError": error,
        }


def index_status() -> dict:
    try:
        with _connect() as connection:
            metadata = _metadata(connection)
            total = int(connection.execute("SELECT COUNT(*) FROM semantic_messages").fetchone()[0])
            fts_count = int(connection.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0])
            vector_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM semantic_messages WHERE embedding IS NOT NULL"
                ).fetchone()[0]
            )
            return {
                "state": metadata.get("state") or ("ready" if fts_count else "empty"),
                "total": total,
                "ftsCount": fts_count,
                "vectorCount": vector_count,
                "pending": max(0, total - vector_count),
                "embeddingModel": metadata.get("embeddingModel"),
                "embeddingDimension": metadata.get("embeddingDimension"),
                "vectorBackend": metadata.get("vectorBackend") or "fts-only",
                "lastIndexedAt": metadata.get("lastIndexedAt"),
                "lastError": metadata.get("lastError"),
            }
    except (OSError, sqlite3.Error):
        return {
            "state": "empty",
            "total": 0,
            "ftsCount": 0,
            "vectorCount": 0,
            "pending": 0,
            "embeddingModel": None,
            "embeddingDimension": None,
            "vectorBackend": "fts-only",
            "lastIndexedAt": None,
            "lastError": "semantic index is unavailable",
        }


def clear_index() -> None:
    """Delete disposable search data while leaving the archive untouched."""
    with _connect() as connection:
        connection.execute("DELETE FROM semantic_messages")
        connection.execute("DELETE FROM messages_fts")
        _drop_vector_table(connection)
        connection.execute("DELETE FROM semantic_metadata")


def _embedding_text(item: dict) -> str:
    return " ".join(
        [
            "direction=" + str(item.get("direction") or "unknown"),
            "time=" + str(item.get("sent_at") or item.get("created_at") or "unknown"),
            str(item.get("content") or ""),
        ]
    )


def _safe_error(error: Exception) -> str:
    text = str(error).lower()
    if "sqlite-vec" in text or "fts-only" in text:
        return "sqlite-vec unavailable; FTS-only retrieval"
    if (
        isinstance(error, (URLError, ConnectionError))
        or "connection" in text
        or "timed out" in text
    ):
        return "LM Studio service unavailable"
    if "not found" in text or "not configured" in text:
        return "embedding model unavailable"
    return "embedding update failed"


def _eligible_ids(scope: str, conversation_id: str = "") -> set[str] | None:
    if scope == "all":
        return None
    from .summary_service import _eligible_message_ids

    return _eligible_message_ids(scope, conversation_id)


def _filters(filters: dict | None) -> tuple[str, str, str, str]:
    filters = filters or {}
    return (
        str(filters.get("scope") or "all").strip().lower(),
        str(filters.get("startDate") or filters.get("start_date") or "").strip(),
        str(filters.get("endDate") or filters.get("end_date") or "").strip(),
        str(filters.get("conversationId") or filters.get("conversation_id") or "").strip(),
    )


def _filter_row(
    row: dict,
    scope: str,
    start_date: str,
    end_date: str,
    conversation_id: str,
    allowed: set[str] | None,
    excluded: set[str] | None = None,
) -> bool:
    if conversation_id and row.get("conversation_id") != conversation_id:
        return False
    if allowed is not None and row.get("message_id") not in allowed:
        return False
    if excluded and row.get("message_id") in excluded:
        return False
    day = str(row.get("sent_at") or row.get("created_at") or "")[:10]
    if start_date and day and day < start_date:
        return False
    if end_date and day and day > end_date:
        return False
    return True


def _prepare_candidate_rowids(
    connection,
    scope: str,
    start_date: str,
    end_date: str,
    conversation_id: str,
    allowed: set[str] | None,
    excluded: set[str] | None,
) -> int:
    connection.execute("DROP TABLE IF EXISTS temp.semantic_candidate_rowids")
    connection.execute("CREATE TEMP TABLE semantic_candidate_rowids(rowid INTEGER PRIMARY KEY)")
    rows = connection.execute("SELECT rowid, * FROM semantic_messages").fetchall()
    eligible = []
    for row in rows:
        value = dict(row)
        if _filter_row(value, scope, start_date, end_date, conversation_id, allowed, excluded):
            eligible.append((int(row["rowid"]),))
    connection.executemany("INSERT INTO semantic_candidate_rowids(rowid) VALUES(?)", eligible)
    return len(eligible)


def _currently_allowed_conversation_ids() -> set[str]:
    """Read the archive policy at query time so a stale index cannot widen scope."""
    try:
        with sqlite3.connect(DATABASE_PATH) as archive:
            rows = archive.execute(
                "SELECT id FROM conversation_current_state WHERE is_filtered=0"
            ).fetchall()
    except sqlite3.Error:
        # Failure to verify current policy must not expose an unverified stale index.
        raise RuntimeError("current conversation policy is unavailable") from None
    return {str(row[0]) for row in rows}


def _fts_candidates(connection, query: str, limit: int = 30) -> list[dict]:
    query = str(query or "").strip()
    if not query:
        return []
    try:
        if len(query) < 3:
            rows = connection.execute(
                """SELECT sm.*, 1.0 AS rank
                   FROM messages_fts f
                   JOIN semantic_messages sm ON sm.message_id=f.message_id
                   JOIN temp.semantic_candidate_rowids c ON c.rowid=sm.rowid
                   WHERE f.content LIKE ? LIMIT ?""",
                (f"%{query}%", limit),
            ).fetchall()
        else:
            safe_query = query.replace('"', " ").strip()
            rows = connection.execute(
                """SELECT sm.*, bm25(messages_fts) AS rank
                   FROM messages_fts
                   JOIN semantic_messages sm ON sm.message_id=messages_fts.message_id
                   JOIN temp.semantic_candidate_rowids c ON c.rowid=sm.rowid
                   WHERE messages_fts MATCH ? ORDER BY rank LIMIT ?""",
                (safe_query, limit),
            ).fetchall()
    except sqlite3.OperationalError:
        rows = connection.execute(
            """SELECT sm.*, 1.0 AS rank
               FROM messages_fts f
               JOIN semantic_messages sm ON sm.message_id=f.message_id
               JOIN temp.semantic_candidate_rowids c ON c.rowid=sm.rowid
               WHERE f.content LIKE ? LIMIT ?""",
            (f"%{query}%", limit),
        ).fetchall()
    return [{**dict(row), "lexicalScore": 1.0 / (index + 1)} for index, row in enumerate(rows)]


def _sqlite_vec_candidates(connection, query_vector: list[float], limit: int = 30) -> list[dict]:
    if not _sqlite_vec_ready(connection):
        return []
    rows = connection.execute(
        """SELECT rowid, distance
           FROM semantic_vectors
           WHERE embedding MATCH ? AND k=?
             AND rowid IN (SELECT rowid FROM temp.semantic_candidate_rowids)""",
        (json.dumps(query_vector), limit),
    ).fetchall()
    result = []
    for row in rows:
        message = connection.execute(
            "SELECT * FROM semantic_messages WHERE rowid=?", (row["rowid"],)
        ).fetchone()
        if message is not None:
            distance = float(row["distance"])
            result.append({**dict(message), "semanticScore": 1.0 / (1.0 + distance)})
    return result


def _cosine(left: list[float], right: list[float]) -> float:
    if not left or not right or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(a * a for a in left))
    right_norm = math.sqrt(sum(b * b for b in right))
    return dot / (left_norm * right_norm) if left_norm and right_norm else 0.0


def search_messages(
    question: str,
    filters: dict | None = None,
    embedding_profile: dict | None = None,
    limit: int = 12,
) -> dict:
    scope, start_date, end_date, conversation_id = _filters(filters)
    if scope not in {"feedback_only", "important", "all"}:
        raise ValueError("search scope is invalid")
    allowed = _eligible_ids(scope, conversation_id)
    allowed_conversations = _currently_allowed_conversation_ids()
    with _connect() as connection:
        _prepare_candidate_rowids(
            connection,
            scope,
            start_date,
            end_date,
            conversation_id,
            allowed,
            None,
        )
        if allowed_conversations:
            placeholders = ",".join("?" for _ in allowed_conversations)
            connection.execute(
                f"DELETE FROM temp.semantic_candidate_rowids WHERE rowid IN ("
                f"SELECT rowid FROM semantic_messages WHERE conversation_id NOT IN ({placeholders}))",
                tuple(sorted(allowed_conversations)),
            )
        else:
            connection.execute("DELETE FROM temp.semantic_candidate_rowids")
        lexical = []
        for item in _fts_candidates(connection, question, 30):
            lexical.append(item)
        semantic = []
        semantic_error = None
        if embedding_profile and embedding_profile.get("enabled", True):
            try:
                vectors, query_model = _embedding_request(embedding_profile, [question])
                query_vector = vectors[0]
                metadata = _metadata(connection)
                if metadata.get("embeddingModel") != query_model:
                    raise RuntimeError("embedding index model does not match configured model")
                if int(metadata.get("embeddingDimension") or 0) != len(query_vector):
                    raise RuntimeError("embedding index dimension does not match query vector")
                if not _sqlite_vec_ready(connection):
                    raise RuntimeError("sqlite-vec backend unavailable")
                semantic = _sqlite_vec_candidates(connection, query_vector, 30)
            except (
                HTTPError,
                URLError,
                OSError,
                RuntimeError,
                ValueError,
                TypeError,
                sqlite3.Error,
            ) as caught:
                semantic_error = _safe_error(caught)
        by_id = {}
        for rank, row in enumerate(lexical, 1):
            by_id.setdefault(row["message_id"], {**row, "rrf": 0.0})
            by_id[row["message_id"]]["rrf"] += 1.0 / (RRF_K + rank)
        for rank, row in enumerate(semantic, 1):
            by_id.setdefault(row["message_id"], {**row, "rrf": 0.0})
            by_id[row["message_id"]].update({"semanticScore": row.get("semanticScore", 0.0)})
            by_id[row["message_id"]]["rrf"] += 1.0 / (RRF_K + rank)
        ordered = sorted(by_id.values(), key=lambda row: row["rrf"], reverse=True)
        selected = []
        conversation_counts: dict[str, int] = {}
        max_items = max(1, min(limit, 12))
        for item in ordered:
            cid = item["conversation_id"]
            if not conversation_id and conversation_counts.get(cid, 0) >= 4:
                continue
            selected.append(item)
            conversation_counts[cid] = conversation_counts.get(cid, 0) + 1
            if len(selected) >= max_items:
                break
        base_selected = list(selected)
        selected_ids = {item["message_id"] for item in selected}
        for item in base_selected:
            item_day = str(item.get("sent_at") or item.get("created_at") or "")[:10]
            neighbors = connection.execute(
                """SELECT message_id, conversation_id, content, sender, direction, sent_at, sequence_order
                   FROM semantic_messages
                   WHERE conversation_id=? AND sequence_order BETWEEN ? AND ?
                   ORDER BY sequence_order LIMIT 5""",
                (
                    item["conversation_id"],
                    (item.get("sequence_order") or 0) - 1,
                    (item.get("sequence_order") or 0) + 1,
                ),
            ).fetchall()
            item["context"] = []
            for neighbor in neighbors:
                value = dict(neighbor)
                if value["message_id"] == item["message_id"]:
                    continue
                neighbor_day = str(value.get("sent_at") or value.get("created_at") or "")[:10]
                if not item_day or neighbor_day != item_day:
                    continue
                if _filter_row(
                    value,
                    scope,
                    start_date,
                    end_date,
                    conversation_id,
                    allowed,
                    None,
                ):
                    if value["message_id"] in selected_ids:
                        continue
                    if (
                        not conversation_id
                        and conversation_counts.get(value["conversation_id"], 0) >= 4
                    ):
                        continue
                    if len(selected) >= max_items:
                        break
                    selected_ids.add(value["message_id"])
                    conversation_counts[value["conversation_id"]] = (
                        conversation_counts.get(value["conversation_id"], 0) + 1
                    )
                    selected.append(
                        {
                            **value,
                            "rrf": item.get("rrf", 0.0) * 0.99,
                            "_is_context": True,
                            "context": [],
                        }
                    )
        public_items = [
            {
                "message_id": item["message_id"],
                "conversation_id": item["conversation_id"],
                "content": item["content"],
                "sender": item.get("sender"),
                "direction": item.get("direction") or "unknown",
                "sent_at": item.get("sent_at"),
                "created_at": item.get("created_at"),
                "sequence_order": item.get("sequence_order"),
                "isContext": bool(item.get("_is_context")),
                "context": item.get("context") or [],
                "score": item.get("rrf", 0.0),
            }
            for item in selected
        ]
        return {
            "query": question,
            "items": public_items,
            "effectiveFilters": {
                "scope": scope,
                "startDate": start_date or None,
                "endDate": end_date or None,
                "conversationId": conversation_id or None,
            },
            "indexStatus": index_status(),
            "semanticError": semantic_error,
        }


def _qa_schema_payload(question: str, retrieved: list[dict], history: list[dict]) -> str:
    evidence = []
    for index, item in enumerate(retrieved, 1):
        evidence.append(
            f"[S{index:03d}] direction={item.get('direction') or 'unknown'} "
            f"time={item.get('sent_at') or item.get('created_at') or 'unknown'} "
            f"content={item.get('content') or ''}"
        )
    context = "\n".join(evidence)
    previous = "\n".join(
        f"Q: {entry.get('question', '')}\nA: {entry.get('answer', '')}"
        for entry in (history or [])[-4:]
    )
    return (
        "You answer a teacher using only the supplied evidence. Direction unknown must not be "
        "interpreted. Return JSON with status answered or insufficient_evidence, answer, citations. "
        "Each citation is {ref, quote}; ref must be one supplied S### and quote an exact substring. "
        "If evidence cannot confirm the answer, use insufficient_evidence and the fixed answer "
        "现有证据不足以确认。\n\n"
        f"Recent conversation context (not evidence):\n{previous or '(none)'}\n\n"
        f"Question:\n{question}\n\nEvidence:\n{context}"
    )


def answer_search_query(
    question: str,
    filters: dict | None = None,
    embedding_profile: dict | None = None,
    answer_profile: dict | None = None,
    history: list[dict] | None = None,
) -> dict:
    previous_questions = [
        str(item.get("question") or "").strip()
        for item in (history or [])[-4:]
        if item.get("question")
    ]
    retrieval_query = " ".join([*previous_questions[-1:], question]).strip() or question
    retrieval = search_messages(retrieval_query, filters, embedding_profile)
    items = retrieval["items"]
    base = {
        "status": "insufficient_evidence" if not items else "retrieval_only",
        "answer": "现有证据不足以确认。" if not items else None,
        "citations": [],
        "effectiveFilters": retrieval["effectiveFilters"],
        "indexStatus": retrieval["indexStatus"],
        "semanticError": retrieval.get("semanticError"),
        "retrievalQuery": retrieval_query,
        "items": items,
    }
    if not answer_profile or not answer_profile.get("enabled", True) or not items:
        return base
    base_url = str(answer_profile.get("baseUrl") or "").rstrip("/")
    model = str(answer_profile.get("model") or "").strip()
    if not base_url or not model:
        return base
    parsed_base = urlparse(base_url)
    if not (
        parsed_base.scheme == "https"
        or (
            parsed_base.scheme == "http"
            and parsed_base.hostname in {"127.0.0.1", "localhost", "::1"}
        )
    ):
        return base
    try:
        secret = load_api_secret(
            ModelKeychain(str(answer_profile.get("id") or "default")), base_url
        )
        payload = {
            "model": model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": "Return JSON only."},
                {"role": "user", "content": _qa_schema_payload(question, items, history or [])},
            ],
            "response_format": {"type": "json_object"},
        }
        request = Request(
            base_url + "/chat/completions",
            method="POST",
            headers=request_headers(secret),
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        )
        with urlopen(request, timeout=int(answer_profile.get("timeoutSeconds") or 60)) as response:
            body = json.loads(response.read().decode("utf-8"))
        content = body["choices"][0]["message"]["content"]
        result = json.loads(content)
        status = str(result.get("status") or "insufficient_evidence")
        answer = str(result.get("answer") or "").strip()
        citations = result.get("citations") or []
        refs = {f"S{index:03d}": item for index, item in enumerate(items, 1)}
        normalized = []
        seen_refs = set()
        for citation in citations:
            if not isinstance(citation, dict):
                raise ValueError("answer citation is invalid")
            ref = str(citation.get("ref") or "").strip()
            quote = str(citation.get("quote") or "").strip()
            if ref not in refs or not quote or quote not in str(refs[ref].get("content") or ""):
                raise ValueError("answer citation is not grounded")
            if ref in seen_refs:
                raise ValueError("answer citation is duplicated")
            seen_refs.add(ref)
            normalized.append({"ref": ref, "messageId": refs[ref]["message_id"], "quote": quote})
        if status == "answered" and (not answer or not normalized):
            raise ValueError("answer is missing grounded evidence")
        if status not in {"answered", "insufficient_evidence"}:
            status = "insufficient_evidence"
        if status == "insufficient_evidence":
            answer = "现有证据不足以确认。"
        base.update({"status": status, "answer": answer, "citations": normalized})
    except (
        HTTPError,
        URLError,
        OSError,
        RuntimeError,
        ValueError,
        TypeError,
        KeyError,
        json.JSONDecodeError,
    ):
        # Retrieval remains useful when the answer model is offline or malformed.
        return base
    return base


__all__ = [
    "answer_search_query",
    "check_embedding_model",
    "clear_index",
    "ensure_embedding_model",
    "index_status",
    "run_index_update",
    "search_messages",
]
