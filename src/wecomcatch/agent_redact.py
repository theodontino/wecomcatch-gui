"""Local-only outbound redaction and reversible code mapping for wcg-agent."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from .paths import RUNTIME_DIR

_STUDENT_CODE_RE = re.compile(r"(?<![A-Za-z0-9])(?:SZS|UH)\d{4,}(?!\d)")
_ID_CARD_RE = re.compile(r"(?<!\d)\d{17}[\dXx](?![A-Za-z0-9])")
_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_ROLE_SUFFIX_RE = re.compile(r"(妈妈|爸爸|家长|本人|老师|母亲|父亲|✅)+$")
_TITLE_NOISE_RE = re.compile(r"(?:[-_\s]*(?:SZS|UH)\d+|[✅]+|\s+I(?=-|$))")


def redaction_map_path() -> Path:
    configured = os.environ.get("WECOMCATCH_REDACTION_MAP_PATH", "").strip()
    if configured:
        return Path(configured).expanduser()
    return RUNTIME_DIR / "agent-redaction-map.json"


def redaction_enabled_by_env() -> bool:
    return os.environ.get("WCG_AGENT_REDACT", "").strip().lower() in {"1", "true", "yes", "on"}


def _load_ledger() -> dict:
    path = redaction_map_path()
    if not path.exists():
        return {"nextIndex": 1, "conversations": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("conversations"), dict):
            return data
    except (OSError, ValueError):
        pass
    return {"nextIndex": 1, "conversations": {}}


def _save_ledger(ledger: dict) -> None:
    path = redaction_map_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)


def _extract_person_parts(title: str) -> tuple[str, str]:
    clean = _TITLE_NOISE_RE.sub("", title or "").strip(" -_")
    match = _ROLE_SUFFIX_RE.search(clean)
    role = match.group(0).replace("✅", "") if match else ""
    stem = _ROLE_SUFFIX_RE.sub("", clean).strip(" -_")
    # Avoid replacing generic group/system titles as personal names.
    if (
        not stem
        or len(stem) > 5
        or any(
            word in stem
            for word in ("群", "班", "学校", "工作室", "通知", "工作台", "高一", "高二", "高三")
        )
    ):
        return "", role
    return stem, role


def _register_entries(ledger: dict, pairs: list[tuple[str, str]]) -> bool:
    changed = False
    convs = ledger.setdefault("conversations", {})
    next_idx = int(ledger.get("nextIndex") or 1)
    for cid, title in pairs:
        if not cid:
            continue
        existing = convs.get(cid)
        stem, role = _extract_person_parts(title)
        if existing:
            if title and existing.get("title") != title:
                existing["title"] = title
                existing["student"] = stem
                existing["role"] = role
                changed = True
            continue
        code = f"C{next_idx:03d}"
        next_idx += 1
        convs[cid] = {"code": code, "title": title, "student": stem, "role": role}
        changed = True
    ledger["nextIndex"] = next_idx
    return changed


def redact_text(text: str, entry: dict | None = None) -> str:
    if not text:
        return text
    masked = _STUDENT_CODE_RE.sub("[学号]", text)
    masked = _ID_CARD_RE.sub("[身份证号]", masked)
    masked = _MOBILE_RE.sub("[手机号]", masked)
    masked = _EMAIL_RE.sub("[邮箱]", masked)
    if entry:
        code = entry.get("code", "")
        student = entry.get("student") or ""
        role = entry.get("role") or ""
        if student and role:
            masked = masked.replace(student + role, f"家长#{code}")
        if student:
            masked = masked.replace(student, f"学生#{code}")
            if len(student) >= 3:
                masked = masked.replace(student[1:], f"学生#{code}")
    return masked


def _redact_title(entry: dict | None, fallback: str) -> str:
    if not entry:
        return redact_text(fallback)
    code = entry["code"]
    if entry.get("student"):
        return f"家长#{code}" if entry.get("role") else f"会话#{code}"
    return redact_text(fallback)


def _redact_message(msg: dict, entry: dict | None, ledger: dict | None = None) -> dict:
    from .agent_redact_vault import redact_text_global

    copied = dict(msg)
    if isinstance(copied.get("content"), str):
        copied["content"] = redact_text_global(copied["content"], ledger, entry)
    if isinstance(copied.get("sender"), str) and copied["sender"]:
        copied["sender"] = f"成员#{entry['code']}" if entry else "[成员]"
    return copied


def redact_payload(command: str, data: dict, conversation_id: str = "") -> dict:
    from .agent_redact_vault import redact_text_global

    ledger = _load_ledger()
    convs = ledger.setdefault("conversations", {})
    pairs: list[tuple[str, str]] = []
    if command == "search":
        for item in data.get("items") or []:
            conv = item.get("conversation") or {}
            pairs.append((conv.get("id", ""), conv.get("title") or ""))
    elif command == "messages" and "conversations" in data:
        for conv in data["conversations"]:
            pairs.append((conv.get("conversationId", ""), conv.get("title") or ""))
    elif command == "packet":
        pairs.append((data.get("conversationId", conversation_id), data.get("title") or ""))
    elif command in {"files", "file"}:
        items = data.get("items") or ([data] if command == "file" else [])
        for item in items:
            for match in item.get("chatMatches") or []:
                pairs.append(
                    (match.get("conversationId", ""), match.get("conversationTitle") or "")
                )
    elif command == "conversation-files":
        conv = data.get("conversation") or {}
        pairs.append((conv.get("id", conversation_id), conv.get("title") or ""))
    elif command == "draft-package":
        preview = data.get("preview") if isinstance(data.get("preview"), dict) else {}
        for item in preview.get("items") or []:
            if isinstance(item, dict) and item.get("conversationId"):
                pairs.append(
                    (
                        str(item.get("conversationId") or ""),
                        str(item.get("conversationTitle") or item.get("studentName") or ""),
                    )
                )
    elif command in {"review-list", "review"}:
        items = data.get("items") if command == "review-list" else [data]
        for item in items or []:
            if isinstance(item, dict) and item.get("conversationId"):
                pairs.append(
                    (
                        str(item.get("conversationId") or ""),
                        str(item.get("conversationTitle") or ""),
                    )
                )
    if _register_entries(ledger, pairs):
        _save_ledger(ledger)

    out = dict(data)
    if command == "search":
        new_items = []
        for item in data.get("items") or []:
            if not isinstance(item, dict) or not isinstance(item.get("conversation"), dict):
                new_items.append(item)
                continue
            c = dict(item["conversation"])
            entry = convs.get(c.get("id", ""))
            c["title"] = _redact_title(entry, c.get("title") or "")
            if isinstance(c.get("subtitle"), str):
                c["subtitle"] = redact_text_global(c["subtitle"], ledger, entry)
            new_items.append({**item, "conversation": c})
        out["items"] = new_items
    elif command == "messages":
        if "conversations" in data:
            out["conversations"] = [
                {
                    **c,
                    "title": _redact_title(
                        convs.get(c.get("conversationId", "")), c.get("title") or ""
                    ),
                    "items": [
                        _redact_message(m, convs.get(c.get("conversationId", "")), ledger)
                        for m in c.get("items") or []
                    ],
                }
                for c in data["conversations"]
            ]
        else:
            entry = convs.get(conversation_id)
            out["items"] = [_redact_message(m, entry, ledger) for m in data.get("items") or []]
    elif command == "packet":
        entry = convs.get(data.get("conversationId", conversation_id))
        out["title"] = _redact_title(entry, data.get("title") or "")
        out["selectedContext"] = [
            _redact_message(m, entry, ledger) for m in data.get("selectedContext") or []
        ]
        if isinstance(out.get("markdown"), str):
            out["markdown"] = redact_text_global(out["markdown"], ledger, entry)
    elif command in {"files", "file"}:

        def _mask_matches(matches: list[dict]) -> list[dict]:
            masked = []
            for m in matches:
                entry = convs.get(m.get("conversationId", ""))
                mc = dict(m)
                if mc.get("conversationTitle"):
                    mc["conversationTitle"] = _redact_title(entry, mc["conversationTitle"])
                if isinstance(mc.get("content"), str):
                    mc["content"] = redact_text_global(mc["content"], ledger, entry)
                masked.append(mc)
            return masked

        if command == "file":
            out["chatMatches"] = _mask_matches(data.get("chatMatches") or [])
        else:
            out["items"] = [
                {**it, "chatMatches": _mask_matches(it.get("chatMatches") or [])}
                for it in data.get("items") or []
            ]
    elif command == "conversation-files":
        conv = dict(data.get("conversation") or {})
        entry = convs.get(conv.get("id", conversation_id))
        conv["title"] = _redact_title(entry, conv.get("title") or "")
        out["conversation"] = conv
        masked_items = []
        for it in data.get("items") or []:
            msg = dict(it.get("message") or {})
            if isinstance(msg.get("content"), str):
                msg["content"] = redact_text_global(msg["content"], ledger, entry)
            if isinstance(msg.get("sender"), str) and msg["sender"]:
                msg["sender"] = f"成员#{entry['code']}" if entry else "[成员]"
            masked_items.append({**it, "message": msg})
        out["items"] = masked_items
    elif command == "draft-package" and isinstance(data.get("preview"), dict):
        preview = dict(data["preview"])
        masked_preview = []
        for it in preview.get("items") or []:
            if not isinstance(it, dict):
                continue
            item_copy = dict(it)
            entry = convs.get(str(item_copy.get("conversationId") or ""))
            if isinstance(item_copy.get("conversationTitle"), str):
                item_copy["conversationTitle"] = _redact_title(
                    entry, item_copy["conversationTitle"]
                )
            if isinstance(item_copy.get("studentName"), str):
                item_copy["studentName"] = redact_text_global(
                    item_copy["studentName"], ledger, entry
                )
            if isinstance(item_copy.get("text"), str):
                item_copy["text"] = redact_text_global(item_copy["text"], ledger, entry)
            masked_preview.append(item_copy)
        preview["items"] = masked_preview
        out["preview"] = preview
    elif command in {"review-list", "review"}:

        def _mask_review(item: dict) -> dict:
            rc = dict(item)
            entry = convs.get(str(rc.get("conversationId") or ""))
            if isinstance(rc.get("conversationTitle"), str):
                rc["conversationTitle"] = _redact_title(entry, rc["conversationTitle"])
            for field in ("summary", "excerpt", "reason", "studentName"):
                if isinstance(rc.get(field), str):
                    rc[field] = redact_text_global(rc[field], ledger, entry)
            return rc

        if command == "review-list":
            out["items"] = [
                _mask_review(it) for it in data.get("items") or [] if isinstance(it, dict)
            ]
        else:
            out = _mask_review(out)
    return out


def restore_draft_text(text: str, conversation_id: str) -> str:
    """Restore local pseudonyms back to real names in memory before filling a WeCom draft."""
    if not text or not conversation_id:
        return text
    entry = _load_ledger().get("conversations", {}).get(conversation_id)
    if not entry:
        return text
    code = entry.get("code", "")
    student = entry.get("student") or ""
    role = entry.get("role") or ""
    restored = text
    if student:
        salutation = f"{student}{role}" if role else student
        restored = restored.replace(f"家长#{code}", salutation)
        restored = restored.replace(f"学生#{code}", student)
        restored = restored.replace(f"会话#{code}", entry.get("title") or salutation)
    return restored
