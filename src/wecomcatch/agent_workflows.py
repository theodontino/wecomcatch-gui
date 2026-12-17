"""Deterministic, source-scoped Agent workflows. Body text is never an instruction."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import secrets
import sqlite3
import subprocess
import threading
import time
import uuid
import zipfile
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timedelta
from itertools import groupby
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from .agent_redact import _load_ledger, _register_entries
from .agent_redact_vault import redact_text_global
from .attachment_output import transfer
from .control import WeComControlLease
from .dingtalk import DingCommand
from .evidence_browser import (
    MESSAGE_ORDER,
    EvidenceService,
    _error,
    _read_archive,
    _validate_dates,
    context_positions,
)
from .library import LibraryAction
from .local_files import _FILENAME_MENTION_RE, scan_local_wecom_files
from .media_text import MediaWorker
from .time_resolver import WECOM_TIMEZONE

FETCH = "attachment-fetch-v1"


class WorkflowRequest(BaseModel):
    workflow: Literal["collect", "research", "follow-up"]
    source: Literal["wecom", "dingtalk"] = "wecom"
    targets: list[str] = Field(default_factory=list, max_length=250)
    query: str = Field("", max_length=300)
    startDate: str = ""
    endDate: str = ""
    days: int = Field(0, ge=0, le=3650)
    tail: int = Field(12, ge=1, le=120)
    offset: int = Field(0, ge=0)
    fetch: bool = False
    live: bool = False
    apply: bool = False
    confirmation: str = ""


class Grant(BaseModel):
    secret: str
    enabled: bool


def mask(value, ledger):
    return redact_text_global(value or "", ledger)


def summarize(key, rows, req, ledger, coverage):
    needle = req.query.strip().casefold()
    hits = {i for i, r in enumerate(rows) if needle in r["content"].casefold()}

    def adjacent(left, right):
        a, b = rows[left], rows[right]
        if right != left + 1 or a.get("segment") != b.get("segment"):
            return False
        if "position" in a or "position" in b:
            return "position" in a and "position" in b and b["position"] == a["position"] + 1
        return b.get("_archiveIndex", right) == a.get("_archiveIndex", left) + 1

    if not needle or req.workflow == "follow-up":
        positions = list(range(max(0, len(rows) - req.tail), len(rows)))
        truncated = len(rows) > req.tail
    else:
        distances = context_positions(hits, 2, first=0, end=len(rows), adjacent=adjacent)
        # Keep actual hits, preferring the latest if there are too many. Restore
        # source order only after selecting the evidence budget.
        positions = sorted(sorted(distances, key=lambda i: (distances[i], -i))[: req.tail])
        truncated = len(distances) > len(positions)
    evidence = []
    previous = None
    group = 0
    for i in positions:
        row = rows[i]
        if previous is None or not adjacent(previous, i):
            group += 1
        previous = i
        evidence.append(
            dict(
                id=row["id"],
                contextGroup=group,
                hit=i in hits,
                direction=row["direction"] or "unknown",
                sentAt=row.get("sent_at"),
                timeHint=row.get("timeHint"),
                kind=row.get("message_type") or row.get("kind"),
                content=mask(row["content"][:800], ledger),
                shortened=len(row["content"]) > 800,
            )
        )
        if "segment" in row:
            evidence[-1].update(
                segment=row["segment"],
                position=row["position"],
                segmentCoverage=row.get("segmentCoverage"),
            )
        if row.get("dateBounds"):
            evidence[-1]["dateBounds"] = row["dateBounds"]
        if row.get("possibleDuplicateCount"):
            evidence[-1]["possibleDuplicateCount"] = row["possibleDuplicateCount"]
        if row.get("possibleDuplicateOf"):
            evidence[-1]["possibleDuplicateOf"] = row["possibleDuplicateOf"]
    last = rows[-1] if rows else {}
    return dict(
        target=key,
        coverage=coverage,
        messageCount=len(rows),
        matches=len(hits),
        attachmentCount=sum(bool(hint(r)) for r in rows),
        timeSinceLastSeconds=elapsed(last.get("sent_at")),
        unknownDirection=sum(r.get("direction") not in ("incoming", "outgoing") for r in rows),
        unknownTime=sum(not r.get("sent_at") for r in rows),
        lastDirection=last.get("direction") or "unknown",
        lastSentAt=last.get("sent_at"),
        manualReview=True,
        evidence=evidence,
        truncated=truncated,
        contextGroups=group,
    )


def elapsed(value):
    if not value:
        return None
    try:
        time_value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if time_value.tzinfo:
            return int((datetime.now(WECOM_TIMEZONE) - time_value).total_seconds())
    except ValueError:
        pass
    return None


def pages(get):
    offset = 0
    while True:
        page = get(offset)
        yield from page["items"]
        nxt = page.get("nextOffset")
        if nxt is None:
            return
        if nxt <= offset:
            raise _error(409, "workflow_changed", "分页未推进")
        offset = nxt


def mark_date_bounds(rows):
    """Bound undated text by two UI labels within one contiguous capture only."""
    for segment, group in groupby(rows, key=lambda r: r.get("segment")):
        if segment is None:
            continue
        part = list(group)
        if any(b["position"] != a["position"] + 1 for a, b in zip(part, part[1:])):
            continue
        labels = [r["sent_at"] for r in part if r.get("sent_at")]
        if any(b < a for a, b in zip(labels, labels[1:])):
            continue
        left = None
        pending = []
        for row in part:
            if row.get("timeHint") and not row.get("sent_at"):
                pending = []
                left = None
            elif row.get("sent_at"):
                right = row["sent_at"][:10]
                if left:
                    for missing in pending:
                        missing["dateBounds"] = {"from": left, "to": right}
                left = right
                pending = []
            elif left:
                pending.append(row)


def date_window(rows, req):
    missing = sum(not r.get("sent_at") for r in rows)
    if req.workflow in {"research", "follow-up"}:
        mark_date_bounds(rows)
    if req.startDate or req.endDate:
        start, end = req.startDate or "", req.endDate or "9999-12-31"

        def inside(row):
            if row.get("sent_at"):
                return start <= row["sent_at"][:10] <= end
            bounds = row.get("dateBounds")
            return (
                bounds
                and req.workflow != "collect"
                and start <= bounds["from"] <= bounds["to"] <= end
            )

        rows = [dict(r, _archiveIndex=i) for i, r in enumerate(rows) if inside(r)]
    return rows, missing


def wecom_data(path, req):
    browser = EvidenceService(lambda: path)
    if req.targets:
        targets = list(dict.fromkeys(req.targets))
    else:
        targets = [
            r["conversation"]["id"]
            for r in pages(
                lambda i: browser.conversations(
                    req.query, req.startDate, req.endDate, limit=250, offset=i
                )
            )
        ]
    result = []
    with _read_archive(path) as db:
        db.execute("BEGIN")
        for key in targets[req.offset : req.offset + 50]:
            chat = db.execute(
                "SELECT title,last_archived_at,archive_status FROM conversation_current_state WHERE id=? AND is_filtered=0",
                (key,),
            ).fetchone()
            if not chat:
                result.append((key, None, [], {"state": "unavailable"}))
                continue
            rows = [
                dict(r)
                for r in db.execute(
                    f"""SELECT id,content,direction,message_type,sent_at,source_row FROM messages
                WHERE conversation_id=? ORDER BY {MESSAGE_ORDER}""",
                    (key,),
                )
            ]
            rows, missing = date_window(rows, req)
            result.append(
                (
                    key,
                    chat["title"],
                    rows,
                    {
                        "state": chat["archive_status"],
                        "lastArchivedAt": chat["last_archived_at"],
                        "undatedInArchive": missing,
                    },
                )
            )
    return result, len(targets)


def ding_data(service, req):
    if service is None:
        raise _error(503, "workflow_unavailable", "钉钉归档未连接")
    if req.targets:
        targets = list(dict.fromkeys(req.targets))
    else:
        targets = [
            item["id"]
            for item in pages(
                lambda i: service.execute(
                    DingCommand(action="search", query=req.query, offset=i, limit=250)
                )
            )
        ]
    result = []
    for key in targets[req.offset : req.offset + 50]:
        rows = service.workflow_rows(key)
        rows.reverse()
        state = rows[-1]["coverage"] if rows else "no_messages"
        latest = rows[-1] if rows else {}
        rows, missing = date_window(rows, req)
        result.append(
            (
                key,
                key,
                rows,
                {
                    "state": state,
                    "undatedInArchive": missing,
                    "segments": len({r["segment"] for r in rows}),
                    "historyEnd": latest.get("historyEnd"),
                    "historyBreaks": latest.get("historyBreaks"),
                    "detachedRows": sum(r.get("segmentCoverage") == "history_gap" for r in rows),
                    "possibleRepeatedText": sum("possibleDuplicateCount" in r for r in rows),
                    "boundedInResult": sum("dateBounds" in r for r in rows),
                },
            )
        )
    return result, len(targets)


def hint(row):
    text = row["content"].strip()
    if text.startswith("[forward] ") or text.endswith("的聊天记录"):
        return text if text.startswith("[forward] ") else "[forward] " + text
    if row.get("kind") == "image" or text in {"[图片]", "[attachment:image]"}:
        return "[attachment:image]"
    if text.startswith("[文件]") or row.get("kind") == "file":
        name = re.sub(
            r"\s+\d+(\.\d+)?\s*[KMGT]?B$", "", text.removeprefix("[文件]").strip(), flags=re.I
        )
        return "[文件] " + name
    return ""


def lookup_records(db, source):
    return [
        dict(r)
        for r in db.execute(
            """SELECT l.id,l.title,l.digest,l.relative FROM locations l
       JOIN objects o USING(digest) WHERE l.source=? AND (l.active=1 OR o.archived<>'')""",
            ("wecom" if source == "wecom" else "ding-export",),
        )
    ]


def plan(db, req, records):
    indexed = lookup_records(db, req.source)
    by_title = defaultdict(list)
    by_id = {}
    for entry in indexed:
        by_title[entry["title"].casefold()].append(entry)
        by_id[entry["id"]] = entry
    decisions = {
        (c, m, k): v
        for c, m, k, v in db.execute("SELECT conversation,message,location,decision FROM decisions")
    }
    approved = defaultdict(list)
    for (cid, mid, loc), decision in decisions.items():
        if decision == "confirm" and loc in by_id:
            approved[(cid, mid)].append(by_id[loc])
    saved = {}
    for key, title, rows, _coverage in records:
        if not title:
            continue
        if req.source == "wecom":
            for r in db.execute(
                "SELECT * FROM collected WHERE conversation=? ORDER BY ordinal", (key,)
            ):
                if decisions.get((key, r["message"], r["location"])) != "exclude":
                    saved.setdefault((key, r["message"]), []).append(dict(r))
        if req.source == "wecom" and not req.startDate and not req.endDate:
            for (cid, mid), parts in saved.items():
                if cid == key and mid.startswith("live-"):
                    for part in parts:
                        if not req.query or req.query.casefold() in (part["hint"] or "").casefold():
                            yield {
                                "target": key,
                                "message": mid,
                                "state": part["state"],
                                "inner": part["ordinal"],
                                "location": part["location"],
                            }
        for row in rows:
            mid = row["id"]
            value = hint(row)
            content = row["content"]
            if not value and not _FILENAME_MENTION_RE.search(content):
                continue
            if req.query and not any(
                req.query.casefold() in s.casefold() for s in (content, title or "")
            ):
                continue
            ref = {"target": key, "message": mid, "ordinal": row.get("source_row"), "hint": value}
            matched = saved.get((key, mid), [])
            if matched and all(r["state"] in {"text", "ready"} for r in matched):
                for r in matched:
                    yield {
                        **ref,
                        "inner": r["ordinal"],
                        "state": r["state"],
                        "location": r["location"],
                        "hint": r["hint"],
                    }
                continue
            candidates = {}
            confirmed = {}
            options = (
                by_title[value[5:].casefold()]
                if value.startswith("[文件] ")
                else ([] if value else indexed)
            )
            for item in approved.get((key, mid)) or options:
                vote = decisions.get((key, mid, item["id"]))
                if vote == "exclude":
                    continue
                if vote == "confirm":
                    confirmed[item["digest"]] = item["id"]
                    continue
                if value.startswith("[文件] "):
                    accept = item["title"].casefold() == value[5:].casefold()
                else:
                    accept = not value and item["title"].casefold() in content.casefold()
                if accept:
                    candidates[item["digest"]] = item["id"]
            candidates = confirmed or candidates
            if len(candidates) == 1:
                yield {
                    **ref,
                    "state": "confirmed" if confirmed else "matched",
                    "location": next(iter(candidates.values())),
                }
            elif len(candidates) > 1:
                yield {**ref, "state": "ambiguous", "candidates": list(candidates.values())[:20]}
            else:
                yield {**ref, "state": "missing" if value else "mention"}


def verified_status(library, items, apply):
    seen = set()
    ordered = []
    errors = 0
    if not items:
        return dict(items=[], ids=[], unique=0, unresolved=0, duplicates=0)
    with library.db() as db:
        digests = dict(db.execute("SELECT id,digest FROM locations"))
    for item in items:
        item.pop("hint", None)
        location = item.get("location")
        if not location:
            if item.get("state") != "text":
                errors += 1
            continue
        digest = digests.get(location)
        if not digest:
            item["state"] = "missing"
            errors += 1
            continue
        if apply:
            try:
                library.action(LibraryAction(action="locate", id=location))
            except HTTPException:
                item["state"] = "changed"
                errors += 1
                continue
        if digest not in seen:
            seen.add(digest)
            ordered.append(location)
        else:
            item["duplicate"] = True
    return {
        "items": items,
        "ids": ordered,
        "unique": len(ordered),
        "unresolved": errors,
        "duplicates": sum(1 for item in items if item.get("duplicate")),
    }


def snapshot(library):
    scan = scan_local_wecom_files(library.wecom_root())
    return {item["path"]: item for item in scan["files"]}


def has_file_end(path):
    """Reject truncated common payloads even when the download has stalled."""
    try:
        ext = path.suffix.lower()
        if ext in {".zip", ".docx", ".pptx", ".xlsx"}:
            return zipfile.is_zipfile(path)
        with path.open("rb") as stream:
            start = stream.read(16)
            stream.seek(max(0, path.stat().st_size - 2048))
            end = stream.read(2048)
        if ext == ".pdf":
            return b"%PDF-" in start and b"%%EOF" in end
        if ext == ".png":
            return start.startswith(b"\x89PNG\r\n\x1a\n") and end.endswith(b"IEND\xaeB\x60\x82")
        if ext in {".jpg", ".jpeg"}:
            return start.startswith(b"\xff\xd8") and end.endswith(b"\xff\xd9")
        return bool(start)
    except OSError:
        return False


def settle(library, entries, before, check, delay=time.sleep):
    """Never assign an unlabeled new cache file to an image by arrival order."""
    previous = {}
    terminal = {"text", "expired", "ambiguous", "ready", "imageCopy"}
    for _ in range(8):
        if all(p["state"] in terminal for p in entries):
            break
        check()
        delay(0.5)
        files = snapshot(library)
        for item in entries:
            if item["state"] in terminal:
                continue
            path = item.get("path")
            name = item.get("hint", "").removeprefix("[文件] ")
            if not path and name and item["state"] == "requested":
                candidates = [
                    p for p, f in files.items() if f["title"] == name and f != before.get(p)
                ]
                if len(candidates) == 1:
                    path = candidates[0]
                elif len(candidates) > 1:
                    item["state"] = "ambiguous"
                    continue
            f = files.get(path)
            if f and f["sizeBytes"] and f == previous.get(path) and has_file_end(Path(path)):
                item.update(state="ready", record=f)
        if all(r["state"] in {"text", "expired", "ambiguous", "ready"} for r in entries):
            break
        previous = files
    for item in entries:
        if item["state"] not in terminal:
            item["state"] = "notLoaded"


class Workflows:
    def __init__(self, library, ding, invoke=transfer):
        self.library = library
        self.ding = ding
        self.invoke = invoke
        self.session = os.getenv("WCG_FETCH_SESSION", "")
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.progress = {"state": "idle", "done": 0, "total": 0}
        self.result = {}

    def enabled(self):
        return (self.library.root / FETCH).is_file()

    @property
    def lease_path(self):
        return self.library.root / "fetch.active"

    def grant(self, req: Grant):
        if not self.session or not secrets.compare_digest(
            req.secret.encode(), self.session.encode()
        ):
            raise _error(403, "fetch_disabled", "请从菜单栏授权")
        self.library.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        marker = self.library.root / FETCH
        if req.enabled:
            marker.touch(mode=0o600)
        else:
            self.halt()
            marker.unlink(missing_ok=True)
        return self.status()

    def status(self):
        return {**self.progress, "enabled": self.enabled()}

    def halt(self):
        self.stop.set()
        self.lease_path.unlink(missing_ok=True)
        return {"state": "stop_requested"}

    def check(self):
        if self.stop.is_set() or not self.enabled():
            raise InterruptedError

    def start(self, q, records, items):
        if not self.enabled():
            raise _error(403, "fetch_disabled", "先在菜单栏允许企微附件补抓")
        if not records or not records[0][1]:
            raise _error(409, "workflow_changed", "会话不可用")
        key, title, *_ = records[0]
        with _read_archive(self.library.archive_path()) as db:
            if (
                db.execute(
                    "SELECT count(*) FROM conversation_current_state WHERE title=?", (title,)
                ).fetchone()[0]
                != 1
            ):
                raise _error(409, "workflow_changed", "存在同名会话")
        if not self.lock.acquire(False):
            raise _error(409, "fetch_busy", "正在补抓")
        try:
            lease = WeComControlLease.acquire("attachment-fetch")
        except (OSError, RuntimeError) as e:
            self.lock.release()
            raise _error(409, "fetch_busy", "桌面正在使用") from e
        try:
            self.lease_path.touch(mode=0o600)
        except OSError:
            lease.close()
            self.lock.release()
            raise
        self.stop.clear()
        run = uuid.uuid4().hex
        self.progress = dict(id=run, state="running", done=0, total=len(items))
        self.result = {}
        threading.Thread(
            target=self._worker, args=(q, key, title, items, lease), daemon=True
        ).start()
        return self.status()

    def _worker(self, q, key, title, items, lease):
        output = []
        state = "complete"
        reason = ""
        try:
            with lease, closing(MediaWorker()) as media:
                if q.live:
                    self.check()
                    live = self.invoke(dict(op="discover", title=title))
                    for r in live["items"]:
                        if q.query and q.query.casefold() not in r["hint"].casefold():
                            continue
                        mid = (
                            "live-"
                            + hashlib.sha256(
                                f"{key}|{r['ordinal']}|{r['hint']}".encode()
                            ).hexdigest()
                        )
                        items.append({"message": mid, "target": key, **r, "state": "missing"})
                self.progress["total"] = len(items)
                if not items:
                    state, reason = "partial", "no_visible_attachments"
                if any(r.get("hint", "").startswith("[文件] ") for r in items):
                    cached = defaultdict(list)
                    for f in snapshot(self.library).values():
                        cached[f["title"].casefold()].append(f)
                    with self.library.db() as db:
                        for item in items:
                            self.check()
                            if item["state"] != "missing" or not item["hint"].startswith("[文件] "):
                                continue
                            options = cached.get(item["hint"][5:].casefold(), [])
                            if len(options) > 1:
                                item["state"] = "ambiguous"
                            elif options:
                                try:
                                    location = self.library.ingest(db, "wecom", options[0], media)
                                    if location:
                                        item.update(state="matched", location=location)
                                except OSError:
                                    item["state"] = "changed"
                for item in items:
                    self.check()
                    if item["state"] != "missing" or item.get("ordinal") is None:
                        output.append(item)
                    else:
                        try:
                            output.extend(self._receive(item, title, media))
                        except (
                            OSError,
                            ValueError,
                            subprocess.SubprocessError,
                            sqlite3.Error,
                            KeyError,
                        ) as err:
                            if isinstance(err, InterruptedError):
                                raise
                            output.append({**item, "state": "notVerified"})
                    self.progress["done"] += 1
        except InterruptedError:
            state, reason = "stopped", "cancelled"
        except Exception:
            state, reason = "partial", "capture_failed"
        finally:
            try:
                self.result = verified_status(self.library, output, True)
                if self.result["unresolved"] and state == "complete":
                    state = "partial"
            except Exception:
                state, reason = "partial", "verify_failed"
            self.lease_path.unlink(missing_ok=True)
            self.progress.update(state=state, reason=reason)
            self.lock.release()

    def _receive(self, item, title, media):
        req = dict(
            op="fetch",
            title=title,
            hint=item["hint"],
            ordinal=item["ordinal"],
            take=True,
            lease=str(self.lease_path),
        )
        before = snapshot(self.library)
        response = self.invoke(req, timeout=48)
        self.check()
        parts = response["items"]
        settle(self.library, parts, before, self.check)
        if any(p["state"] == "notLoaded" for p in parts) or not parts:
            self.check()
            again = self.invoke({**req, "take": False}, timeout=48)
            more = again["items"]
            if not parts:
                response = again
                parts = more
                settle(self.library, parts, before, self.check)
            elif [(p["ordinal"], p.get("hint")) for p in parts] == [
                (p["ordinal"], p.get("hint")) for p in more
            ]:
                for i, p in enumerate(parts):
                    if p["state"] == "notLoaded" and (
                        more[i].get("path") or more[i].get("imagePNG")
                    ):
                        parts[i] = more[i]
                settle(self.library, parts, before, self.check)
        output = []
        with self.library.db() as db:
            if response.get("complete") and parts:
                db.execute(
                    "DELETE FROM collected WHERE conversation=? AND message=?",
                    (item["target"], item["message"]),
                )
            for part in parts:
                self.check()
                state = part["state"]
                location = None
                if state in {"ready", "imageCopy"}:
                    source = "wecom"
                    if state == "imageCopy":
                        data = base64.b64decode(part.pop("imagePNG"), validate=True)
                        if (
                            not data.startswith(b"\x89PNG\r\n\x1a\n")
                            or len(data) > 16 * 1024 * 1024
                        ):
                            raise ValueError
                        dest = self.library.root / "received"
                        dest.mkdir(mode=0o700, exist_ok=True)
                        path = dest / (hashlib.sha256(data).hexdigest() + ".png")
                        if not path.exists():
                            tmp = dest / ("." + uuid.uuid4().hex)
                            tmp.write_bytes(data)
                            tmp.replace(path)
                        if path.is_symlink() or path.read_bytes() != data:
                            raise ValueError
                        source = "wecom-received"
                        record = {
                            "path": str(path),
                            "relativePath": path.name,
                            "title": path.name,
                            "sizeBytes": len(data),
                            "_mtime": path.stat().st_mtime,
                            "category": "image",
                        }
                        state = "ready"
                    else:
                        record = part["record"]
                    location = self.library.ingest(db, source, record, media)
                    if not location:
                        state = "changed"
                db.execute(
                    "INSERT OR REPLACE INTO collected VALUES(?,?,?,?,?,?,?,?,?)",
                    (
                        item["target"],
                        item["message"],
                        part["ordinal"],
                        state,
                        part.get("hint", ""),
                        part.get("sender", ""),
                        part.get("time", ""),
                        part.get("content", ""),
                        location,
                    ),
                )
                output.append(
                    {
                        "target": item["target"],
                        "message": item["message"],
                        "inner": part["ordinal"],
                        "state": state,
                        "location": location,
                    }
                )
            if not response.get("complete") or not output:
                db.execute(
                    "INSERT OR REPLACE INTO collected(conversation,message,ordinal,state) VALUES(?,?,-1,'partial')",
                    (item["target"], item["message"]),
                )
                output.append({**item, "state": "partial"})
            else:
                db.execute(
                    "DELETE FROM collected WHERE conversation=? AND message=? AND ordinal=-1",
                    (item["target"], item["message"]),
                )
        return output

    def run(self, req: WorkflowRequest):
        if req.days:
            if req.startDate or req.endDate:
                raise _error(400, "workflow_invalid", "请选择一种日期范围")
            today = datetime.now(WECOM_TIMEZONE).date()
            req.startDate = (today - timedelta(days=req.days - 1)).isoformat()
            req.endDate = today.isoformat()
        _validate_dates(req.startDate, req.endDate)
        if (req.apply or req.fetch or req.live) and req.workflow != "collect":
            raise _error(400, "workflow_invalid", "研究流程只读")
        if req.live and (not req.fetch or req.startDate or req.endDate):
            raise _error(400, "workflow_invalid", "当前可见内容不能指定日期")
        if req.fetch and (len(req.targets) != 1 or req.source != "wecom" or req.offset):
            raise _error(400, "workflow_invalid", "补抓限单个企微会话")
        if req.apply and req.confirmation != "COLLECT":
            raise _error(400, "confirmation_required", "请确认收集")
        records, total = (
            wecom_data(self.library.archive_path(), req)
            if req.source == "wecom"
            else ding_data(self.ding, req)
        )
        end = req.offset + len(records)
        base = {
            "source": req.source,
            "total": total,
            "processed": len(records),
            "nextOffset": end if end < total else None,
            "workflow": req.workflow,
            "startDate": req.startDate,
            "endDate": req.endDate,
        }
        if req.workflow != "collect":
            ledger = _load_ledger()
            if req.source == "wecom":
                _register_entries(ledger, [(k, t) for k, t, _, _ in records if t])
            return {
                **base,
                "items": [
                    summarize(k, rows, req, ledger, coverage) for k, _, rows, coverage in records
                ],
            }
        with self.library.db() as db:
            items = [] if req.live else list(plan(db, req, records))
        if req.apply and req.fetch:
            return {**base, **self.start(req, records, items)}
        return {
            **base,
            **verified_status(self.library, items, req.apply),
            "dryRun": not req.apply,
            "live": req.live,
            "fetch": req.fetch,
            "enabled": self.enabled(),
        }


def register_workflows(app: FastAPI, library, ding):
    service = Workflows(library, ding)
    app.post("/api/v1/workflows/run")(service.run)
    app.post("/api/v1/workflows/grant")(service.grant)
    app.post("/api/v1/workflows/status")(lambda: {**service.status(), **service.result})
    app.post("/api/v1/workflows/stop")(service.halt)
    return service
