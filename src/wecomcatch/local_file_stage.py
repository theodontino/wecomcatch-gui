"""Zero-space APFS clone staging for agent-requested local WeCom files."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

_SAFE_NAME_RE = re.compile(r"[^\w.\-\u4e00-\u9fff]+")


def stage_local_file(record: dict, exports_dir: Path) -> dict:
    """Clone one already-cached local WeCom file into a readable directory without touching WeCom."""
    src = Path(record["path"])
    if not src.exists() or not src.is_file():
        raise FileNotFoundError(str(src))
    staged_dir = exports_dir / "agent-staged"
    staged_dir.mkdir(parents=True, exist_ok=True)
    safe_stem = _SAFE_NAME_RE.sub("_", src.stem).strip("._") or "file"
    short_id = record["id"].split(":")[-1][:8]
    ext = record.get("extension") or src.suffix or ""
    dest = staged_dir / f"{safe_stem}-{short_id}{ext}"

    clone_mode = "apfs_cow"
    if not dest.exists():
        result = subprocess.run(
            ["/bin/cp", "-c", str(src), str(dest)],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            shutil.copy2(src, dest)
            clone_mode = "copy"
    else:
        clone_mode = "cached_stage"

    return {
        "fileId": record["id"],
        "title": record["title"],
        "stagedPath": str(dest),
        "cloneMode": clone_mode,
        "sizeBytes": int(record.get("sizeBytes") or dest.stat().st_size),
        "zeroExtraWeComDownload": True,
    }
