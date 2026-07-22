"""Cross-profile lease for the single WeCom desktop control surface."""

import fcntl
import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path


CONTROL_LOCK_PATH = (
    Path(tempfile.gettempdir()) / f"wecomcatch-wecom-control-{os.getuid()}.lock"
)


class WeComControlLease:
    """An exclusive process lease shared by every local WeComCatch checkout."""

    def __init__(self, descriptor: int, path: Path):
        self.descriptor = descriptor
        self.path = path

    @classmethod
    def acquire(cls, profile: str) -> "WeComControlLease":
        flags = os.O_CREAT | os.O_RDWR
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        descriptor = os.open(CONTROL_LOCK_PATH, flags, 0o600)
        os.fchmod(descriptor, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            owner = _read_owner(descriptor)
            os.close(descriptor)
            detail = f" ({owner})" if owner else ""
            raise RuntimeError(
                "another WeComCatch instance is controlling WeCom" + detail
            ) from error
        os.set_inheritable(descriptor, True)
        lease = cls(descriptor, CONTROL_LOCK_PATH)
        lease.update_owner(os.getpid(), profile)
        return lease

    def update_owner(self, pid: int, profile: str) -> None:
        payload = {
            "pid": int(pid),
            "profile": profile,
            "acquired_at": datetime.now(timezone.utc).isoformat(),
        }
        encoded = json.dumps(payload, ensure_ascii=True).encode("utf-8")
        os.lseek(self.descriptor, 0, os.SEEK_SET)
        os.ftruncate(self.descriptor, 0)
        os.write(self.descriptor, encoded)
        os.fsync(self.descriptor)

    def close(self) -> None:
        if self.descriptor < 0:
            return
        os.close(self.descriptor)
        self.descriptor = -1

    def __enter__(self) -> "WeComControlLease":
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.close()


def update_inherited_lease_owner(descriptor: int, pid: int, profile: str) -> None:
    WeComControlLease(descriptor, CONTROL_LOCK_PATH).update_owner(pid, profile)


def _read_owner(descriptor: int) -> str:
    try:
        os.lseek(descriptor, 0, os.SEEK_SET)
        payload = json.loads(os.read(descriptor, 4096).decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ""
    profile = str(payload.get("profile") or "unknown profile")
    pid = payload.get("pid")
    return f"{profile}, pid {pid}" if pid else profile
