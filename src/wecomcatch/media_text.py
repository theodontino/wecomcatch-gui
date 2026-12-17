"""Small, bounded local text extractors. Never fetch external resources."""

from __future__ import annotations

import base64
import re
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from .native_worker import JSONLineWorker, helper_path

_MAX_CHARS = 100_000
_PARTS = {
    ".docx": r"word/document.xml",
    ".pptx": r"ppt/slides/slide\d+\.xml",
    ".xlsx": r"xl/(?:sharedStrings|worksheets/sheet\d+)\.xml",
}


def office(path: Path):
    text = []
    remaining = 8_000_000
    with zipfile.ZipFile(path) as z:
        for part in z.infolist():
            if not re.fullmatch(_PARTS[path.suffix.lower()], part.filename):
                continue
            remaining -= part.file_size
            if remaining < 0:
                return "\n".join(text)[:_MAX_CHARS], None, "partial"
            raw = z.read(part)
            if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
                raise ValueError
            for el in ElementTree.fromstring(raw).iter():
                if el.tag.split("}")[-1] in ("p", "si", "row"):
                    text.append(
                        "".join(n.text or "" for n in el.iter() if n.tag.split("}")[-1] == "t")
                    )
    value = "\n".join(text)
    return value[:_MAX_CHARS], None, "text" if 0 < len(value) <= _MAX_CHARS else "partial"


class MediaWorker(JSONLineWorker):
    """Reuse Vision across one serial scan. Restart after a timeout or crash."""

    def __init__(self):
        super().__init__(helper_path("WCGMedia"))

    def read(self, path):
        return self.request(str(path))


def extract(path: Path, category: str, worker: MediaWorker):
    ext = path.suffix.lower()
    try:
        if ext in (".txt", ".csv", ".md"):
            with path.open(encoding="utf-8-sig", errors="replace") as source:
                value = source.read(_MAX_CHARS + 1)
            return value[:_MAX_CHARS], None, "partial" if len(value) > _MAX_CHARS else "text"
        if ext not in _PARTS and ext != ".pdf" and category != "image":
            return "", None, "metadata"
        if path.stat().st_size > 64 * 1024 * 1024:
            return "", None, "metadata"
        if ext in _PARTS:
            return office(path)
        result = worker.read(path)
        feature = (
            base64.b64decode(result["feature"], validate=True) if result.get("feature") else None
        )
        if feature and len(feature) != 768 * 4:
            raise ValueError
        return result["text"][:_MAX_CHARS], feature, "partial" if result["partial"] else "text"
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        RuntimeError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
    ):
        return "", None, "failed"
