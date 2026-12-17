"""Shared macOS handoff for explicitly chosen local and indexed files."""

from __future__ import annotations

import json
import os
import subprocess
import uuid
from pathlib import Path

from .local_file_stage import file_hash, verified_copy
from .paths import PROJECT_ROOT

TYPES = set(
    ".pdf .doc .docx .xlsx .xls .ppt .pptx .png .jpg .jpeg .heic .webp .gif .txt .md .csv .zip .mp3 .mp4 .mov".split()
)
IMAGES = set(".png .jpg .jpeg .heic .webp .gif".split())


def transfer(request, timeout=30):
    root = os.getenv("WECOMCATCH_NATIVE_HELPER_DIR")
    binary = (Path(root) if root else PROJECT_ROOT / "macos/.build/debug") / "WCGTransfer"
    if (
        not binary.is_file()
        or os.environ.get("WCG_AGENT_PREVIEW") == "1"
        or os.environ.get("WECOMCATCH_PREVIEW") == "1"
    ):
        raise ValueError("unavailable")
    env = {
        k: os.environ[k]
        for k in ("HOME", "TMPDIR", "LANG", "WECOMCATCH_TEST_ISOLATION")
        if k in os.environ
    }
    if request.get("op") == "fetch":
        env["WCG_FETCH_LEASE"] = request["lease"]
    response = subprocess.run(
        [str(binary)],
        input=json.dumps(request).encode(),
        capture_output=True,
        env=env,
        timeout=timeout,
        check=True,
    )
    data = json.loads(response.stdout)
    if not isinstance(data, dict) or "error" in data:
        raise ValueError("native action failed")
    return data


def materialize(items, mode, apply, folder):
    if not 1 <= len(items) <= 20 or mode not in {"prepare", "copy", "copy-image", "reveal"}:
        raise ValueError("invalid selection")
    unique = {}
    total = 0
    for item in items:
        path = Path(item["path"])
        if (
            not path.is_absolute()
            or path.suffix.lower() not in TYPES
            or not path.is_file()
            or path.is_symlink()
        ):
            raise ValueError("invalid file")
        size = path.stat().st_size
        if not 0 < size <= 256 * 1024 * 1024:
            raise ValueError("invalid size")
        digest = file_hash(path)
        if item.get("digest", digest) != digest:
            raise ValueError("changed")
        if digest not in unique:
            total += size
            unique[digest] = (path, item.get("title", path.name))
    if total > 256 * 1024 * 1024 or (
        mode == "copy-image" and (len(unique) != 1 or path.suffix.lower() not in IMAGES)
    ):
        raise ValueError("invalid batch")
    result = {
        "count": len(unique),
        "duplicates": len(items) - len(unique),
        "bytes": total,
        "dryRun": not apply,
        "state": "preview",
    }
    if not apply:
        return result
    dest = folder / uuid.uuid4().hex
    dest.mkdir(parents=True, mode=0o700)
    pending = []
    for i, (digest, (src, name)) in enumerate(unique.items(), 1):
        if Path(name).name != name or Path(name).suffix.lower() != src.suffix.lower():
            name = src.name
        stem = Path(name).stem[:48]
        path = dest / f"{i:02d}-{stem}{src.suffix}"
        verified_copy(src, path, digest)
        pending.append({"path": str(path), "digest": digest})
    if mode != "prepare":
        result.update(transfer({"op": mode, "items": pending}))
    else:
        result.update(state="prepared", batch=dest.name)
    return result
