import json
from copy import deepcopy

from .paths import CONFIG_PATH, EXAMPLE_CONFIG_PATH


def load_config() -> dict:
    with EXAMPLE_CONFIG_PATH.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    if CONFIG_PATH.exists():
        with CONFIG_PATH.open("r", encoding="utf-8") as handle:
            _merge(config, json.load(handle))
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
