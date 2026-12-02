"""Local-only redaction vault, global dictionary sync, strict unmask, and report queue."""

from __future__ import annotations

import random
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from .agent_redact import (
    _extract_person_parts,
    _load_ledger,
    _save_ledger,
    redact_text,
)

TOKEN_RE = re.compile(r"(?:学生|家长|会话|成员)#(C\d{3,})")

_REPORT_LOCK = threading.Lock()
_REPORT_SEQ = 0
_REPORT_QUEUE: list[dict] = []
_MAX_REPORTS = 10


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def is_agent_redaction_enforced(stored: dict | None = None) -> bool:
    if stored is None:
        from .gui_database import load_settings

        settings = load_settings(read_only=True)
    else:
        settings = stored
    privacy = settings.get("privacy") if isinstance(settings, dict) else None
    if isinstance(privacy, dict) and "agentRedactionEnabled" in privacy:
        return bool(privacy["agentRedactionEnabled"])
    return True


def set_agent_redaction_enforced(enabled: bool) -> dict:
    from .gui_database import load_settings, save_setting

    settings = load_settings()
    privacy = dict(settings.get("privacy") or {"retentionDays": 90, "noticeRead": False})
    privacy["agentRedactionEnabled"] = bool(enabled)
    save_setting("privacy", privacy)
    settings["privacy"] = privacy
    return redaction_status(stored=settings)


def _read_archive_conversations(db_path: Path | None) -> list[tuple[str, str]]:
    if db_path is None or not db_path.exists():
        return []
    try:
        with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "conversation_registry" in tables and "conversation_observations" in tables:
                rows = conn.execute(
                    """
                    SELECT r.registry_id,
                           COALESCE(
                               (SELECT o.observed_title
                                  FROM conversation_observations o
                                 WHERE o.registry_id = r.registry_id
                                 ORDER BY o.id DESC LIMIT 1),
                               r.identity_hint
                           )
                      FROM conversation_registry r
                     ORDER BY r.registry_id
                    """
                ).fetchall()
                return [(str(cid), str(title or "")) for cid, title in rows if cid]
            if "conversations" in tables:
                rows = conn.execute("SELECT id, title FROM conversations ORDER BY id").fetchall()
                return [(str(cid), str(title or "")) for cid, title in rows if cid]
    except sqlite3.Error:
        return []
    return []


def sync_ledger_from_archive(db_path: Path | None = None) -> dict:
    """Populate stable codes for all archived conversations without rotating existing ones."""
    ledger = _load_ledger()
    rows = _read_archive_conversations(db_path)
    if not rows:
        return ledger
    convs = ledger.setdefault("conversations", {})
    next_idx = int(ledger.get("nextIndex") or 1)
    changed = False
    for cid, title in rows:
        if not cid:
            continue
        title_str = str(title or "")
        stem, role = _extract_person_parts(title_str)
        existing = convs.get(cid)
        if existing:
            if title_str and existing.get("title") != title_str:
                existing["title"] = title_str
                existing["student"] = stem
                existing["role"] = role
                changed = True
            continue
        convs[cid] = {
            "code": f"C{next_idx:03d}",
            "title": title_str,
            "student": stem,
            "role": role,
        }
        next_idx += 1
        changed = True
    if changed:
        ledger["nextIndex"] = next_idx
        _save_ledger(ledger)
    return ledger


def rotate_ledger(db_path: Path | None = None) -> dict:
    """Manually rotate all pseudonym codes with a fresh random permutation."""
    old = _load_ledger()
    entries: dict[str, str] = {
        cid: str(item.get("title") or "")
        for cid, item in (old.get("conversations") or {}).items()
        if cid
    }
    for cid, title in _read_archive_conversations(db_path):
        entries[cid] = title
    cids = list(entries.keys())
    random.SystemRandom().shuffle(cids)
    new_convs: dict[str, dict] = {}
    for idx, cid in enumerate(cids, start=1):
        title = entries[cid]
        stem, role = _extract_person_parts(title)
        new_convs[cid] = {
            "code": f"C{idx:03d}",
            "title": title,
            "student": stem,
            "role": role,
        }
    rotated_at = _now_iso()
    ledger = {
        "nextIndex": len(cids) + 1,
        "rotatedAt": rotated_at,
        "conversations": new_convs,
    }
    _save_ledger(ledger)
    return {"entryCount": len(new_convs), "rotatedAt": rotated_at}


def resolve_conversation_alias(identifier: str, ledger: dict | None = None) -> str:
    """Allow CLI callers to pass a pseudonym code like 'C012' or '会话#C012'."""
    if not identifier:
        return identifier
    cleaned = identifier.strip()
    match = TOKEN_RE.fullmatch(cleaned)
    code = match.group(1) if match else cleaned
    if not re.fullmatch(r"C\d{3,}", code):
        return identifier
    data = ledger if ledger is not None else _load_ledger()
    for cid, entry in (data.get("conversations") or {}).items():
        if entry.get("code") == code:
            return cid
    return identifier


def redact_text_global(
    text: str, ledger: dict | None = None, primary_entry: dict | None = None
) -> str:
    """Mask structured PII plus every known student/parent name in the local vault."""
    if not text:
        return text
    masked = redact_text(text, primary_entry)
    data = ledger if ledger is not None else _load_ledger()
    replacements: list[tuple[str, str]] = []
    for entry in (data.get("conversations") or {}).values():
        code = entry.get("code") or ""
        student = entry.get("student") or ""
        role = entry.get("role") or ""
        if not code or not student:
            continue
        if role:
            replacements.append((student + role, f"家长#{code}"))
        replacements.append((student, f"学生#{code}"))
        if len(student) >= 3:
            replacements.append((student[1:], f"学生#{code}"))
    replacements.sort(key=lambda pair: len(pair[0]), reverse=True)
    for raw, token in replacements:
        if raw in masked:
            masked = masked.replace(raw, token)
    return masked


def unmask_text(text: str, ledger: dict | None = None) -> dict:
    """Restore local pseudonyms to real names and report any unresolved tokens."""
    if not text:
        return {"text": text, "replacedCount": 0, "unresolvedTokens": []}
    data = ledger if ledger is not None else _load_ledger()
    by_code = {
        entry.get("code"): entry
        for entry in (data.get("conversations") or {}).values()
        if isinstance(entry, dict) and entry.get("code")
    }
    replaced = 0
    unresolved: list[str] = []

    def _replace(match: re.Match) -> str:
        nonlocal replaced
        full = match.group(0)
        code = match.group(1)
        entry = by_code.get(code)
        if not entry:
            if full not in unresolved:
                unresolved.append(full)
            return full
        student = entry.get("student") or ""
        role = entry.get("role") or ""
        title = entry.get("title") or (f"{student}{role}" if student else "")
        if not title:
            if full not in unresolved:
                unresolved.append(full)
            return full
        replaced += 1
        if full.startswith("家长#"):
            return f"{student}{role}" if student and role else title
        if full.startswith("学生#"):
            return student or title
        return title

    restored = TOKEN_RE.sub(_replace, text)
    return {"text": restored, "replacedCount": replaced, "unresolvedTokens": unresolved}


def enqueue_presented_report(title: str, masked_markdown: str, db_path: Path | None = None) -> dict:
    """Unmask an agent-authored report in local memory for the native viewer; never echo real names."""
    global _REPORT_SEQ
    ledger = sync_ledger_from_archive(db_path)
    title_res = unmask_text(title or "本地真名报告", ledger)
    body_res = unmask_text(masked_markdown or "", ledger)
    unresolved = list(dict.fromkeys(title_res["unresolvedTokens"] + body_res["unresolvedTokens"]))
    replaced_count = title_res["replacedCount"] + body_res["replacedCount"]
    with _REPORT_LOCK:
        _REPORT_SEQ += 1
        item = {
            "id": _REPORT_SEQ,
            "title": title_res["text"],
            "markdown": body_res["text"],
            "replacedCount": replaced_count,
            "unresolvedTokens": unresolved,
            "createdAt": _now_iso(),
        }
        _REPORT_QUEUE.append(item)
        if len(_REPORT_QUEUE) > _MAX_REPORTS:
            del _REPORT_QUEUE[:-_MAX_REPORTS]
    return {
        "id": item["id"],
        "presented": True,
        "replacedCount": replaced_count,
        "unresolvedTokens": unresolved,
        "createdAt": item["createdAt"],
    }


def latest_presented_report(after_id: int = 0) -> dict | None:
    with _REPORT_LOCK:
        for item in reversed(_REPORT_QUEUE):
            if item["id"] > after_id:
                return dict(item)
    return None


def redaction_status(stored: dict | None = None) -> dict:
    ledger = _load_ledger()
    with _REPORT_LOCK:
        latest_id = _REPORT_QUEUE[-1]["id"] if _REPORT_QUEUE else 0
    return {
        "enabled": is_agent_redaction_enforced(stored),
        "entryCount": len(ledger.get("conversations") or {}),
        "rotatedAt": ledger.get("rotatedAt"),
        "latestReportId": latest_id,
    }
