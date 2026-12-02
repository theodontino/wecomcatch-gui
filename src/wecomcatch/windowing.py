import subprocess
import sys
import time

from .navigation import get_wecom_window_size, set_wecom_window_size


def bring_wecom_to_front(application_names: list[str]) -> bool:
    """Bring WeCom to the foreground and unminimize/reopen its main window on macOS."""
    if sys.platform != "darwin":
        return False
    candidates: list[str] = []
    for name in [*application_names, "企业微信", "WeCom"]:
        cleaned = str(name or "").strip()
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)
    for app_name in candidates:
        try:
            proc = subprocess.run(
                ["open", "-a", app_name],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if proc.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            continue
    return False


def _read_window_size_with_wakeup(names: list[str]) -> dict:
    try:
        return get_wecom_window_size(names)
    except Exception:
        if not bring_wecom_to_front(names):
            raise
        last_error: Exception | None = None
        for _ in range(8):
            time.sleep(0.35)
            try:
                return get_wecom_window_size(names)
            except Exception as exc:
                last_error = exc
        if last_error is not None:
            raise last_error from None
        raise


def normalize_wecom_window(config: dict):
    settings = config.get("window_normalization") or {}
    if not settings.get("enabled", False):
        return None
    names = config["application_names"]
    original = _read_window_size_with_wakeup(names)
    target = {
        "width": float(settings.get("width", 1200)),
        "height": float(settings.get("height", 800)),
    }
    changed = any(abs(float(original[key]) - target[key]) > 2.0 for key in target)
    if changed:
        try:
            try:
                result = set_wecom_window_size(target["width"], target["height"], names)
            except Exception:
                if not bring_wecom_to_front(names):
                    raise
                time.sleep(0.4)
                result = set_wecom_window_size(target["width"], target["height"], names)
            current = result["current_size"]
            if any(abs(float(current[key]) - target[key]) > 2.0 for key in target):
                raise RuntimeError("WeCom window did not reach the configured size")
        except Exception:
            try:
                set_wecom_window_size(float(original["width"]), float(original["height"]), names)
            except Exception:
                pass
            raise
    return {
        "original_size": {key: float(original[key]) for key in target},
        "target_size": target,
        "changed": changed,
        "restore_after_task": bool(settings.get("restore_after_task", True)),
    }


def restore_wecom_window(state, config: dict) -> None:
    if not state or not state["changed"] or not state["restore_after_task"]:
        return
    original = state["original_size"]
    result = set_wecom_window_size(
        original["width"], original["height"], config["application_names"]
    )
    current = result["current_size"]
    if any(abs(float(current[key]) - original[key]) > 2.0 for key in original):
        raise RuntimeError("WeCom window size restoration failed")
