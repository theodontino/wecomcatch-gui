"""Read-only system diagnostics shared by the CLI and SwiftUI Doctor."""

from __future__ import annotations

import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from . import __version__
from .accessibility import inspect
from .config import load_config
from .error_catalog import error_detail
from .paths import (
    DATABASE_PATH,
    GUI_DATABASE_PATH,
    PROJECT_ROOT,
    RUNTIME_DIR,
    STUDENT_TRACK_EXCHANGE_ROOT,
)


def _check(
    check_id: str,
    title: str,
    status: str,
    *,
    error_code: str = "",
    message: str = "",
    details: Optional[dict] = None,
) -> dict:
    result = {"id": check_id, "title": title, "status": status}
    if error_code:
        result["error"] = error_detail(error_code, message=message)
    if details:
        result["details"] = details
    return result


def _sqlite_readable(path: Path) -> bool:
    if not path.exists():
        return True
    try:
        connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            connection.execute("PRAGMA schema_version").fetchone()
        finally:
            connection.close()
    except sqlite3.Error:
        return False
    return True


def _data_check() -> dict:
    paths = (RUNTIME_DIR, DATABASE_PATH, GUI_DATABASE_PATH)
    runtime_ok = RUNTIME_DIR.exists() and os.access(RUNTIME_DIR, os.R_OK | os.W_OK)
    databases_ok = all(_sqlite_readable(path) for path in paths[1:])
    status = "pass" if runtime_ok and databases_ok else "fail"
    return _check(
        "data_directory",
        "本机数据目录",
        status,
        error_code="" if status == "pass" else "data_directory_unavailable",
        details={
            "runtimeExists": RUNTIME_DIR.exists(),
            "archiveDatabaseReadable": _sqlite_readable(DATABASE_PATH),
            "guiDatabaseReadable": _sqlite_readable(GUI_DATABASE_PATH),
        },
    )


def _exchange_check() -> dict:
    root = STUDENT_TRACK_EXCHANGE_ROOT
    if not root.exists():
        return _check(
            "exchange_protocol",
            "Student Track exchange v1",
            "warning",
            error_code="exchange_not_initialized",
            details={"rootExists": False, "contractVersion": "wcc.student-track-file.v1"},
        )
    accessible = root.is_dir() and os.access(root, os.R_OK | os.W_OK)
    packages = root / "v1" / "packages"
    receipts = root / "v1" / "receipts"
    if not accessible:
        return _check(
            "exchange_protocol",
            "Student Track exchange v1",
            "fail",
            error_code="exchange_directory_unavailable",
            details={"rootExists": True, "contractVersion": "wcc.student-track-file.v1"},
        )
    initialized = packages.is_dir() and receipts.is_dir()
    return _check(
        "exchange_protocol",
        "Student Track exchange v1",
        "pass" if initialized else "warning",
        error_code="" if initialized else "exchange_not_initialized",
        details={
            "rootExists": True,
            "packagesDirectory": packages.is_dir(),
            "receiptsDirectory": receipts.is_dir(),
            "contractVersion": "wcc.student-track-file.v1",
        },
    )


def _protocol_snapshot_check() -> dict:
    snapshot = (
        PROJECT_ROOT / "docs" / "contracts" / "student-track-wecom-draft-package-v1.schema.json"
    )
    available = snapshot.is_file()
    return _check(
        "protocol_snapshot",
        "跨仓协议快照",
        "pass" if available else "fail",
        error_code="" if available else "protocol_snapshot_unavailable",
        details={"draftPackageSnapshotAvailable": available},
    )


def run_doctor() -> dict:
    config = load_config()
    checks: list[dict] = []
    process_result = subprocess.run(
        ["pgrep", "-fl", "^/Applications/企业微信.app/Contents/MacOS/企业微信$"],
        text=True,
        capture_output=True,
    )
    processes = process_result.stdout.strip().splitlines()
    if process_result.returncode not in (0, 1):
        checks.append(
            _check(
                "wecom_process",
                "企业微信状态",
                "fail",
                error_code="wecom_not_running",
                message="无法检查企业微信进程。",
                details={"processCount": 0, "probeAvailable": False},
            )
        )
    else:
        checks.append(
            _check(
                "wecom_process",
                "企业微信状态",
                "pass" if processes else "fail",
                error_code="" if processes else "wecom_not_running",
                details={"processCount": len(processes), "probeAvailable": True},
            )
        )

    accessibility_error = ""
    matched_application = None
    trusted = False
    try:
        _, payload = inspect(
            config["application_names"],
            min(config["accessibility_max_depth"], 1),
            min(config["accessibility_max_children"], 10),
        )
        trusted = bool(payload.get("trusted"))
        matched_application = payload.get("application")
        matched = bool(matched_application)
        accessibility_error = str(payload.get("error") or "")
        error_code = (
            ""
            if trusted and matched
            else (
                "accessibility_permission_required" if not trusted else "accessibility_unavailable"
            )
        )
        checks.append(
            _check(
                "accessibility",
                "macOS 辅助功能",
                "pass" if not error_code else "fail",
                error_code=error_code,
                message=accessibility_error,
                details={"trusted": trusted, "matchedApplication": matched},
            )
        )
    except RuntimeError as error:
        accessibility_error = str(error)
        checks.append(
            _check(
                "accessibility",
                "macOS 辅助功能",
                "fail",
                error_code="accessibility_unavailable",
                details={"trusted": False, "matchedApplication": False},
            )
        )

    checks.extend(
        [
            _check(
                "backend",
                "WCG 本机后端",
                "pass",
                details={
                    "service": "wecomcatch-gui",
                    "apiVersion": "v1",
                    "appVersion": __version__,
                    "loopbackOnly": True,
                    "safetyMode": "no_outbound_communication",
                },
            ),
            _data_check(),
            _exchange_check(),
            _protocol_snapshot_check(),
        ]
    )
    if any(item["status"] == "fail" for item in checks):
        overall = "blocked"
    elif any(item["status"] == "warning" for item in checks):
        overall = "attention"
    else:
        overall = "healthy"
    report = {
        "overallStatus": overall,
        "observedAt": datetime.now(timezone.utc).isoformat(),
        "checks": checks,
        "environment": {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "clangAvailable": bool(shutil.which("clang")),
            "osascriptAvailable": bool(shutil.which("osascript")),
            "screencaptureAvailable": bool(shutil.which("screencapture")),
        },
    }
    # Preserve the established CLI JSON keys while the GUI consumes the
    # structured report above. Values remain diagnostic metadata only.
    report.update(
        {
            "platform": platform.platform(),
            "python": sys.version.split()[0],
            "clang": shutil.which("clang"),
            "osascript": shutil.which("osascript"),
            "screencapture": shutil.which("screencapture"),
            "wecom_processes": processes,
            "accessibility_trusted": trusted,
            "matched_application": matched_application,
            "accessibility_error": accessibility_error or None,
        }
    )
    if process_result.returncode not in (0, 1):
        report["process_probe_error"] = process_result.stderr.strip() or (
            f"pgrep failed with exit code {process_result.returncode}"
        )
    return report
