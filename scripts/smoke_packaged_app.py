#!/usr/bin/env python3
"""Run an isolated API-only smoke test against a packaged WCG backend."""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import signal
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

HELPERS = ("axdump", "axnavigate", "axscrollmessages", "axvisiblemessages", "axdraft")


def _available_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _get(port: int, path: str) -> tuple[int, Optional[dict]]:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=2) as response:
            body = response.read()
            return response.status, json.loads(body) if body else None
    except urllib.error.HTTPError as error:
        body = error.read()
        return error.code, json.loads(body) if body else None


def smoke(app: Path, expected_version: str = "") -> None:
    app = app.resolve()
    resources = app / "Contents" / "Resources"
    helpers = app / "Contents" / "Library" / "Helpers"
    info_plist = app / "Contents" / "Info.plist"
    backend = resources / "Backend" / "WCGBackend"
    try:
        with info_plist.open("rb") as handle:
            packaged_version = str(plistlib.load(handle).get("WCGFullVersion") or "")
    except (OSError, ValueError, TypeError) as error:
        raise RuntimeError("packaged app version metadata is unavailable") from error
    if not packaged_version:
        raise RuntimeError("packaged app version metadata is unavailable")
    if expected_version and packaged_version != expected_version:
        raise RuntimeError("packaged app version does not match the release candidate")
    if not backend.is_file() or not os.access(backend, os.X_OK):
        raise RuntimeError("packaged backend is missing or not executable")
    for helper in HELPERS:
        path = helpers / helper
        if not path.is_file() or not os.access(path, os.X_OK):
            raise RuntimeError(f"packaged helper is missing or not executable: {helper}")
    port = _available_port()

    with tempfile.TemporaryDirectory(prefix="wcg-release-smoke-", dir="/private/tmp") as directory:
        root = Path(directory)
        environment = {
            **os.environ,
            "WECOMCATCH_PROJECT_ROOT": str(resources),
            "WECOMCATCH_RUNTIME_DIR": str(root / "runtime"),
            "WECOMCATCH_BUILD_DIR": str(root / "build"),
            "WECOMCATCH_GUI_DATABASE_PATH": str(root / "runtime" / "gui.sqlite3"),
            "WECOMCATCH_CONFIG_PATH": str(root / "config.local.json"),
            "WECOMCATCH_ST_EXCHANGE_ROOT": str(root / "exchange"),
            "WECOMCATCH_NATIVE_HELPER_DIR": str(helpers),
            "WECOMCATCH_API_PORT": str(port),
        }
        initialized = subprocess.run(
            [str(backend), "-m", "wecomcatch.cli", "init"],
            env=environment,
            text=True,
            capture_output=True,
            timeout=30,
        )
        if initialized.returncode != 0:
            raise RuntimeError("packaged backend could not initialize an isolated runtime")
        process = subprocess.Popen(
            [str(backend)],
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            deadline = time.monotonic() + 20
            while True:
                if process.poll() is not None:
                    raise RuntimeError("packaged backend exited before becoming healthy")
                try:
                    status, identity = _get(port, "/api/v1/runtime/identity")
                    if status == 200:
                        break
                except (OSError, ValueError):
                    pass
                if time.monotonic() >= deadline:
                    raise RuntimeError("packaged backend did not become healthy")
                time.sleep(0.2)

            if identity is None or identity.get("service") != "wecomcatch-gui":
                raise RuntimeError("packaged backend identity is incompatible")
            if identity.get("appVersion") != packaged_version:
                raise RuntimeError("packaged backend version does not match the release candidate")
            root_status, _ = _get(port, "/")
            if root_status != 404:
                raise RuntimeError("packaged backend unexpectedly serves a root web page")
            overview_status, overview = _get(port, "/api/v1/overview")
            if overview_status != 200 or overview is None:
                raise RuntimeError("packaged backend overview is unavailable")
            if overview.get("safetyMode") != "no_outbound_communication":
                raise RuntimeError("packaged backend safety mode is not no-send")
        finally:
            if process.poll() is None:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired as error:
                    raise RuntimeError("packaged backend did not stop after SIGTERM") from error


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("app", type=Path)
    parser.add_argument("--expected-version", default="")
    args = parser.parse_args()
    smoke(args.app, args.expected_version)
    print(f"release-check: packaged API-only smoke passed: {args.app}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
