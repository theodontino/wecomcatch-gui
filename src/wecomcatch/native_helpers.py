"""Resolve prebuilt native Accessibility helpers for packaged WCG builds."""

from __future__ import annotations

import os
from pathlib import Path

HELPER_DIRECTORY_ENV = "WECOMCATCH_NATIVE_HELPER_DIR"
KNOWN_HELPERS = frozenset(
    {
        "axdraft",
        "axdump",
        "axnavigate",
        "axscrollmessages",
        "axvisiblemessages",
    }
)


def packaged_native_helper(name: str) -> Path | None:
    """Return a signed bundled helper, or None for source-checkout development.

    A packaged app sets ``WECOMCATCH_NATIVE_HELPER_DIR``. Once set, missing or
    non-executable helpers are a packaging error and must never fall back to a
    freshly compiled cache binary with a different TCC identity.
    """
    if name not in KNOWN_HELPERS:
        raise RuntimeError("unknown native helper")

    configured = os.environ.get(HELPER_DIRECTORY_ENV, "").strip()
    if not configured:
        return None

    root = Path(configured).expanduser()
    if not root.is_absolute():
        raise RuntimeError("packaged native helper directory must be absolute")

    resolved_root = root.resolve()
    candidate = (resolved_root / name).resolve()
    if candidate.parent != resolved_root:
        raise RuntimeError("packaged native helper path escaped its directory")
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise RuntimeError(f"packaged native helper is missing or not executable: {name}")
    return candidate
