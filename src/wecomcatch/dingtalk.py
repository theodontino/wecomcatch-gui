"""Independent, local DingTalk archive. Never infer a send time from observation time."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import time
from collections import defaultdict
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from itertools import groupby
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field, model_validator

from .agent_redact_vault import _load_ledger, redact_text_global
from .control import WeComControlLease
from .desktop_batch import Fault, run_batch
from .desktop_history import (
    CheckpointIndex,
    checkpoint_start,
    snapshot_mapping,
    tail_anchor,
    walk_history,
)
from .evidence_browser import _error
from .native_worker import JSONLineWorker, WorkerStopped, helper_env, helper_path
from .scan_policy import baseline_reasons, scan_prefix
from .time_resolver import resolve_time_context
from .visible import classify_bubble_direction

SCHEMA = """
CREATE TABLE IF NOT EXISTS scan_history(
 profile TEXT PRIMARY KEY, full_at TEXT, quick_count INTEGER DEFAULT 0, row_count INTEGER
);
CREATE TABLE IF NOT EXISTS pending_sync(
 profile TEXT, chat TEXT, PRIMARY KEY(profile,chat)
);
CREATE TABLE IF NOT EXISTS older_parts(
 segment INTEGER PRIMARY KEY, tail INTEGER NOT NULL, ordinal INTEGER NOT NULL,
 digest TEXT NOT NULL, UNIQUE(tail,ordinal,digest)
);
CREATE TABLE IF NOT EXISTS history_outcome(
 chat TEXT PRIMARY KEY, ending TEXT NOT NULL, pages INTEGER NOT NULL,
 breaks INTEGER NOT NULL, linked INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS scopes(
 capability TEXT PRIMARY KEY, profile TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chats(
 id TEXT PRIMARY KEY,profile TEXT,title TEXT,preview TEXT,unread INTEGER,observed TEXT,
 coverage TEXT DEFAULT 'catalog',synced TEXT DEFAULT '',last_preview TEXT
);
CREATE TABLE IF NOT EXISTS segments(
 id INTEGER PRIMARY KEY,chat TEXT,observed TEXT,kind TEXT
);
CREATE TABLE IF NOT EXISTS messages(
 id INTEGER PRIMARY KEY,segment INTEGER,position INTEGER,content TEXT,sender TEXT,
 direction TEXT,kind TEXT,marker TEXT,
 UNIQUE(segment,position)
);
CREATE INDEX IF NOT EXISTS segment_chat ON segments(chat,id);
CREATE TABLE IF NOT EXISTS job(
 id INTEGER PRIMARY KEY,state TEXT,mode TEXT,total INTEGER,done INTEGER,
 skipped INTEGER,failed INTEGER,added INTEGER,reason TEXT,stop INTEGER,
 unread INTEGER,unchanged INTEGER,gaps INTEGER
);
INSERT OR IGNORE INTO job VALUES(1,'idle','',0,0,0,0,0,'',0,0,0,0);
"""
INCOMPLETE = {"gap", "no_scroll", "page_limit", "no_progress", "interrupted"}
READ = "dingtalk-archive-v1"
DRAFT = "dingtalk-draft-fill-v1"
IDLE = "dingtalk-idle-v1"
TARGET = r"^ding-[0-9a-f]{32}$"
YIELD_ERRORS = {
    "stopped",
    "selectionChanged",
    "foregroundChanged",
    "viewportCovered",
    "profileChanged",
}
SAFE_ERRORS = {
    *YIELD_ERRORS,
    "unsupportedChat",
    "permission",
    "notRunning",
    "ambiguousWindow",
    "unsupportedLayout",
    "missingProfile",
    "missingTarget",
    "notScrollable",
    "ambiguousComposer",
    "existingDraft",
    "draftRejected",
    "draftUncertain",
    "unreadTarget",
    "helperMissing",
    "helperFailed",
    "timeout",
    "controlBusy",
    "disabled",
    "noSelection",
    "noMessages",
    "ambiguousHistory",
}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DingError(Exception):
    def __init__(self, code):
        self.code = code if code in SAFE_ERRORS else "helperFailed"
        super().__init__(self.code)


def run_helper(tool, payload, cancel):
    if cancel is not None and cancel.is_set():
        raise DingError("stopped")
    with subprocess.Popen(
        [str(tool)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=helper_env(),
        stderr=subprocess.DEVNULL,
    ) as proc:
        deadline = time.monotonic() + 15
        try:
            while True:
                if cancel is not None and cancel.is_set():
                    raise DingError("stopped")
                try:
                    output, _ = proc.communicate(
                        payload, timeout=0.05 if cancel is not None else 15
                    )
                    if proc.returncode:
                        raise subprocess.CalledProcessError(proc.returncode, "WCGDingTalk")
                    return output
                except subprocess.TimeoutExpired:
                    if time.monotonic() >= deadline:
                        raise
                    payload = None
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


ARCHIVE_OPS = {"catalog", "recover", "select", "position", "read", "older", "bottom"}


def native(op, *, cancel=None, worker=None, **kwargs):
    if os.getenv("WECOMCATCH_TEST_ISOLATION") == "1" or os.getenv("WECOMCATCH_PREVIEW") == "1":
        raise DingError("disabled")
    tool = helper_path("WCGDingTalk")
    if not tool.is_file():
        raise DingError("helperMissing")
    try:
        command = dict(op=op, **kwargs)
        if worker is not None:
            if op not in ARCHIVE_OPS:
                raise DingError("disabled")
            data = worker.request(command, cancel)
        else:
            data = json.loads(run_helper(tool, json.dumps(command).encode(), cancel))
        if not isinstance(data, dict):
            raise DingError("helperFailed")
        if data.get("error"):
            raise DingError(data["error"])
        if op in {"read", "older", "bottom"} and not kwargs.get("restoreOnly"):
            normalize_page(data)
        return data
    except WorkerStopped as e:
        raise DingError("stopped") from e
    except (TimeoutError, subprocess.TimeoutExpired) as e:
        raise DingError("draftUncertain" if op == "fill" else "timeout") from e
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        raise DingError("draftUncertain" if op == "fill" else "helperFailed") from e


def marker_time(marker, reference=None):
    if not marker:
        return None
    if "T" in marker:
        try:
            dt = datetime.fromisoformat(marker)
        except ValueError:
            return None
        return dt.isoformat() if dt.tzinfo else None
    # Never turn a bare clock into today's date.
    if re.fullmatch(r"\d{1,2}:\d{2}", marker.strip()):
        return None
    parsed = resolve_time_context(marker.replace("/", "-").removeprefix("今天"), reference)
    return parsed.isoformat() if parsed else None


def normalize_page(page):
    for m in page["messages"]:
        box = m.pop("geometry", None)
        if box and m["direction"] == "unknown":
            direction, score = classify_bubble_direction(
                box["x"], box["width"], box["left"], box["span"], box["avatars"]
            )
            if score >= 0.95:
                m["direction"] = direction
        m["time"] = marker_time(m["time"]) or m["time"]


def signature(m):
    return (m["content"], m["kind"], m["sender"], m["time"])


def compatible(a, b):
    return (not a["time"] or not b["time"] or a["time"] == b["time"]) and (
        a["direction"] == "unknown"
        or b["direction"] == "unknown"
        or a["direction"] == b["direction"]
    )


def message_key(m):
    return m["kind"], m["content"], m["sender"]


def anchor(left, right, *, minimum=4, boundary=False):
    return tail_anchor(
        left,
        right,
        key=message_key,
        compatible=compatible,
        minimum=minimum,
        boundary_only=boundary,
    )


def overlap(left, right):
    if left and [signature(m) for m in left] == [signature(m) for m in right]:
        return len(left)
    match = anchor(left, right, minimum=2, boundary=True)
    return match.length if match else 0


def image_insertion_map(old, fresh):
    """Require an intact, uniquely dated pre-image sequence. No in-place fuzzy matching."""
    if len(old) < 4 or len(old) >= len(fresh) or any(m["kind"] == "image" for m in old):
        return None
    projected = [m for m in fresh if m["kind"] != "image"]
    if len(projected) == len(fresh) or len({m["content"] for m in old if m["kind"] == "text"}) < 4:
        return None
    start = checkpoint_start(projected, old, key=message_key, compatible=compatible)
    if start is None:
        return None
    pairs = zip(old, projected[start : start + len(old)])
    dates = {
        a["time"]
        for a, b in pairs
        if a["time"] == b["time"] and "T" in a["time"] and marker_time(a["time"])
    }
    if len(dates) < 2:
        return None
    mapping = snapshot_mapping([message_key(m) for m in old], [message_key(m) for m in fresh])
    indexed = [i for i, m in enumerate(fresh) if m["kind"] != "image"]
    indices = indexed[start : start + len(old)]
    if mapping != {idx: j for j, idx in enumerate(indices)}:
        return None
    # Only an image between two existing messages justifies reordering old positions.
    if indices[-1] - indices[0] + 1 == len(old):
        return None
    return mapping


def geometry_seam(earlier, previous):
    """Corroborate a sparse live seam. Frames are local to the same two viewports."""
    if not previous or not earlier:
        return 0
    first = previous[0]
    rect = first.get("rowFrame")
    if not rect or len(rect) != 4 or not all(v > 0 for v in rect[2:]):
        return 0
    starts = [i for i, r in enumerate(earlier) if r.get("rowFrame") == rect]
    if len(starts) != 1 or sum(r.get("rowFrame") == rect for r in previous) != 1:
        return 0
    suffix = earlier[starts[0] :]
    if len(suffix) > len(previous):
        return 0
    pairs = list(zip(suffix, previous))
    if not all(
        message_key(a) == message_key(b)
        and compatible(a, b)
        and a.get("rowFrame")
        and a.get("rowFrame") == b.get("rowFrame")
        for a, b in pairs
    ):
        return 0
    if len(pairs) == 1:
        if first["kind"] not in {"text", "file", "mixed"} or len(first["content"].strip()) < 6:
            return 0
        if not all(
            sum(message_key(m) == message_key(first) for m in side) == 1
            for side in (earlier, previous)
        ):
            return 0
    return len(pairs)


def live_overlap(page, seen):
    """A single shared UI node is evidence only within this live scroll operation."""
    earlier = page["messages"]
    if not earlier or not seen:
        return 0
    shared = page.get("sharedNodes", 0)
    if earlier[-1]["kind"] == "image" and seen[0]["kind"] == "image":
        # Indistinguishable image placeholders cannot be aligned by body text.
        # Require both the same AX elements and the same in-table positions.
        if 1 <= shared <= min(len(earlier), len(seen), page.get("priorViewport", 0)):
            pairs = list(zip(earlier[-shared:], seen[:shared]))
            if all(x["kind"] == y["kind"] == "image" for x, y in pairs):
                if (
                    all(
                        x.get("imageFrame")
                        and x["imageFrame"] == y.get("imageFrame")
                        and compatible(x, y)
                        for x, y in pairs
                    )
                    and len({tuple(x["imageFrame"]) for x, y in pairs}) == shared
                ):
                    return shared
                return 0
        if all(m["kind"] == "image" for m in earlier):
            return 0
    length = overlap(earlier, seen)
    if length:
        return length
    if 2 <= shared <= min(len(earlier), len(seen), page.get("priorViewport", 0)):
        pairs = list(zip(earlier[-shared:], seen[:shared]))
        if len({message_key(x) for x, _ in pairs}) >= 2 and all(
            message_key(x) == message_key(y) and compatible(x, y) for x, y in pairs
        ):
            return shared
    if shared >= 5 and shared <= min(len(earlier), len(seen)):
        # A date separator can enter or leave the viewport. Discard a disputed
        # context only for the same live AX elements, never across archive reads.
        pairs = list(zip(earlier[-shared:], seen[:shared]))
        matched = tail_anchor(
            earlier,
            seen,
            key=message_key,
            compatible=lambda x, y: (
                x["direction"] == y["direction"] or "unknown" in (x["direction"], y["direction"])
            ),
            minimum=shared,
            boundary_only=True,
        )
        disputed = [i for i, (x, y) in enumerate(pairs) if not compatible(x, y)]
        if (
            matched
            and matched.length == shared
            and disputed
            and (len(disputed) == 1 or page.get("priorViewport", 0) >= shared)
            and len({x["content"] for x, _ in pairs if x["kind"] == "text"}) >= 5
        ):
            for index in disputed:
                seen[index] = {**seen[index], "time": "", "timeConflict": True}
            return shared
    if not shared:
        return geometry_seam(earlier, seen[: page.get("priorViewport", 0)])
    if shared != 1:
        return 0
    a, b = earlier[-1], seen[0]
    if (
        a["kind"] not in {"text", "file", "mixed"}
        or not a["content"].strip()
        or not compatible(a, b)
    ):
        return 0
    if (a["content"], a["sender"], a["kind"]) != (b["content"], b["sender"], b["kind"]):
        return 0
    # A repeated short line far outside the shared viewport cannot invalidate
    # the identity of the same AX node on the two adjacent pages.
    nearby = seen[: page.get("priorViewport", len(seen))]
    return int(
        all(sum(m["content"] == a["content"] for m in seq) == 1 for seq in (earlier, nearby))
    )


def verified_hints(existing, incoming):
    """Fill only missing fields on previously aligned rows, never across a gap."""
    previous = None
    updates = []
    for pos, (old, new) in enumerate(zip(existing, incoming)):
        if message_key(old) != message_key(new) or not compatible(old, new):
            return []
        changes = {}
        if old["direction"] == "unknown" and new["direction"] in {"incoming", "outgoing"}:
            changes["direction"] = new["direction"]
        if (
            not old["time"]
            and not old.get("timeConflict")
            and "T" in new["time"]
            and not new.get("timeConflict")
            and marker_time(new["time"])
        ):
            changes["time"] = new["time"]
        label = old["time"] or changes.get("time")
        if label and "T" in label and marker_time(label):
            dt = datetime.fromisoformat(label)
            if previous and dt < previous:
                return []
            previous = dt
        if changes:
            updates.append((pos, changes))
    return updates


class DingCommand(BaseModel):
    action: Literal[
        "status",
        "probe",
        "catalog",
        "sync",
        "stop",
        "search",
        "messages",
        "packet",
        "files",
        "draft",
    ]
    mode: Literal["current", "quick", "full", "resume"] = "current"
    target: str = Field("", max_length=64)
    query: str = Field("", max_length=400)
    pages: int = Field(1, ge=1, le=500)
    limit: int = Field(50, ge=1, le=250)
    offset: int = Field(0, ge=0)
    text: str = Field("", max_length=16000)
    apply: bool = False
    confirmation: str = ""
    idle: bool = False
    idleRun: str = Field("", max_length=80)
    appSession: str = Field("", repr=False)

    @model_validator(mode="before")
    @classmethod
    def sync_budget(cls, fields):
        if isinstance(fields, dict) and fields.get("action") == "sync" and "pages" not in fields:
            mode = fields.get("mode", "current")
            # Preserve callers that explicitly confirmed the legacy one-page request.
            if fields.get("confirmation") == f"DING:sync:{mode}:1":
                return fields
            return {
                **fields,
                "pages": 500 if mode in ("full", "resume") else 10 if mode == "quick" else 1,
            }
        return fields


class DingGrant(BaseModel):
    secret: str
    scope: Literal["archive", "draft", "idle"]
    enabled: bool


class DingStore:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def db(self):
        root = self.path().parent / "dingtalk"
        root.mkdir(exist_ok=True, parents=True, mode=0o700)
        with closing(sqlite3.connect(root / "archive.sqlite3", timeout=5)) as db:
            db.row_factory = sqlite3.Row
            db.create_function("fold", 1, lambda s: (s or "").casefold())
            db.executescript(SCHEMA)
            with db:
                yield db

    def scope(self, db, cap=READ):
        row = db.execute("SELECT profile FROM scopes WHERE capability=?", (cap,)).fetchone()
        return row[0] if row else ""

    def catalog(self, db, profile, rows):
        with db:
            for row in rows:
                if not re.fullmatch(TARGET, row["id"]):
                    raise DingError("missingTarget")
                db.execute(
                    """INSERT INTO chats(id,profile,title,preview,unread,observed)
                VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET title=excluded.title,
                preview=excluded.preview,unread=excluded.unread,observed=excluded.observed""",
                    (row["id"], profile, row["title"], row["preview"], int(row["unread"]), now()),
                )

    def latest(self, db, target, limit=500):
        row = db.execute(
            "SELECT max(id) FROM segments WHERE chat=? AND id NOT IN (SELECT segment FROM older_parts)",
            (target,),
        ).fetchone()
        if row[0] is None:
            return None, []
        tail = db.execute(
            """SELECT content,sender,kind,marker AS time,direction FROM messages
        WHERE segment=? ORDER BY position DESC LIMIT ?""",
            (row[0], limit),
        ).fetchall()
        reference = datetime.fromisoformat(
            db.execute("SELECT observed FROM segments WHERE id=?", (row[0],)).fetchone()[0]
        )
        return row[0], [
            {**r, "time": marker_time(r["time"], reference) or r["time"]} for r in reversed(tail)
        ]

    def history_checkpoints(self, db, target, baseline):
        def segments():
            yield baseline
            older = db.execute(
                """SELECT s.id,m.content,m.sender,m.kind,m.marker AS time,m.direction
                   FROM segments s JOIN older_parts p ON p.segment=s.id JOIN messages m ON m.segment=s.id
                   WHERE s.chat=? ORDER BY s.id,m.position""",
                (target,),
            )
            for _, rows in groupby(older, key=lambda row: row["id"]):
                yield [dict(row) for row in rows]

        return CheckpointIndex(segments(), key=message_key, compatible=compatible)

    def insert_missing(self, db, segment, messages, positions):
        db.executemany(
            """INSERT INTO messages(segment,position,content,sender,direction,kind,marker)
            VALUES(?,?,?,?,?,?,?)""",
            (
                (segment, i, m["content"], m["sender"], m["direction"], m["kind"], m["time"])
                for i, m in zip(positions, messages)
            ),
        )

    def expand_segment(self, db, segment, messages, mapping):
        # Move existing rows from the right edge to preserve UNIQUE(segment, position).
        old = db.execute(
            "SELECT id,position FROM messages WHERE segment=? ORDER BY position", (segment,)
        ).fetchall()
        if len(old) != len(mapping):
            raise DingError("ambiguousHistory")
        start = old[0]["position"] - min(mapping)
        for i in sorted(mapping, reverse=True):
            row = old[mapping[i]]
            if row["position"] != start + i:
                db.execute(
                    "UPDATE messages SET position=? WHERE id=? AND segment=?",
                    (start + i, row["id"], segment),
                )
        extra = [i for i in range(len(messages)) if i not in mapping]
        self.insert_missing(db, segment, (messages[i] for i in extra), (start + i for i in extra))
        return len(extra)

    def record(self, db, target, messages, coverage, at_tail):
        if not messages:
            raise DingError("noMessages")
        segment, tail = self.latest(db, target, max(500, len(messages)))
        mapping = image_insertion_map(tail, messages) if at_tail and segment else None
        if mapping:
            added = self.expand_segment(db, segment, messages, mapping)
        else:
            added, coverage = self.append_segment(db, target, segment, tail, messages, coverage)
        db.execute(
            """UPDATE chats SET coverage=?,synced=?,last_preview=CASE WHEN ? THEN preview ELSE NULL END WHERE id=?""",
            (coverage, now(), at_tail and coverage in {"fits", "stationary", "overlap"}, target),
        )
        if coverage in INCOMPLETE:
            db.execute("UPDATE job SET gaps=gaps+1")
        return added

    def append_segment(self, db, target, segment, tail, messages, coverage):
        seam = overlap(tail, messages) if tail else 0
        prepend = []
        if tail and not seam:
            match = anchor(tail, messages, minimum=2)
            if (
                match
                and match.length == len(tail)
                and db.execute(
                    "SELECT count(*) FROM messages WHERE segment=?", (segment,)
                ).fetchone()[0]
                == len(tail)
            ):
                prepend = messages[: match.start]
                seam = match.end
            elif match and match.length >= 4 and match.start == 0:
                seam = match.end
        if not seam:
            if tail:
                coverage = "gap"
            segment = db.execute(
                "INSERT INTO segments(chat,observed,kind) VALUES(?,?,?)", (target, now(), coverage)
            ).lastrowid
        low, high = db.execute(
            "SELECT min(position),max(position) FROM messages WHERE segment=?", (segment,)
        ).fetchone()
        if seam:
            aligned = messages[len(prepend) : seam]
            old_rows = tail[-len(aligned) :]
            for offset, hints in verified_hints(old_rows, aligned):
                db.execute(
                    """UPDATE messages SET
                     direction=CASE WHEN direction='unknown' THEN coalesce(?,direction) ELSE direction END,
                     marker=CASE WHEN marker='' THEN coalesce(?,marker) ELSE marker END
                     WHERE segment=? AND position=?""",
                    (
                        hints.get("direction"),
                        hints.get("time"),
                        segment,
                        high - len(aligned) + 1 + offset,
                    ),
                )
        rows = messages[seam:]
        start = (high or 0) + 1
        if prepend:
            self.insert_missing(db, segment, prepend, range(low - len(prepend), low))
        self.insert_missing(db, segment, rows, range(start, start + len(rows)))
        return len(rows) + len(prepend), coverage

    def save_parts(self, db, target, parts):
        """Keep older evidence searchable, outside the verified tail and packet context."""
        if not parts:
            return 0
        tail, _ = self.latest(db, target, 1)
        added = 0
        for ordinal, part in enumerate(parts, 1):
            digest = hashlib.sha256(
                json.dumps([signature(m) for m in part], ensure_ascii=False).encode()
            ).hexdigest()
            if db.execute(
                "SELECT 1 FROM older_parts WHERE tail=? AND ordinal=? AND digest=?",
                (tail, ordinal, digest),
            ).fetchone():
                continue
            segment = db.execute(
                "INSERT INTO segments(chat,observed,kind) VALUES(?,?,'history_gap')",
                (target, now()),
            ).lastrowid
            db.execute("INSERT INTO older_parts VALUES(?,?,?,?)", (segment, tail, ordinal, digest))
            self.insert_missing(db, segment, part, range(1, len(part) + 1))
            added += len(part)
        return added

    def repeated_text(self, db, profile, target, items):
        """Compare complete text sequences, including detached and nonadjacent parts."""
        visible = {r["segment"] for r in items if r["kind"] == "text"}
        if not visible:
            return
        segments = defaultdict(list)
        for r in db.execute(
            """
            SELECT m.segment,m.id,m.content,m.kind,m.sender,m.direction,m.marker AS time,s.observed
            FROM segments s JOIN chats c ON c.id=s.chat JOIN messages m ON m.segment=s.id
            WHERE c.profile=? AND c.id=? AND m.kind='text'
            ORDER BY s.id DESC,m.position""",
            (profile, target),
        ):
            time_label = marker_time(r["time"], datetime.fromisoformat(r["observed"]))
            segments[r["segment"]].append(
                dict(r, time=time_label or r["time"], absolute=time_label)
            )
        # A four-row prefix rules out unrelated segments cheaply. Never combine
        # partial matches from different pieces to make a full-sequence match.
        candidates = defaultdict(set)
        matches = {}
        for segment, source in segments.items():
            if len(source) < 4 or len({m["content"] for m in source}) < 4:
                continue
            keys = [message_key(m) for m in source]
            if segment in visible:
                found = []
                for newer in candidates.get(tuple(keys[:4]), ()):
                    later = segments[newer]
                    start = checkpoint_start(later, source, key=message_key, compatible=compatible)
                    if start is None:
                        continue
                    aligned = later[start : start + len(source)]
                    if any(
                        a["absolute"] and a["absolute"] == b["absolute"]
                        for a, b in zip(source, aligned)
                    ):
                        found.append(aligned)
                if found:
                    for index, row in enumerate(source):
                        matches[row["id"]] = (len(found), found[0][index]["id"])
            for i in range(len(keys) - 3):
                candidates[tuple(keys[i : i + 4])].add(segment)
        for item in items:
            if item["id"] in matches:
                count, key = matches[item["id"]]
                item["possibleDuplicateCount"] = count
                if count == 1:
                    item["possibleDuplicateOf"] = "dm-" + str(key)

    def workflow_rows(self, target):
        """Read a chat under one snapshot so sync cannot shift offsets between pages."""
        q = DingCommand(action="messages", target=target)
        with self.db() as db:
            db.execute("BEGIN")
            profile = self.scope(db)
            if not profile:
                raise _error(409, "ding_disabled", "钉钉归档未启用")
            if not re.fullmatch(TARGET, target):
                raise _error(409, "ding_missingTarget", "请核对钉钉会话")
            return self.query(db, profile, q, whole_chat=True)["items"]

    def query(self, db, profile, q, *, whole_chat=False):
        search = q.query.strip().casefold()
        params = {
            "profile": profile,
            "q": search,
            "target": q.target,
            "limit": q.limit,
            "offset": q.offset,
        }
        if q.action == "search":
            sql = """SELECT id,title,unread,observed,synced,coverage,
             (SELECT count(*) FROM segments s JOIN messages m ON m.segment=s.id
              WHERE s.chat=c.id AND instr(fold(m.content),:q)) hits
             FROM chats c WHERE profile=:profile AND
             (instr(fold(title),:q) OR instr(fold(preview),:q) OR hits>0)
             ORDER BY observed DESC,id"""
        else:
            if not re.fullmatch(TARGET, q.target):
                raise DingError("missingTarget")
            clause = "instr(fold(m.content),:q)"
            if q.action == "packet":
                clause = """EXISTS (SELECT 1 FROM messages x WHERE x.segment=m.segment
                AND x.position BETWEEN m.position-2 AND m.position+2 AND instr(fold(x.content),:q))"""
            elif q.action == "files":
                clause += " AND m.kind IN ('image','file','mixed')"
            sql = f"""SELECT m.id,m.segment,m.position,m.content,m.kind,m.direction,m.marker AS timeHint,m.sender,
                s.observed,s.kind AS segmentCoverage,c.coverage,o.ending AS historyEnd,o.breaks AS historyBreaks,instr(fold(m.content),:q)>0 AS hit FROM messages m
                JOIN segments s ON s.id=m.segment JOIN chats c ON s.chat=c.id
                LEFT JOIN older_parts p ON p.segment=s.id LEFT JOIN history_outcome o ON o.chat=c.id
                WHERE c.profile=:profile AND c.id=:target AND {clause}
                ORDER BY coalesce(p.tail,s.id) DESC,coalesce(p.ordinal,0),s.id DESC,m.position DESC"""
        if whole_chat:
            if q.action != "messages" or q.offset or search:
                raise ValueError("invalid workflow selection")
            items = [dict(r) for r in db.execute(sql, params)]
            more = False
        else:
            rows = [dict(r) for r in db.execute(sql + " LIMIT :limit+1 OFFSET :offset", params)]
            more = len(rows) > q.limit
            items = rows[: q.limit]
        if q.action == "files":
            self.link_files(items)
        elif items and q.action in {"messages", "packet"}:
            self.repeated_text(db, profile, q.target, items)
        aliases = {
            title: "钉钉会话#" + key[5:13]
            for key, title in db.execute("SELECT id,title FROM chats WHERE profile=?", (profile,))
            if len(title) >= 2
        }
        if whole_chat:
            # All archive reads are complete. Release the snapshot before redaction.
            db.commit()
        names = (
            re.compile("|".join(map(re.escape, sorted(aliases, key=len, reverse=True))))
            if aliases
            else None
        )
        ledger = _load_ledger() if items and q.action != "search" else None
        for item in items:
            if "title" in item:
                item["title"] = "钉钉会话#" + item["id"][5:13]
            else:
                item["sent_at"] = marker_time(
                    item["timeHint"], datetime.fromisoformat(item["observed"])
                )
                content = item["content"]
                sender = item.pop("sender", "")
                if sender:
                    item["sender"] = (
                        "成员#" + hashlib.sha256((profile + sender).encode()).hexdigest()[:8]
                    )
                    content = content.replace(sender, item["sender"])
                if names:
                    content = names.sub(lambda m: aliases[m[0]], content)
                item["content"] = redact_text_global(content, ledger)
                item["id"] = "dm-" + str(item["id"])
        return {
            "items": items,
            "unknownDirectionOnPage": sum(i.get("direction") == "unknown" for i in items),
            "missingTimeOnPage": sum("timeHint" in i and not i["sent_at"] for i in items),
            "nextOffset": q.offset + q.limit if more else None,
            "order": "observed" if q.action == "search" else "newest_segment_first",
            "scope": "local_archive",
        }

    def link_files(self, items):
        """Filename matches are candidates only. Do not infer an image from its capture time."""
        path = self.path().parent / "library/catalog.sqlite3"
        for item in items:
            item["libraryCandidates"] = []
        if not path.is_file():
            return
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as library:
            files = library.execute("""SELECT id,title FROM locations JOIN objects USING(digest)
               WHERE source='ding-export' AND (active=1 OR archived<>'')""").fetchall()
        for item in items:
            text = item["content"].casefold()
            item["libraryCandidates"] = [
                key for key, title in files if title and title.casefold() in text
            ][:20]


class DingService(DingStore):
    def __init__(self, path, helper=native):
        super().__init__(path)
        self.cancel = threading.Event()
        self._worker = None
        self.page_progress = {}
        self.helper = self._native if helper is native else helper
        self.guard = threading.Lock()
        self.running = False
        self.idle_run = ""
        self.session = os.getenv("WCG_DING_GRANT_SESSION", "")

    def _native(self, op, **kwargs):
        if op in ARCHIVE_OPS:
            return native(op, cancel=self.cancel, worker=self._worker, **kwargs)
        return native(op, **kwargs)

    def status(self, db):
        job = dict(
            db.execute(
                "SELECT state,mode,total,done,skipped,failed,added,reason,unread,unchanged,gaps FROM job"
            ).fetchone()
        )
        if job["state"] == "running" and not self.running:
            job["state"] = "interrupted"
        profile = self.scope(db)
        counts = db.execute(
            """SELECT count(DISTINCT c.id),count(m.id) FROM chats c
          LEFT JOIN segments s ON s.chat=c.id LEFT JOIN messages m ON m.segment=s.id WHERE c.profile=?""",
            (profile,),
        ).fetchone()
        scan = db.execute("SELECT * FROM scan_history WHERE profile=?", (profile,)).fetchone()
        pending = db.execute(
            "SELECT count(*) FROM pending_sync WHERE profile=?", (profile,)
        ).fetchone()[0]
        reasons = baseline_reasons(
            {"finished_at": scan["full_at"]} if scan and scan["full_at"] else None,
            scan["quick_count"] if scan else 0,
        )
        recommendation = "full" if reasons else "resume" if pending else "quick"
        if pending:
            reasons.append("archive_incomplete")
        outstanding = dict(
            db.execute(
                """
            SELECT c.coverage,count(*) FROM pending_sync p JOIN chats c
            ON c.profile=p.profile AND c.id=p.chat WHERE p.profile=? GROUP BY c.coverage
        """,
                (profile,),
            )
        )
        return {
            **job,
            **(self.page_progress if job["state"] == "running" else {}),
            "recommendation": recommendation,
            "reasons": reasons,
            "pending": pending,
            "pendingByCoverage": outstanding,
            "pendingByHistoryEnd": dict(
                db.execute(
                    """SELECT coalesce(o.ending,'unmeasured'),count(*)
                FROM pending_sync p LEFT JOIN history_outcome o ON o.chat=p.chat WHERE p.profile=? GROUP BY 1""",
                    (profile,),
                )
            ),
            "enabled": bool(profile),
            "draftEnabled": bool(profile and self.scope(db, DRAFT) == profile),
            "idleEnabled": bool(profile and self.scope(db, IDLE) == profile),
            "conversations": counts[0],
            "messages": counts[1],
        }

    def progress(self):
        path = self.path().parent / "dingtalk/archive.sqlite3"
        if not path.is_file():
            return dict(state="idle", done=0, total=0, enabled=False, draftEnabled=False)
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.row_factory = sqlite3.Row
            job = dict(
                db.execute(
                    "SELECT state,mode,done,total,skipped,failed,reason,gaps,unread FROM job"
                ).fetchone()
            )
            profile = self.scope(db)
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='pending_sync'").fetchone():
                job["pending"] = db.execute(
                    "SELECT count(*) FROM pending_sync WHERE profile=?", (profile,)
                ).fetchone()[0]
            job.update(
                enabled=bool(profile),
                draftEnabled=bool(profile and profile == self.scope(db, DRAFT)),
                idleEnabled=bool(profile and profile == self.scope(db, IDLE)),
                idleRun=self.idle_run if self.running else "",
            )
            if job["state"] == "running" and not self.running:
                job["state"] = "interrupted"
            if job["state"] == "running":
                job.update(self.page_progress)
            return job

    def grant(self, body: DingGrant):
        if not self.session or not secrets.compare_digest(
            self.session.encode(), body.secret.encode()
        ):
            raise _error(403, "ding_disabled", "仅限当前应用授权")
        cap = {"archive": READ, "draft": DRAFT, "idle": IDLE}[body.scope]
        with self.guard, self.db() as db:
            if not body.enabled:
                if cap == READ or (cap == IDLE and self.running and self.idle_run):
                    self.cancel.set()
                    db.execute("UPDATE job SET stop=1")
                if cap == READ:
                    db.execute("DELETE FROM scopes")
                else:
                    db.execute("DELETE FROM scopes WHERE capability=?", (cap,))
            else:
                try:
                    with self.lease():
                        live = self.helper("profile")
                    profile = live["profile"]
                    if cap != READ and profile != self.scope(db):
                        raise DingError("profileChanged")
                    if cap == READ and profile != self.scope(db):
                        db.execute("DELETE FROM scopes")
                    db.execute("INSERT OR REPLACE INTO scopes VALUES(?,?)", (cap, profile))
                except DingError as err:
                    raise _error(
                        409, "ding_" + err.code, "请检查钉钉消息窗口和辅助功能权限"
                    ) from err
            return self.status(db)

    def check(self, db, profile):
        if (
            self.cancel.is_set()
            or self.scope(db) != profile
            or db.execute("SELECT stop FROM job").fetchone()[0]
        ):
            raise DingError("stopped")

    def history(self, db, profile, target, pages, mode):
        self.check(db, profile)
        args = dict(profile=profile, target=target)
        first = self.helper("read", **args)
        wheel = first.get("wheel", False)
        # DingTalk can expose a one-line preview before it attaches the history view.
        if wheel and mode != "current" and (len(first["messages"]) <= 1 or first.get("fits")):
            self.cancel.wait(0.40)
            self.check(db, profile)
            first = self.helper("read", **args)
        position = first.get("position")
        original = position
        seen = first["messages"]
        coverage = "visible"
        moved = False
        page_count = 0
        parts = []
        at_tail = False

        def checkpoint(completed):
            # Only acknowledged page data is retained. A pending reverse probe,
            # an account change, or a revoked archive grant cannot add a page.
            if not at_tail or not seen or completed < 1:
                return
            with self.guard, db:
                if self.scope(db) == profile:
                    added = self.store_history(
                        db, target, seen, parts, "interrupted", at_tail, completed
                    )
                    db.execute("UPDATE job SET added=added+?", (added,))

        try:
            if mode != "current" and position is not None and position < 0.999:
                self.check(db, profile)
                moved = True
                if wheel:
                    first = self.helper("bottom", **args)
                else:
                    self.helper("position", position=1, **args)
                    first = self.helper("read", **args)
                position = first.get("position")
                seen = first["messages"]
            if not seen:
                self.check(db, profile)
                self.cancel.wait(0.20)
                first = self.helper("read", **args)
                seen = first["messages"]
                position = first.get("position")
            at_tail = bool(first.get("fits")) or (position is not None and position >= 0.999)
            if mode != "current":
                coverage = "fits" if first.get("fits") and position is None else "page_limit"
            _, baseline = self.latest(db, target, -1 if mode == "resume" else 500)
            # Only accelerate inside a segment with a verified, contiguous live tail.
            cursor = None
            if mode == "resume" and wheel and at_tail and len(baseline) > 32:
                match = anchor(baseline, seen, boundary=True)
                if match:
                    cursor = len(baseline) - match.length
            checkpoints = None
            if mode == "resume" and wheel and at_tail:
                checkpoints = self.history_checkpoints(db, target, baseline)
            previous_page = seen
            last_position = position
            geometry = (first.get("height"), first.get("offset"))
            observe_loading = wheel and geometry[0] is not None
            loaded_older = False
            page_count = 1
            bridge = False
            skipped_page = []
            fine_until = 0
            recovery_attempts = 0
            nudge_used = False
            self.page_progress = {"page": 1, "pageBudget": pages}

            def advance(index, stable):
                nonlocal \
                    moved, \
                    previous_page, \
                    last_position, \
                    page_count, \
                    geometry, \
                    nudge_used, \
                    cursor, \
                    baseline
                self.check(db, profile)
                if (
                    checkpoints
                    and cursor is None
                    and not bridge
                    and index >= fine_until
                    and len(previous_page) >= 4
                    and len(previous_page) <= len(seen)
                ):
                    window = seen[: len(previous_page)]
                    if all(
                        message_key(x) == message_key(y) and compatible(x, y)
                        for x, y in zip(previous_page, window)
                    ):
                        hit = checkpoints.locate(window)
                        if hit and hit[1] > max(32, 4 * len(window)):
                            baseline, cursor = hit
                page_count = index + 2
                self.page_progress = {
                    "page": page_count,
                    "pageBudget": pages,
                    "historyBreaks": len(parts),
                }
                moved = True
                if wheel:
                    if (
                        observe_loading
                        and not nudge_used
                        and not bridge
                        and stable >= 2
                        and last_position is not None
                        and last_position > 0.001
                    ):
                        # A scroll stalled mid-window. Re-engage the viewport before giving up.
                        nudge_used = True
                        self.helper("older", bridge=True, **args)
                        self.check(db, profile)
                    page = self.helper(
                        "older",
                        bridge=bridge,
                        fast=not bridge
                        and index >= fine_until
                        and cursor is not None
                        and cursor > max(32, 4 * len(previous_page)),
                        fine=index < fine_until
                        or len(previous_page) < 5
                        or (mode == "resume" and len(previous_page) < 10),
                        **args,
                    )
                else:
                    self.helper("position", position=0.0, **args)
                    page = self.helper("read", **args)
                # Loading can briefly hide the scroll bar or leave the previous page on screen.
                if observe_loading and (
                    not page["messages"]
                    or (page.get("position") is None and not page.get("fits"))
                    or (
                        stable
                        and page["messages"] == previous_page
                        and page.get("position") == last_position
                    )
                ):
                    self.cancel.wait(0.55 if stable >= 2 else 0.3 if stable else 0.18)
                    self.check(db, profile)
                    reread = self.helper("read", **args)
                    if reread["messages"] and (
                        not page["messages"]
                        or reread["messages"] != page["messages"]
                        or reread.get("position") is not None
                    ):
                        if reread["messages"] == page["messages"] and "sharedNodes" in page:
                            reread["sharedNodes"] = page["sharedNodes"]
                        page = reread
                earlier = page["messages"]
                current_geometry = (page.get("height"), page.get("offset"))
                changed = (
                    (bridge and bool(earlier))
                    or (observe_loading and current_geometry != geometry)
                    or earlier != previous_page
                    or (wheel and last_position != page.get("position"))
                )
                if (
                    not bridge
                    and previous_page
                    and len(previous_page) <= len(seen)
                    and all(
                        message_key(a) == message_key(b)
                        and compatible(a, b)
                        and a.get("imageFrame") == b.get("imageFrame")
                        and a.get("rowFrame") == b.get("rowFrame")
                        for a, b in zip(previous_page, seen)
                    )
                ):
                    page["priorViewport"] = len(previous_page)
                geometry = current_geometry
                previous_page = earlier
                last_position = page.get("position")
                return page, changed

            previous = db.execute("SELECT coverage FROM chats WHERE id=?", (target,)).fetchone()
            eligible = previous and previous[0] in {"fits", "stationary", "overlap"}

            def reached_baseline():
                return (
                    eligible
                    and not parts
                    and at_tail
                    and baseline
                    and mode == "quick"
                    and anchor(baseline, seen)
                )

            budget = pages - 1
            if reached_baseline():
                coverage = "overlap"
                budget = 0
            elif position is None and budget and not observe_loading:
                coverage = "fits" if first.get("fits") else "no_scroll"
                budget = 0
            for index, page, changed, _, settled in walk_history(
                budget, 3 if observe_loading else 2, advance
            ):
                earlier = page["messages"]
                if not changed:
                    if not settled:
                        coverage = "page_limit"
                    elif page.get("fits") and last_position is None and at_tail:
                        coverage = "fits"
                    elif (
                        at_tail
                        and (
                            last_position == 0
                            or (
                                last_position is None
                                and observe_loading
                                and abs(page.get("offset", 99)) <= 1
                            )
                        )
                        and (not wheel or loaded_older)
                    ):
                        coverage = "stationary"
                    else:
                        coverage = "no_scroll" if last_position is None else "no_progress"
                    continue
                if not earlier:
                    if bridge:
                        parts.append(seen)
                        seen, skipped_page, bridge = skipped_page, [], False
                        loaded_older = False
                    coverage = "no_scroll"
                    continue
                if not seen:
                    seen = earlier
                    continue
                seam = live_overlap(page, seen)
                if cursor is not None:
                    start = checkpoint_start(
                        baseline, earlier, key=message_key, compatible=compatible
                    )
                    if start is not None and start + len(earlier) <= cursor and not seam:
                        # Both page boundaries are unique in the same segment.
                        # Retain the verified interval and never invent a missing row.
                        seen = baseline[start:cursor] + seen
                        cursor = start
                        coverage = "page_limit"
                        continue
                    cursor = (
                        start
                        if (
                            start is not None
                            and start <= cursor
                            and seam
                            and cursor - start == len(earlier) - seam
                        )
                        else None
                    )
                if not seam or (bridge and seam == len(earlier)):
                    coverage = "gap"
                    if wheel and not bridge and recovery_attempts < 3 and index + 1 < budget:
                        # Keep the first missed page until the reverse probe has been checked.
                        bridge = True
                        skipped_page = earlier
                        cursor = None
                        recovery_attempts += 1
                        fine_until = index + 5
                        continue
                    if not wheel or (index + 1 == budget and not bridge):
                        break
                    # Alignment failure is not evidence that scrolling finished. Retain the
                    # newer segment separately, and continue from the unjoined earlier page.
                    parts.append(seen)
                    seen = skipped_page if bridge else earlier
                    bridge = False
                    skipped_page = []
                    cursor = None
                    loaded_older = False
                    fine_until = index + 4
                    continue
                bridge = False
                skipped_page = []
                for i, hints in verified_hints(seen[:seam], earlier[-seam:]):
                    seen[i] = {**seen[i], **hints}
                if seam == len(earlier):
                    coverage = "page_limit"
                    continue
                loaded_older = True
                seen = earlier[:-seam] + seen
                if reached_baseline():
                    coverage = "overlap"
                    break
                coverage = "page_limit"
        except DingError as error:
            if error.code in YIELD_ERRORS or error.code == "unsupportedLayout":
                moved = False
            if error.code in YIELD_ERRORS - {"profileChanged"}:
                checkpoint(page_count - 1)
            raise
        finally:
            if (
                moved
                and (original is not None or (wheel and first.get("fits")))
                and not self.cancel.is_set()
            ):
                try:
                    if wheel and (original is None or original >= 0.999):
                        for _ in range(max(24, min(96, page_count // 4))):
                            self.check(db, profile)
                            restored = self.helper("bottom", restoreOnly=True, **args)
                            if restored.get("fits") or restored.get("position", 0) >= 0.999:
                                break
                        else:
                            with db:
                                db.execute("UPDATE job SET reason='restore_failed'")
                    else:
                        self.helper("position", position=original, **args)
                except DingError as error:
                    if error.code in YIELD_ERRORS - {"profileChanged"}:
                        checkpoint(page_count)
                    raise
        try:
            self.check(db, profile)
        except DingError as error:
            if error.code in YIELD_ERRORS - {"profileChanged"}:
                checkpoint(page_count)
            raise
        with db:
            if bridge and skipped_page:
                parts.append(seen)
                seen = skipped_page
            if coverage == "gap" and page_count == pages:
                return self.store_history(
                    db, target, seen, parts, "page_limit", at_tail, page_count, unresolved=True
                )
            return self.store_history(db, target, seen, parts, coverage, at_tail, page_count)

    def store_history(
        self, db, target, seen, parts, coverage, at_tail, page_count, *, unresolved=False
    ):
        first, *older = [*parts, seen]
        archive_status = "gap" if older or unresolved else coverage
        added = self.record(db, target, first, archive_status, at_tail)
        added += self.save_parts(db, target, older)
        final = db.execute("SELECT coverage FROM chats WHERE id=?", (target,)).fetchone()[0]
        db.execute(
            "INSERT OR REPLACE INTO history_outcome VALUES(?,?,?,?,?)",
            (target, coverage, page_count, len(older), int(final != "gap")),
        )
        return added

    def _run(self, lease, profile, cmd):
        try:
            with self.db() as db:
                try:
                    with closing(
                        JSONLineWorker(
                            helper_path("WCGDingTalk"),
                            "--archive-session",
                            timeout=15,
                            limit=16_000_000,
                        )
                    ) as worker:
                        self._worker = worker
                        try:
                            self.sync(db, profile, cmd)
                        finally:
                            self._worker = None
                except DingError as e:
                    with db:
                        db.execute(
                            "UPDATE job SET state=?,reason=?",
                            ("stopped" if e.code == "stopped" else "partial", e.code),
                        )
                except Exception:
                    with db:
                        db.execute("UPDATE job SET state='failed',reason='helperFailed'")
        finally:
            self.page_progress = {}
            with self.guard:
                lease.close()
                self.idle_run = ""
                self.running = False

    def sync(self, db, profile, cmd):
        only_current = cmd.mode == "current" and cmd.action == "sync"
        live = self.helper(
            "catalog",
            profile=profile,
            all=not only_current,
            currentOnly=only_current,
        )
        original = live["current"]
        rows = live["rows"]
        if len({row["id"] for row in rows}) != len(rows):
            raise DingError("missingTarget")
        self.check(db, profile)
        if cmd.action == "catalog":
            self.catalog(db, profile, rows)
            with db:
                db.execute("UPDATE job SET state='complete',done=?,total=?", (len(rows), len(rows)))
            return
        if cmd.mode == "resume":
            order = dict(
                db.execute("SELECT chat,rowid FROM pending_sync WHERE profile=?", (profile,))
            )
            pending = set(order)
            rows = sorted((r for r in rows if r["id"] in pending), key=lambda r: order[r["id"]])
        if cmd.mode == "quick":
            total_rows = len(rows)
            deferred = {}
            if cmd.idle:
                # An interrupted backfill belongs to resume. Don't spend every idle
                # interval reopening the same unchanged, unverified conversation.
                deferred = dict(
                    db.execute(
                        """SELECT c.id,c.preview FROM chats c
                    JOIN pending_sync p ON p.profile=c.profile AND p.chat=c.id
                    JOIN history_outcome o ON o.chat=c.id WHERE c.profile=? AND c.preview<>'' AND c.unread=0""",
                        (profile,),
                    )
                )
            previous = dict(
                db.execute("SELECT id,last_preview FROM chats WHERE profile=?", (profile,))
            )

            def unchanged(row):
                return (
                    not row["unread"]
                    and row["preview"]
                    and (
                        previous.get(row["id"]) == row["preview"]
                        or deferred.get(row["id"]) == row["preview"]
                    )
                )

            rows, _, quick_stop = scan_prefix(lambda limit: (total_rows, rows[:limit], unchanged))
            if deferred:
                rows = [
                    row
                    for row in rows
                    if row["unread"] or deferred.get(row["id"]) != row["preview"]
                ]
        if cmd.mode == "current":
            if not original:
                raise DingError("noSelection")
            if cmd.target and cmd.target != original:
                raise DingError("selectionChanged")
            rows = [r for r in rows if r["id"] == original]
            if len(rows) != 1:
                raise DingError("missingTarget")
        self.catalog(db, profile, rows)
        with db:
            db.executemany(
                "INSERT OR IGNORE INTO pending_sync VALUES(?,?)",
                [(profile, r["id"]) for r in rows if not r["unread"]],
            )
            if cmd.mode == "full":
                db.execute("UPDATE chats SET last_preview=NULL WHERE profile=?", (profile,))
                db.execute(
                    "INSERT OR REPLACE INTO scan_history VALUES(?,?,0,?)",
                    (profile, now(), len(rows)),
                )
            elif cmd.mode == "quick":
                db.execute(
                    "UPDATE scan_history SET quick_count=quick_count+1, full_at=CASE WHEN row_count=? AND ? THEN full_at ELSE NULL END WHERE profile=?",
                    (total_rows, quick_stop != "limit_reached", profile),
                )
            db.execute("UPDATE job SET total=?", (len(rows),))
        reason = run_batch(rows, DingBatch(self, db, profile, cmd, original))
        self.check(db, profile)
        if cmd.mode == "resume" and not reason and pending.difference(r["id"] for r in rows):
            reason = "missingTarget"
        with db:
            if reason:
                db.execute("UPDATE job SET state='partial',reason=?", (reason,))
            else:
                db.execute(
                    "UPDATE job SET state=CASE WHEN failed>0 OR unread>0 OR gaps>0 OR reason<>'' THEN 'partial' ELSE 'complete' END"
                )

    def execute(self, q: DingCommand):
        try:
            if (q.idle and q.action != "sync") or (q.idleRun and q.action != "stop"):
                raise DingError("disabled")
            if q.action == "probe":
                return self.helper("probe", all=True)
            if (
                q.action == "status"
                and not (self.path().parent / "dingtalk/archive.sqlite3").exists()
            ):
                return {**self.progress(), "messages": 0, "conversations": 0}
            with self.db() as db:
                if q.action == "status":
                    return self.status(db)
                if q.action == "stop":
                    with self.guard, db:
                        if q.idleRun and not (self.running and q.idleRun == self.idle_run):
                            return {"state": "already_finished"}
                        if self.running:
                            self.cancel.set()
                        db.execute("UPDATE job SET stop=1")
                    return {"state": "stop_requested"}
                profile = self.scope(db)
                if not profile:
                    raise DingError("disabled")
                if q.action in ("search", "messages", "files", "packet"):
                    return self.query(db, profile, q)
                if q.action == "draft":
                    return self.draft(db, profile, q)
                if q.target and (q.mode != "current" or q.action != "sync"):
                    raise _error(400, "ding_missingTarget", "指定目标仅支持当前会话")
                if not q.apply:
                    return {
                        "dryRun": True,
                        "action": q.action,
                        "mode": q.mode,
                        "pages": q.pages,
                        "switchesChats": q.action == "sync" and q.mode != "current",
                        "skipsUnread": True,
                    }
                if q.confirmation != f"DING:{q.action}:{q.mode}:{q.pages}":
                    raise _error(400, "confirmation_required", "请核对操作与范围")
                with self.guard:
                    if q.idle and (
                        q.mode != "quick"
                        or q.pages != 10
                        or not self.session
                        or not secrets.compare_digest(q.appSession.encode(), self.session.encode())
                        or self.scope(db, IDLE) != profile
                    ):
                        raise DingError("disabled")
                    if self.scope(db) != profile:
                        raise DingError("profileChanged")
                    if self.running:
                        raise DingError("controlBusy")
                    lease = self.lease()
                    try:
                        with db:
                            db.execute(
                                """UPDATE job SET state='running',mode=?,total=0,done=0,skipped=0,failed=0,
                            added=0,reason='',stop=0,unread=0,unchanged=0,gaps=0""",
                                (q.mode if q.action == "sync" else "catalog",),
                            )
                        self.cancel.clear()
                        self.idle_run = "ding-idle-" + secrets.token_hex(12) if q.idle else ""
                        self.running = True
                        threading.Thread(
                            target=self._run, args=(lease, profile, q), daemon=True
                        ).start()
                    except Exception:
                        self.running = False
                        lease.close()
                        raise
                    return (
                        {"state": "running", "idleRun": self.idle_run}
                        if q.idle
                        else {"state": "running"}
                    )
        except DingError as e:
            raise _error(409, "ding_" + e.code, "钉钉操作未完成，请核对状态") from e

    @staticmethod
    def lease():
        try:
            return WeComControlLease.acquire("ding")
        except RuntimeError as e:
            raise DingError("controlBusy") from e

    def draft(self, db, profile, q):
        if (
            not re.fullmatch(TARGET, q.target)
            or not db.execute(
                "SELECT 1 FROM chats WHERE profile=? AND id=?", (profile, q.target)
            ).fetchone()
        ):
            raise DingError("missingTarget")
        with self.guard, self.lease():
            if self.scope(db, DRAFT) != profile:
                raise DingError("disabled")
            args = dict(profile=profile, target=q.target)
            self.helper("inspectDraft", **args)
            if not q.apply:
                return {"dryRun": True, "empty": True, "messageSent": False}
            if q.confirmation != "DING:draft:" + q.target or not q.text.strip():
                raise _error(400, "confirmation_required", "请确认当前钉钉草稿目标")
            return self.helper("fill", text=q.text, **args)


class DingBatch:
    def __init__(self, service, db, profile, cmd, original):
        self.service, self.db, self.profile, self.cmd = service, db, profile, cmd
        self.original = self.current = original
        self.yielded = False

    def begin(self, row):
        self.service.check(self.db, self.profile)
        last = self.db.execute(
            "SELECT last_preview FROM chats WHERE id=?", (row["id"],)
        ).fetchone()[0]
        if row["unread"] or (self.cmd.mode == "quick" and last and last == row["preview"]):
            with self.db:
                if not row["unread"]:
                    self.db.execute(
                        "DELETE FROM pending_sync WHERE profile=? AND chat=?",
                        (self.profile, row["id"]),
                    )
                self.db.execute(
                    "UPDATE job SET done=done+1,skipped=skipped+1,unread=unread+?,unchanged=unchanged+?",
                    (int(row["unread"]), int(not row["unread"])),
                )
            return False
        return True

    def capture(self, row, refresh):
        target = row["id"]
        self.service.check(self.db, self.profile)
        if refresh and getattr(self, "lost_workspace", False):
            live = self.service.helper("recover", profile=self.profile)
            if live["current"] not in (target, self.current):
                raise DingError("selectionChanged")
            self.current = live["current"]
            self.lost_workspace = False
            self.service.check(self.db, self.profile)
        if self.current != target:
            self.service.helper(
                "select", profile=self.profile, target=target, expected=self.current
            )
            self.current = target
        added = self.service.history(self.db, self.profile, target, self.cmd.pages, self.cmd.mode)
        with self.db:
            self.db.execute("UPDATE job SET done=done+1,added=added+?", (added,))
            self.db.execute(
                "DELETE FROM pending_sync WHERE profile=? AND chat=? AND EXISTS(SELECT 1 FROM chats WHERE id=? AND coverage IN ('fits','stationary','overlap'))",
                (self.profile, target, target),
            )

    def classify(self, error):
        if not isinstance(error, DingError):
            return Fault.FATAL
        if error.code == "unsupportedLayout":
            if getattr(self, "lost_workspace", False):
                self.yielded = True
                return Fault.FATAL
            self.lost_workspace = True
            return Fault.STALE
        if error.code == "missingTarget":
            return Fault.STALE
        if error.code in ("notScrollable", "unsupportedLayout"):
            return Fault.NAVIGATION
        if error.code in ("unreadTarget", "noMessages", "unsupportedChat"):
            return Fault.ITEM
        self.yielded = error.code in YIELD_ERRORS
        return Fault.FATAL

    def failed(self, row, error):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO history_outcome VALUES(?,?,?,?,?)",
                (row["id"], error.code, self.service.page_progress.get("page", 0), 0, 0),
            )
            self.db.execute(
                "UPDATE chats SET last_preview=NULL,coverage=? WHERE id=?", (error.code, row["id"])
            )
            self.db.execute(
                "UPDATE job SET done=done+1,failed=failed+1,reason=CASE WHEN reason='restore_failed' THEN reason ELSE ? END",
                (error.code,),
            )
        return True

    def interrupted(self):
        self.yielded = True
        with self.db:
            self.db.execute("UPDATE job SET state='interrupted'")

    def finish(self, row):
        self.service.page_progress = {}
        # Rotate attempted gaps behind untouched targets so resume cannot starve the queue.
        if not self.yielded and not self.service.cancel.is_set():
            with self.db:
                self.db.execute(
                    """UPDATE pending_sync SET rowid=(SELECT max(rowid)+1 FROM pending_sync)
                    WHERE profile=? AND chat=?""",
                    (self.profile, row["id"]),
                )

    def restore(self):
        if (
            not self.service.cancel.is_set()
            and not self.yielded
            and self.original
            and self.current != self.original
        ):
            try:
                self.service.helper(
                    "select", profile=self.profile, target=self.original, expected=self.current
                )
            except DingError:
                with self.db:
                    self.db.execute("UPDATE job SET reason='restore_failed' WHERE reason=''")


def register_ding(app: FastAPI, path):
    service = DingService(path)
    app.post("/api/v1/dingtalk")(service.execute)
    app.post("/api/v1/dingtalk/grant")(service.grant)
    return service
