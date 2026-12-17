"""A local, rebuildable content index plus an explicit, independent archive."""

from __future__ import annotations

import fcntl
import hashlib
import math
import os
import sqlite3
import struct
import threading
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field

from .evidence_browser import _error, _read_archive
from .local_file_stage import file_hash, verified_copy
from .local_files import _chat_matches_for_file, scan_local_wecom_files
from .media_text import MediaWorker, extract

_SCHEMA = """
CREATE TABLE IF NOT EXISTS objects(
 digest TEXT PRIMARY KEY, size INTEGER, body TEXT, feature BLOB, extraction TEXT,
 archived TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS locations(
 id TEXT PRIMARY KEY, source TEXT, relative TEXT, title TEXT, category TEXT,
 stamp TEXT, mtime REAL, digest TEXT REFERENCES objects, active INTEGER, generation TEXT
);
CREATE INDEX IF NOT EXISTS by_digest ON locations(digest);
CREATE INDEX IF NOT EXISTS by_path ON locations(source,relative,active);
CREATE TABLE IF NOT EXISTS decisions(
 location TEXT, conversation TEXT, message TEXT, decision TEXT,
 PRIMARY KEY(location,conversation,message)
);
CREATE TABLE IF NOT EXISTS collected(
 conversation TEXT, message TEXT, ordinal INTEGER, state TEXT, hint TEXT, sender TEXT,
 time_hint TEXT, content TEXT, location TEXT, PRIMARY KEY(conversation,message,ordinal)
);
CREATE TABLE IF NOT EXISTS progress(
 id INTEGER PRIMARY KEY, state TEXT, done INTEGER, total INTEGER, errors INTEGER, stop INTEGER
);
INSERT OR IGNORE INTO progress VALUES(1,'idle',0,0,0,0);
"""


def _stamp(path):
    s = path.stat()
    return f"{s.st_dev}/{s.st_ino}/{s.st_size}/{s.st_mtime_ns}/{s.st_ctime_ns}"


def _distance(a, b):
    if not a or not b or len(a) != 3072 or len(b) != 3072:
        return None
    return math.dist(struct.unpack("<768f", a), struct.unpack("<768f", b))


class LibraryQuery(BaseModel):
    query: str = Field("", max_length=300)
    view: Literal["all", "images", "duplicates", "archive", "versions"] = "all"
    similar: str = ""
    offset: int = Field(0, ge=0)


class LibraryAction(BaseModel):
    action: Literal["start", "stop", "archive", "sources", "confirm", "exclude", "reset", "locate"]
    id: str = ""
    conversation: str = ""
    message: str = ""


class Library:
    def __init__(self, archive_path, wecom_root):
        self.archive_path = archive_path
        self.wecom_root = wecom_root

    @property
    def root(self):
        return self.archive_path().parent / "library"

    def progress(self):
        path = self.root / "catalog.sqlite3"
        if not path.is_file():
            return {"state": "idle", "done": 0, "total": 0}
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            state = dict(db.execute("SELECT state,done,total,errors FROM progress").fetchone())
        if state["state"] == "running":
            lock = self._lock()
            if lock:
                lock.close()
                state["state"] = "interrupted"
        return state

    @contextmanager
    def db(self):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.root / "catalog.sqlite3", timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.create_function("fold", 1, lambda x: (x or "").casefold())
            db.create_function("distance", 2, _distance)
            db.executescript(_SCHEMA)
            with db:
                yield db

    def roots(self):
        result = {"wecom": self.wecom_root()}
        if (self.root / "received").is_dir():
            result["wecom-received"] = self.root / "received"
        folder = os.environ.get("WCG_DINGTALK_EXPORT_DIR")
        if folder and Path(folder).is_absolute():
            export = Path(folder).resolve()
            runtime = self.root.parent.resolve()
            if not (runtime.is_relative_to(export) or export.is_relative_to(runtime)):
                result["ding-export"] = export
        return result

    def source_path(self, source, relative):
        root = self.roots().get(source)
        if not root:
            raise OSError
        path = root / relative
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise OSError
        return path

    def _index(self, db, source, item, generation, worker):
        relative = item["relativePath"]
        path = self.source_path(source, relative)
        stamp = _stamp(path)
        current = path.stat()
        if current.st_size != item["sizeBytes"] or current.st_mtime != item["_mtime"]:
            raise OSError
        old = db.execute(
            "SELECT digest FROM locations WHERE source=? AND relative=? AND active=1 AND stamp=?",
            (source, relative, stamp),
        ).fetchone()
        digest = old[0] if old else file_hash(path)
        existing = db.execute("SELECT extraction FROM objects WHERE digest=?", (digest,)).fetchone()
        media = None
        if (
            not existing
            or existing[0] == "failed"
            or (existing[0] == "metadata" and item["category"] != "other")
        ):
            media = extract(path, item["category"], worker)
        if stamp != _stamp(path):
            raise OSError
        key = hashlib.sha256(f"{source}\0{relative}\0{digest}".encode()).hexdigest()
        with db:
            if media:
                db.execute(
                    """INSERT INTO objects(digest,size,body,feature,extraction)
                            VALUES(?,?,?,?,?) ON CONFLICT(digest) DO UPDATE SET
                            body=excluded.body,feature=excluded.feature,extraction=excluded.extraction""",
                    (digest, item["sizeBytes"], *media),
                )
            db.execute(
                "UPDATE locations SET active=0 WHERE source=? AND relative=? AND active=1",
                (source, relative),
            )
            db.execute(
                "INSERT OR REPLACE INTO locations VALUES(?,?,?,?,?,?,?,?,1,?)",
                (
                    key,
                    source,
                    relative,
                    item["title"],
                    item["category"],
                    stamp,
                    item["_mtime"],
                    digest,
                    generation,
                ),
            )
        return bool(media and media[2] == "failed")

    def ingest(self, db, source, item, worker):
        if self._index(db, source, item, "collected", worker):
            return None
        return db.execute(
            "SELECT id FROM locations WHERE source=? AND relative=? AND active=1",
            (source, item["relativePath"]),
        ).fetchone()[0]

    def _lock(self):
        stream = (self.root / "index.lock").open("a")
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            stream.close()
            return None
        return stream

    def start(self):
        with self.db() as db:
            lock = self._lock()
            if not lock:
                raise _error(409, "library_busy", "已有索引任务")
            db.execute("UPDATE progress SET state='running',done=0,total=0,errors=0,stop=0")
        threading.Thread(target=self._run, args=(lock,), daemon=True).start()
        return {"state": "running"}

    def _run(self, lock):
        with lock, self.db() as db:
            try:
                self._scan(db)
            except Exception:
                with db:
                    db.execute("UPDATE progress SET state='failed'")

    def _scan(self, db):
        with closing(MediaWorker()) as worker:
            self._scan_files(db, worker)

    def _scan_files(self, db, worker):
        generation = uuid.uuid4().hex
        scans = {s: scan_local_wecom_files(p) for s, p in self.roots().items()}
        with db:
            db.execute(
                "UPDATE progress SET total=?", (sum(len(s["files"]) for s in scans.values()),)
            )
        errors = 0
        for source, scan in scans.items():
            failed = bool(scan["reason"] or not scan["accessible"])
            errors += int(failed)
            for item in scan["files"]:
                if db.execute("SELECT stop FROM progress").fetchone()[0]:
                    with db:
                        db.execute("UPDATE progress SET state='stopped'")
                    return
                try:
                    errors += int(self._index(db, source, item, generation, worker))
                except (OSError, ValueError):
                    failed = True
                    errors += 1
                with db:
                    db.execute("UPDATE progress SET done=done+1, errors=?", (errors,))
            if not failed:
                with db:
                    db.execute(
                        "UPDATE locations SET active=0 WHERE source=? AND generation<>?",
                        (source, generation),
                    )
        with db:
            db.execute(
                "UPDATE progress SET state=?,errors=?",
                ("partial" if errors else "complete", errors),
            )

    def search(self, q: LibraryQuery):
        with self.db() as db:
            state = dict(db.execute("SELECT state,done,total,errors FROM progress").fetchone())
            if state["state"] == "running":
                lock = self._lock()
                if lock:
                    lock.close()
                    state["state"] = "interrupted"
            stats = db.execute("""SELECT count(*) groupsCount,coalesce(sum(size*(n-1)),0) duplicateBytes
                                FROM (SELECT size,count(*) n FROM locations JOIN objects USING(digest)
                                WHERE active=1 GROUP BY digest HAVING n>1)""").fetchone()
            vector = None
            clauses = ["(active=1 OR archived<>'' OR :view='versions')"]
            if q.similar:
                ref = self.lookup(db, q.similar)
                vector = ref["feature"]
                if not vector:
                    raise _error(409, "library_feature_missing", "图片特征不可用")
                clauses.extend(["feature IS NOT NULL", "id<>:similar"])
            clauses.append("instr(fold(title),:query)>0 OR instr(fold(body),:query)>0")
            filters = {
                "images": "category='image'",
                "archive": "archived<>''",
                "duplicates": "copies>1 AND active=1",
                "versions": "versions>1",
                "all": "1",
            }
            clauses.append(filters[q.view])
            order = (
                "distance(feature,:vector)"
                if vector
                else {"duplicates": "size DESC,digest", "versions": "source,relative"}.get(
                    q.view, "mtime DESC"
                )
            )
            where = " AND ".join(f"({c})" for c in clauses)
            rows = db.execute(
                f"""WITH paths AS (
                SELECT *,sum(active) OVER(PARTITION BY digest) copies,
                count(*) OVER(PARTITION BY source,relative) versions FROM locations)
                SELECT id,title,source,category,size,digest,active,copies,versions,extraction,
                archived<>'' AS saved,feature IS NOT NULL AS visual,
                substr(body,max(1,instr(fold(body),:query)-25),110) snippet,
                count(*) OVER() total
                FROM paths JOIN objects USING(digest) WHERE {where}
                ORDER BY {order},id LIMIT 50 OFFSET :offset""",
                dict(
                    view=q.view,
                    query=q.query.strip().casefold(),
                    vector=vector,
                    similar=q.similar,
                    offset=q.offset,
                ),
            ).fetchall()
            return {
                **state,
                **dict(stats),
                "totalMatches": rows[0]["total"] if rows else 0,
                "items": [dict(r) for r in rows],
            }

    @staticmethod
    def lookup(db, key):
        row = db.execute(
            "SELECT * FROM locations JOIN objects USING(digest) WHERE id=?", (key,)
        ).fetchone()
        if not row:
            raise _error(404, "library_missing", "请刷新资料库")
        return row

    def sources(self, db, row, action):
        if row["source"] not in {"wecom", "wecom-received"} or not self.archive_path().is_file():
            return {"matches": []}
        with _read_archive(self.archive_path()) as archive:
            matches = []
            for record in db.execute(
                "SELECT conversation,message,min(ordinal) AS ordinal FROM collected WHERE location=? GROUP BY conversation,message",
                (row["id"],),
            ):
                parent = archive.execute(
                    """SELECT c.title,m.content,m.sent_at
                    FROM conversation_current_state c LEFT JOIN messages m
                    ON m.conversation_id=c.id AND m.id=? WHERE c.id=? AND c.is_filtered=0""",
                    (record["message"], record["conversation"]),
                ).fetchone()
                if parent and (parent["content"] or record["message"].startswith("live-")):
                    matches.append(
                        dict(
                            conversationId=record["conversation"],
                            messageId=record["message"],
                            conversationTitle=parent["title"],
                            content=parent["content"] or "来自可见窗口，暂无归档消息定位",
                            sentAt=parent["sent_at"],
                            matchConfidence="collected",
                        )
                    )
            if not matches and row["source"] == "wecom":
                _, matches = _chat_matches_for_file(
                    archive,
                    {"title": row["title"], "_mtime": row["mtime"], "category": row["category"]},
                    include_context=True,
                )
        if action.action != "sources":
            pair = (action.conversation, action.message)
            if not any((m["conversationId"], m["messageId"]) == pair for m in matches):
                raise _error(409, "library_changed", "来源已变化，请重新核对")
            db.execute(
                "INSERT OR REPLACE INTO decisions VALUES(?,?,?,?)",
                (row["id"], *pair, action.action),
            )
        decisions = {
            (c, m): v
            for c, m, v in db.execute(
                "SELECT conversation,message,decision FROM decisions WHERE location=?", (row["id"],)
            )
        }
        for m in matches:
            m["decision"] = decisions.get((m["conversationId"], m["messageId"]), "reset")
        return {"matches": matches}

    def action(self, action: LibraryAction):
        if action.action == "start":
            return self.start()
        with self.db() as db:
            if action.action == "stop":
                db.execute("UPDATE progress SET stop=1 WHERE state='running'")
                return {"state": "stop_requested"}
            row = self.lookup(db, action.id)
            if action.action in ("confirm", "exclude", "reset", "sources"):
                return self.sources(db, row, action)
            digest = row["digest"]
            try:
                if row["archived"]:
                    path = self.root / "archive" / row["archived"]
                    if file_hash(path) != digest:
                        raise OSError
                else:
                    path = self.source_path(row["source"], row["relative"])
                    if not row["active"] or file_hash(path) != digest:
                        raise OSError
                    if action.action == "archive":
                        suffix = path.suffix.lower()
                        name = digest + (
                            suffix if suffix[1:].isalnum() and len(suffix) < 14 else ".bin"
                        )
                        target = self.root / "archive" / name
                        verified_copy(path, target, digest)
                        db.execute("UPDATE objects SET archived=? WHERE digest=?", (name, digest))
                        path = target
                return {
                    "path": str(path),
                    "state": "archived" if action.action == "archive" else "located",
                }
            except OSError as e:
                raise _error(
                    409, "library_changed", "文件已变化、损坏或不可访问，请重新索引"
                ) from e


def register_library(app: FastAPI, archive_path, wecom_root):
    service = Library(archive_path, wecom_root)
    app.post("/api/v1/library/search")(service.search)
    app.post("/api/v1/library/action")(service.action)
    return service
