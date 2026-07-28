import json
import os
import tempfile
from copy import deepcopy

from .paths import CONFIG_PATH, EXAMPLE_CONFIG_PATH


def load_config() -> dict:
    with EXAMPLE_CONFIG_PATH.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    if CONFIG_PATH.exists():
        with CONFIG_PATH.open("r", encoding="utf-8") as handle:
            _merge(config, json.load(handle))
    # OpenClaw belongs to WCL. Ignore a historical local key instead of making
    # users edit their existing config.local.json during the WCG separation.
    config.pop("openclaw", None)
    if config.get("safety_mode") != "no_outbound_communication":
        raise RuntimeError("safety_mode must remain no_outbound_communication")
    return config


def _merge(target: dict, override: dict) -> dict:
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = deepcopy(value)
    return target


def save_conversation_filter(settings: dict) -> dict:
    """Atomically update only the GUI-managed collection policy."""
    existing = {}
    if CONFIG_PATH.exists():
        with CONFIG_PATH.open("r", encoding="utf-8") as handle:
            existing = json.load(handle)
    existing["conversation_filter"] = settings
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(
        prefix="wcc-config-", suffix=".json", dir=CONFIG_PATH.parent
    )
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(existing, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, CONFIG_PATH)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return load_config()["conversation_filter"]
