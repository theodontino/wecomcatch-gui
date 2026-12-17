"""Verified content-addressed copies of already cached files."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

_SAFE_NAME_RE = re.compile(r"[^\w.\-\u4e00-\u9fff]+")


def file_hash(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise FileNotFoundError("file unavailable")
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verified_copy(src: Path, dest: Path, digest: str) -> str:
    """Never replace an existing user-edited copy. Publish only a complete snapshot."""
    dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if dest.exists():
        if file_hash(dest) != digest:
            raise OSError("invalid cached copy")
        return "cached_stage"
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        tmp = Path(folder) / "copy"
        result = subprocess.run(["/bin/cp", "-c", str(src), str(tmp)], capture_output=True)
        if result.returncode:
            shutil.copyfile(src, tmp)
        if tmp.is_symlink() or file_hash(tmp) != digest:
            raise OSError("source changed")
        tmp.chmod(0o600)
        try:
            os.link(tmp, dest)
        except FileExistsError:
            if file_hash(dest) != digest:
                raise OSError("invalid concurrent copy") from None
    return "copy" if result.returncode else "apfs_cow"


def stage_local_file(record: dict, exports_dir: Path) -> dict:
    src = Path(record["path"])
    digest = file_hash(src)
    safe_stem = _SAFE_NAME_RE.sub("_", src.stem).strip("._")[:48] or "file"
    short_id = record["id"].split(":")[-1][:8]
    dest = exports_dir / "agent-staged" / digest / f"{safe_stem}-{short_id}{src.suffix}"
    clone_mode = verified_copy(src, dest, digest)
    return {
        "fileId": record["id"],
        "title": record["title"],
        "stagedPath": str(dest),
        "cloneMode": clone_mode,
        "sizeBytes": dest.stat().st_size,
        "zeroExtraWeComDownload": True,
    }
