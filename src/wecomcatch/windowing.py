from .navigation import get_wecom_window_size, set_wecom_window_size


def normalize_wecom_window(config: dict):
    settings = config.get("window_normalization") or {}
    if not settings.get("enabled", False):
        return None
    names = config["application_names"]
    original = get_wecom_window_size(names)
    target = {
        "width": float(settings.get("width", 1200)),
        "height": float(settings.get("height", 800)),
    }
    changed = any(abs(float(original[key]) - target[key]) > 2.0 for key in target)
    if changed:
        try:
            result = set_wecom_window_size(target["width"], target["height"], names)
            current = result["current_size"]
            if any(abs(float(current[key]) - target[key]) > 2.0 for key in target):
                raise RuntimeError("WeCom window did not reach the configured size")
        except Exception:
            try:
                set_wecom_window_size(
                    float(original["width"]), float(original["height"]), names
                )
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
