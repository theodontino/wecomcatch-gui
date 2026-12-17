"""One serial JSON-lines helper per local job. Never replay a failed request."""

import json
import os
import selectors
import subprocess
import time
from pathlib import Path

from .paths import PROJECT_ROOT


def helper_path(name):
    root = os.getenv("WECOMCATCH_NATIVE_HELPER_DIR")
    return (Path(root) if root else PROJECT_ROOT / "macos/.build/debug") / name


def helper_env():
    return {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG") if k in os.environ}


class WorkerStopped(Exception):
    pass


class JSONLineWorker:
    def __init__(self, tool, *args, timeout=25, limit=1_000_000):
        self.command = [str(tool), *args]
        self.timeout = timeout
        self.limit = limit
        self.process = None

    def close(self):
        p, self.process = self.process, None
        if p is not None:
            if p.poll() is None:
                p.kill()
            p.wait()
            p.stdin.close()
            p.stdout.close()

    def request(self, value, cancel=None):
        try:
            if cancel is not None and cancel.is_set():
                raise WorkerStopped
            if self.process is None:
                self.process = subprocess.Popen(
                    self.command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    env=helper_env(),
                    bufsize=0,
                )
                os.set_blocking(self.process.stdin.fileno(), False)
            p = self.process
            payload = memoryview(json.dumps(value).encode() + b"\n")
            result = bytearray()
            deadline = time.monotonic() + self.timeout
            with selectors.DefaultSelector() as selector:
                selector.register(p.stdin, selectors.EVENT_WRITE)
                while True:
                    if cancel is not None and cancel.is_set():
                        raise WorkerStopped
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError
                    if not selector.select(min(left, 0.05) if cancel is not None else left):
                        continue
                    if payload:
                        sent = p.stdin.write(payload)
                        if sent:
                            payload = payload[sent:]
                        if not payload:
                            selector.unregister(p.stdin)
                            selector.register(p.stdout, selectors.EVENT_READ)
                        continue
                    chunk = os.read(p.stdout.fileno(), 65536)
                    if not chunk or len(result) + len(chunk) > self.limit:
                        raise ValueError("invalid helper frame")
                    result.extend(chunk)
                    if b"\n" in chunk:
                        if not result.endswith(b"\n"):
                            raise ValueError("invalid helper frame")
                        return json.loads(result)
        except BaseException:
            self.close()
            raise
