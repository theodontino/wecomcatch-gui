"""One local handoff. Only indexed files can be offered to the desktop."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel

from .attachment_output import TYPES
from .evidence_browser import _error
from .library import LibraryAction
from .local_files import scan_local_wecom_files


class TrayRequest(BaseModel):
    ids: list[str]
    apply: bool = False


class AttachmentTray:
    def __init__(self, library):
        self.library = library
        self.lock = threading.Lock()
        self.current = None

    def prepare(self, body: TrayRequest):
        if not 1 <= len(body.ids) <= 20:
            raise _error(400, "tray_invalid", "一次选择 1 至 20 项资料")
        raw = {}
        if any(key.startswith("file:") for key in body.ids):
            raw = {r["id"]: r for r in scan_local_wecom_files(self.library.wecom_root())["files"]}
        with self.library.db() as db:
            entries = []
            for key in body.ids:
                if key in raw:
                    from .local_file_stage import file_hash

                    file = raw[key]
                    entries.append(
                        {**file, "digest": file_hash(Path(file["path"])), "size": file["sizeBytes"]}
                    )
                else:
                    entries.append(self.library.lookup(db, key))
        seen = set()
        items = []
        size = 0
        for entry in entries:
            digest = entry["digest"]
            if digest in seen:
                continue
            seen.add(digest)
            size += entry["size"]
            if size > 256 * 1024 * 1024:
                raise _error(400, "tray_invalid", "请分批准备，每批不超过 256 MB")
            found = raw.get(entry["id"]) or self.library.action(
                LibraryAction(action="locate", id=entry["id"])
            )
            path = Path(found["path"])
            if path.suffix.lower() not in TYPES:
                raise _error(400, "tray_invalid", "请选择文档、图片、音视频或 ZIP 文件")
            items.append(
                {
                    "path": str(path),
                    "digest": digest,
                    "size": entry["size"],
                    "title": entry["title"],
                    "image": entry["category"] == "image",
                }
            )
        summary = {"count": len(items), "duplicates": len(entries) - len(items), "bytes": size}
        if body.apply:
            with self.lock:
                self.current = {"id": uuid.uuid4().hex, "items": items, **summary}
                summary["trayId"] = self.current["id"]
        return {
            **summary,
            "dryRun": not body.apply,
            "state": "prepared" if body.apply else "preview",
        }

    def read(self):
        with self.lock:
            return {"tray": self.current}


def register_tray(app: FastAPI, library):
    service = AttachmentTray(library)
    app.post("/api/v1/attachments/prepare")(service.prepare)
    app.post("/api/v1/attachments/current")(service.read)
    return service
