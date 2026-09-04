import json
import subprocess
from pathlib import Path

from .native_helpers import packaged_native_helper
from .paths import BUILD_DIR, PROJECT_ROOT, ensure_layout

SOURCE = PROJECT_ROOT / "native" / "AXNavigate.m"
BINARY = BUILD_DIR / "axnavigate"
SCROLL_SOURCE = PROJECT_ROOT / "native" / "AXScrollMessages.m"
SCROLL_BINARY = BUILD_DIR / "axscrollmessages"
VISIBLE_SOURCE = PROJECT_ROOT / "native" / "AXVisibleMessages.m"
VISIBLE_BINARY = BUILD_DIR / "axvisiblemessages"
CONVERSATION_SELECT_TIMEOUT_SECONDS = 10
CONVERSATION_SCAN_TIMEOUT_SECONDS = 60


def build_navigation_tool() -> Path:
    packaged = packaged_native_helper("axnavigate")
    if packaged is not None:
        return packaged

    ensure_layout()
    needs_build = not BINARY.exists() or SOURCE.stat().st_mtime > BINARY.stat().st_mtime
    if needs_build:
        result = subprocess.run(
            [
                "clang",
                "-fobjc-arc",
                "-fmodules",
                "-fmodules-cache-path=" + str(BUILD_DIR / "module-cache"),
                "-framework",
                "Foundation",
                "-framework",
                "AppKit",
                "-framework",
                "ApplicationServices",
                str(SOURCE),
                "-o",
                str(BINARY),
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError(
                f"Failed to build guarded navigation helper:\n{result.stderr.strip()}"
            )
    return BINARY


def select_existing_conversation(
    row_index: int,
    application_names: list,
    expected_title: str = None,
    expected_subtitle: str = None,
) -> dict:
    if row_index < 0:
        raise RuntimeError("conversation row must be non-negative")
    binary = build_navigation_tool()
    arguments = [str(binary), "--activate", "--conversation-row", str(row_index)]
    if expected_title:
        arguments.extend(["--expected-title", expected_title])
    if expected_subtitle:
        arguments.extend(["--expected-subtitle", expected_subtitle])
    arguments.extend(application_names)
    try:
        result = subprocess.run(
            arguments,
            text=True,
            capture_output=True,
            timeout=CONVERSATION_SELECT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("conversation selection timed out") from error
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(payload.get("error") or result.stderr.strip() or "navigation failed")
    return payload


def scroll_conversation_list(value: float, application_names: list) -> dict:
    if not 0 <= value <= 1:
        raise RuntimeError("conversation scroll value must be within 0..1")
    binary = build_navigation_tool()
    result = subprocess.run(
        [str(binary), "--scroll-conversations", str(value), *application_names],
        text=True,
        capture_output=True,
    )
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "conversation scrolling failed"
        )
    return payload


def get_conversation_scroll(application_names: list) -> float:
    binary = build_navigation_tool()
    result = subprocess.run(
        [str(binary), "--get-conversation-scroll", *application_names],
        text=True,
        capture_output=True,
    )
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "reading conversation scroll failed"
        )
    return float(payload["value"])


def read_conversation_rows(
    application_names: list,
    scroll_value: float = None,
    visible_only: bool = False,
    max_rows: int = None,
) -> dict:
    if scroll_value is not None and not 0 <= scroll_value <= 1:
        raise RuntimeError("conversation scroll value must be within 0..1")
    if scroll_value is not None and not visible_only:
        raise RuntimeError("scroll-and-read requires visible_only=True")
    if max_rows is not None and not 1 <= int(max_rows) <= 250:
        raise RuntimeError("conversation row limit must be within 1..250")
    binary = build_navigation_tool()
    arguments = [
        str(binary),
        "--list-visible-conversations" if visible_only else "--list-conversations",
    ]
    if scroll_value is not None:
        arguments.extend(["--scroll-conversations", str(scroll_value)])
    if max_rows is not None:
        arguments.extend(["--max-conversation-rows", str(int(max_rows))])
    arguments.extend(application_names)
    result = subprocess.run(
        arguments,
        text=True,
        capture_output=True,
    )
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "conversation list read failed"
        )
    return payload


def scan_conversation_rows(
    application_names: list,
    settle_seconds: float = 0.08,
    overlap_rows: int = 2,
    max_rows: int = None,
) -> dict:
    settle_seconds = float(settle_seconds)
    overlap_rows = int(overlap_rows)
    if not 0.05 <= settle_seconds <= 0.5:
        raise RuntimeError("conversation scan settle time must be within 0.05..0.5 seconds")
    if not 1 <= overlap_rows <= 10:
        raise RuntimeError("conversation scan overlap must be within 1..10 rows")
    if max_rows is not None and not 1 <= int(max_rows) <= 250:
        raise RuntimeError("conversation scan row limit must be within 1..250")
    binary = build_navigation_tool()
    arguments = [
        str(binary),
        "--scan-conversations",
        "--scan-settle-ms",
        str(round(settle_seconds * 1000)),
        "--scan-overlap-rows",
        str(overlap_rows),
    ]
    if max_rows is not None:
        arguments.extend(["--max-conversation-rows", str(int(max_rows))])
    arguments.extend(application_names)
    try:
        result = subprocess.run(
            arguments,
            text=True,
            capture_output=True,
            timeout=CONVERSATION_SCAN_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("conversation scan timed out") from error
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "conversation scan failed"
        )
    return payload


def get_wecom_window_size(application_names: list) -> dict:
    binary = build_navigation_tool()
    result = subprocess.run(
        [str(binary), "--get-window-size", *application_names],
        text=True,
        capture_output=True,
    )
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "reading window size failed"
        )
    return payload["current_size"]


def set_wecom_window_size(width: float, height: float, application_names: list) -> dict:
    if width < 700 or height < 500:
        raise RuntimeError("window size is below the safe minimum")
    binary = build_navigation_tool()
    result = subprocess.run(
        [str(binary), "--set-window-size", str(width), str(height), *application_names],
        text=True,
        capture_output=True,
    )
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "setting window size failed"
        )
    return payload


def scroll_message_history(value: float, application_names: list) -> dict:
    if not 0 <= value <= 1:
        raise RuntimeError("scroll value must be within 0..1")
    binary = _build_native(SCROLL_SOURCE, SCROLL_BINARY, "message scroll")
    result = subprocess.run(
        [str(binary), "--value", str(value), *application_names],
        text=True,
        capture_output=True,
    )
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "message scrolling failed"
        )
    return payload


def get_message_scroll(application_names: list) -> float:
    binary = _build_native(SCROLL_SOURCE, SCROLL_BINARY, "message scroll")
    result = subprocess.run(
        [str(binary), "--get", *application_names], text=True, capture_output=True
    )
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(payload.get("error") or result.stderr.strip() or "reading scroll failed")
    return float(payload["value"])


def read_visible_messages(application_names: list) -> dict:
    binary = _build_native(VISIBLE_SOURCE, VISIBLE_BINARY, "visible message")
    result = subprocess.run([str(binary), *application_names], text=True, capture_output=True)
    payload = json.loads(result.stdout or "{}")
    if result.returncode != 0 or not payload.get("ok"):
        raise RuntimeError(
            payload.get("error") or result.stderr.strip() or "visible message read failed"
        )
    return payload


def _build_native(source: Path, binary: Path, label: str) -> Path:
    packaged = packaged_native_helper(binary.name)
    if packaged is not None:
        return packaged

    ensure_layout()
    needs_build = not binary.exists() or source.stat().st_mtime > binary.stat().st_mtime
    if needs_build:
        result = subprocess.run(
            [
                "clang",
                "-fobjc-arc",
                "-fmodules",
                "-fmodules-cache-path=" + str(BUILD_DIR / "module-cache"),
                "-framework",
                "Foundation",
                "-framework",
                "AppKit",
                "-framework",
                "ApplicationServices",
                str(source),
                "-o",
                str(binary),
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to build guarded {label} helper:\n{result.stderr.strip()}")
    return binary
