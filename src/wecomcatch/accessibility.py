import hashlib
import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

from .native_helpers import packaged_native_helper
from .paths import BUILD_DIR, DIAGNOSTICS_DIR, PROJECT_ROOT, ensure_layout

NATIVE_SOURCE = PROJECT_ROOT / "native" / "AXDump.m"
NATIVE_BINARY = BUILD_DIR / "axdump"


def build_native_tool() -> Path:
    packaged = packaged_native_helper("axdump")
    if packaged is not None:
        return packaged

    ensure_layout()
    needs_build = (
        not NATIVE_BINARY.exists() or NATIVE_SOURCE.stat().st_mtime > NATIVE_BINARY.stat().st_mtime
    )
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
                str(NATIVE_SOURCE),
                "-o",
                str(NATIVE_BINARY),
            ],
            text=True,
            capture_output=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"Failed to build Accessibility helper:\n{result.stderr.strip()}")
    return NATIVE_BINARY


def inspect(
    application_names: list,
    max_depth: int,
    max_children: int,
    visible_messages_only: bool = False,
    current_conversation_only: bool = False,
) -> tuple[Path, dict]:
    binary = build_native_tool()
    ensure_layout()
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    output_path = DIAGNOSTICS_DIR / f"ax-tree-{timestamp}.json"
    arguments = [str(binary), "--max-depth", str(max_depth), "--max-children", str(max_children)]
    if visible_messages_only:
        arguments.append("--visible-message-rows-only")
    if current_conversation_only:
        arguments.append("--current-conversation-only")
    arguments.extend(application_names)
    result = subprocess.run(
        arguments,
        text=True,
        capture_output=True,
    )
    if not result.stdout.strip():
        raise RuntimeError(result.stderr.strip() or "Accessibility helper returned no data")
    payload = json.loads(result.stdout)
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
    return output_path, payload


def inspect_conversations(
    application_names: list,
    scroll_value: float = None,
    visible_only: bool = False,
    max_rows: int = None,
) -> tuple[Path, dict]:
    from .navigation import read_conversation_rows

    ensure_layout()
    payload = read_conversation_rows(
        application_names,
        scroll_value=scroll_value,
        visible_only=visible_only,
        max_rows=max_rows,
    )
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output_path = DIAGNOSTICS_DIR / f"conversation-list-{timestamp}.json"
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
    return output_path, payload


def inspect_conversation_scan(
    application_names: list,
    settle_seconds: float = 0.08,
    overlap_rows: int = 2,
    max_rows: int = None,
) -> tuple[Path, dict]:
    from .navigation import scan_conversation_rows

    ensure_layout()
    payload = scan_conversation_rows(
        application_names,
        settle_seconds=settle_seconds,
        overlap_rows=overlap_rows,
        max_rows=max_rows,
    )
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    output_path = DIAGNOSTICS_DIR / f"conversation-scan-{timestamp}.json"
    with output_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))
    return output_path, payload


def conversation_candidates(payload: dict) -> list:
    table = _find_conversation_table(payload.get("tree"))
    if table is None:
        return []

    rows = []
    for row_index, row in enumerate(table.get("children", [])):
        if row.get("role") != "AXRow" or not _is_conversation_row(row):
            continue
        rows.append(
            {
                "row_index": row_index,
                "selected": bool(row.get("selected")),
                "position": row.get("position"),
                "size": row.get("size"),
                "fields": _row_text_fields(row),
            }
        )
    return conversation_candidates_from_rows({"rows": rows})


def conversation_candidates_from_rows(payload: dict) -> list:
    candidates = []
    occurrence_by_title = {}
    for row in payload.get("rows", []):
        row_index = int(row["row_index"])
        fields = _normalize_fields(row.get("fields", []))
        title_fields = [field for field in fields if field["role"] == "AXStaticText"]
        if not title_fields:
            continue
        title = title_fields[0]["text"]
        normalized = " ".join(title.split()).casefold()
        if normalized in _IGNORED_LABELS:
            continue
        occurrence = occurrence_by_title.get(normalized, 0) + 1
        occurrence_by_title[normalized] = occurrence
        identity_hint = f"{normalized}\0{occurrence}"
        digest = hashlib.sha256(identity_hint.encode("utf-8")).hexdigest()[:24]
        secondary = [field["text"] for field in title_fields[1:]]
        visible_time = next((text for text in reversed(secondary) if _is_time_label(text)), None)
        account_badges = [text for text in secondary if _is_account_badge(text)]
        previews = [
            text for text in secondary if text != visible_time and not _is_account_badge(text)
        ]
        unread_badges = [
            field["text"]
            for field in fields
            if field["role"] == "AXButton" and field["text"].isdigit()
        ]
        candidates.append(
            {
                "id": f"ax-{digest}",
                "title": title,
                "subtitle": previews[0] if previews else None,
                "latest_preview": previews[0] if previews else None,
                "visible_time": visible_time,
                "account_badges": account_badges,
                "identity_hint": identity_hint,
                "source_role": "AXRow",
                "row_index": row_index,
                "position": row.get("position"),
                "size": row.get("size"),
                "field_count": len(fields),
                "selected": bool(row.get("selected")),
                "unread_hint": bool(unread_badges),
                "unread_count_hint": sum(int(value) for value in unread_badges),
            }
        )
    title_counts = {}
    for candidate in candidates:
        normalized = " ".join(candidate["title"].split()).casefold()
        title_counts[normalized] = title_counts.get(normalized, 0) + 1
    for candidate in candidates:
        normalized = " ".join(candidate["title"].split()).casefold()
        candidate["identity_ambiguous"] = title_counts[normalized] > 1
    return candidates


def resolve_conversation_candidate(candidates: list, expected: dict) -> dict:
    expected_id = expected.get("id")
    if expected_id:
        id_matches = [candidate for candidate in candidates if candidate.get("id") == expected_id]
        if len(id_matches) == 1:
            return id_matches[0]

    normalized_title = (_clean(expected.get("title") or "") or "").casefold()
    same_title = [
        candidate
        for candidate in candidates
        if (_clean(candidate.get("title") or "") or "").casefold() == normalized_title
    ]
    if not same_title:
        raise RuntimeError(f"conversation {expected['id']} not found in current conversation list")
    if len(same_title) == 1:
        return same_title[0]

    expected_subtitle = _clean(expected.get("subtitle"))
    subtitle_matches = [
        candidate
        for candidate in same_title
        if expected_subtitle and _clean(candidate.get("subtitle")) == expected_subtitle
    ]
    if len(subtitle_matches) == 1:
        return subtitle_matches[0]
    expected_time = _clean(expected.get("visible_time"))
    time_matches = [
        candidate
        for candidate in subtitle_matches or same_title
        if expected_time and _clean(candidate.get("visible_time")) == expected_time
    ]
    if len(time_matches) == 1:
        return time_matches[0]
    raise RuntimeError(
        f"conversation {expected['id']} is ambiguous among {len(same_title)} "
        f"conversations titled {expected.get('title')!r}"
    )


def _find_conversation_table(tree):
    scored = []
    for node, _ in _walk(tree, []):
        if node.get("role") != "AXTable":
            continue
        rows = [child for child in node.get("children", []) if child.get("role") == "AXRow"]
        size = node.get("size") or {}
        width = size.get("width", 0)
        conversation_rows = sum(_is_conversation_row(row) for row in rows)
        if 180 <= width <= 400 and conversation_rows >= 1:
            scored.append((conversation_rows, len(rows), node))
    return max(scored, default=(0, 0, None), key=lambda item: item[:2])[2]


def _is_conversation_row(row):
    size = row.get("size") or {}
    width = size.get("width", 0)
    height = size.get("height", 0)
    return 180 <= width <= 400 and 50 <= height <= 90


def _row_text_fields(row):
    fields = []
    seen = set()
    for node, _ in _walk(row, []):
        text = _clean(node.get("value") or node.get("title") or node.get("description"))
        if not text or len(text) > 300:
            continue
        position = node.get("position") or {}
        key = (node.get("role"), text, position.get("x"), position.get("y"))
        if key in seen:
            continue
        seen.add(key)
        fields.append(
            {
                "role": node.get("role"),
                "text": text,
                "x": position.get("x", 0),
                "y": position.get("y", 0),
                "width": (node.get("size") or {}).get("width", 0),
                "height": (node.get("size") or {}).get("height", 0),
            }
        )
    fields.sort(key=lambda field: (field["y"], field["x"]))
    return fields


def _normalize_fields(fields):
    normalized = []
    seen = set()
    for field in fields:
        text = _clean(field.get("text"))
        if not text or len(text) > 300:
            continue
        key = (field.get("role"), text, field.get("x"), field.get("y"))
        if key in seen:
            continue
        seen.add(key)
        normalized.append(
            {
                "role": field.get("role"),
                "text": text,
                "x": field.get("x", 0),
                "y": field.get("y", 0),
                "width": field.get("width", 0),
                "height": field.get("height", 0),
            }
        )
    normalized.sort(key=lambda field: (field["y"], field["x"]))
    return normalized


def _is_time_label(value):
    return bool(_TIME_LABEL_PATTERN.fullmatch(_clean(value) or ""))


def _is_account_badge(value):
    return (_clean(value) or "").casefold() in _ACCOUNT_BADGES


def _walk(node, ancestors):
    if not isinstance(node, dict):
        return
    yield node, ancestors
    for child in node.get("children", []):
        yield from _walk(child, ancestors + [node])


def _clean(value):
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    value = " ".join(value.replace("\x00", " ").split())
    return value or None


_IGNORED_LABELS = {
    "搜索",
    "search",
    "聊天",
    "通讯录",
    "工作台",
    "文档",
    "邮件",
    "会议",
    "日程",
    "微盘",
    "收藏",
    "更多",
    "最小化",
    "最大化",
    "关闭",
}

_ACCOUNT_BADGES = {"@微信", "微信", "外部", "外部联系人"}
_TIME_LABEL_PATTERN = re.compile(
    r"(?:"
    r"\d{1,2}:\d{2}|"
    r"(?:今天|昨天|前天)|"
    r"(?:星期|周)[一二三四五六日天]|"
    r"\d{1,2}[/-]\d{1,2}|"
    r"\d{4}[/-]\d{1,2}[/-]\d{1,2}|"
    r"\d{1,2}月\d{1,2}日"
    r")"
)
