import hashlib
import json
from datetime import datetime, timezone

from .time_resolver import WECOM_TIMEZONE, is_time_label, resolve_time_context


def classify_bubble_direction(
    bubble_x,
    bubble_width,
    table_x,
    table_width,
    avatar_boxes: list = None,
    base_confidence: float = 0.9,
) -> tuple[str, float]:
    """Determine message direction, preferring row avatar position over table center.

    Offscreen / out-of-bounds bubble coordinates (e.g. x=0 placeholders from offscreen AX
    nodes) are rejected as 'unknown' so a subsequent visible pass can classify them cleanly.
    """
    if not (
        _number(table_x)
        and _positive_number(table_width)
        and _number(bubble_x)
        and _positive_number(bubble_width)
    ):
        return "unknown", 0.65

    tx = float(table_x)
    tw = float(table_width)
    bx = float(bubble_x)
    bw = float(bubble_width)
    # Reject offscreen / placeholder coordinates outside the message table bounds.
    if bx < tx - 8.0 or bx + bw > tx + tw + 8.0:
        return "unknown", 0.65

    left_avatars = []
    right_avatars = []
    for box in avatar_boxes or []:
        ax = box.get("x")
        aw = box.get("width")
        ah = box.get("height")
        if not (_number(ax) and _positive_number(aw) and _positive_number(ah)):
            continue
        ax_f, aw_f, ah_f = float(ax), float(aw), float(ah)
        if not (16.0 <= aw_f <= 64.0 and 16.0 <= ah_f <= 64.0):
            continue
        ratio = aw_f / ah_f
        if not (0.7 <= ratio <= 1.4):
            continue
        if ax_f < tx - 8.0 or ax_f + aw_f > tx + tw + 8.0:
            continue
        avatar_cx = ax_f + aw_f / 2.0
        # Avatar sits strictly outside the text bubble on either the left or right edge.
        if avatar_cx < bx:
            left_avatars.append(avatar_cx - tx)
        elif avatar_cx > bx + bw:
            right_avatars.append((tx + tw) - avatar_cx)

    if left_avatars and not right_avatars:
        return "incoming", 0.95
    if right_avatars and not left_avatars:
        return "outgoing", 0.95
    if left_avatars and right_avatars:
        return ("incoming", 0.95) if min(left_avatars) <= min(right_avatars) else ("outgoing", 0.95)

    # Fallback when no avatar node is present: compare bubble center against table center.
    center_x = tx + tw / 2.0
    local_center = bx + bw / 2.0
    return (
        ("incoming", base_confidence) if local_center < center_x else ("outgoing", base_confidence)
    )


def extract_avatar_boxes_from_nodes(nodes: list) -> list:
    boxes = []
    for node in nodes or []:
        if node.get("role") != "AXImage":
            continue
        pos = node.get("position") or {}
        size = node.get("size") or {}
        boxes.append(
            {
                "x": pos.get("x"),
                "y": pos.get("y"),
                "width": size.get("width"),
                "height": size.get("height"),
            }
        )
    return boxes


def attachment_hint(labels):
    """A merged transcript is one parent. Its preview is not the actual child list."""
    import re

    titles = [s for s in labels if s.endswith("的聊天记录") and 5 < len(s) <= 140]
    if len(titles) == 1:
        return "[forward] " + titles[0]
    files = [
        s
        for s in labels
        if re.fullmatch(
            r"[^/\\]{1,160}\.(?:pdf|docx?|xlsx?|pptx?|png|jpe?g|gif|heic|webp|zip|txt|csv|mp[34]|mov)",
            s,
            re.I,
        )
    ]
    if len(files) == 1:
        return "[文件] " + files[0]
    return None


def normalize_visible_messages(payload: dict, conversation_id: str) -> list:
    table_width = payload.get("table_width")
    table_x = payload.get("table_x")
    messages = []
    now = datetime.now(WECOM_TIMEZONE)
    for row in payload.get("rows", []):
        source_row = row.get("source_index")
        nodes = row.get("nodes", [])
        raw_separators = [
            _text(node) for node in nodes if node.get("role") == "AXStaticText" and _text(node)
        ]
        time_context = None
        sent_at = None
        for sep in raw_separators:
            if is_time_label(sep):
                resolved = resolve_time_context(sep, now)
                if resolved is not None:
                    time_context = resolved.strftime("%Y-%m-%d %H:%M")
                    sent_at = resolved.isoformat()
                break
        avatar_boxes = extract_avatar_boxes_from_nodes(nodes)
        content_nodes = [node for node in nodes if node.get("role") == "AXTextArea" and _text(node)]
        for node in content_nodes:
            content = _text(node)
            position = node.get("position") or {}
            size = node.get("size") or {}
            direction, confidence = classify_bubble_direction(
                position.get("x"),
                size.get("width"),
                table_x,
                table_width,
                avatar_boxes=avatar_boxes,
                base_confidence=0.9,
            )
            identity = json.dumps([conversation_id, source_row, content], ensure_ascii=False)
            messages.append(
                {
                    "id": "sha256:" + hashlib.sha256(identity.encode()).hexdigest(),
                    "conversation_id": conversation_id,
                    "sent_at": sent_at,
                    "time_context": time_context,
                    "sender": None,
                    "direction": direction,
                    "message_type": "text",
                    "content": content,
                    "source_snapshot": "AXVisibleRows",
                    "source_row": source_row,
                    "confidence": confidence,
                    "extracted_at": datetime.now(timezone.utc).isoformat(),
                }
            )
        hint = attachment_hint(raw_separators)
        if not content_nodes and (hint or any(node.get("role") == "AXImage" for node in nodes)):
            content = hint or "[attachment:image]"
            identity = json.dumps([conversation_id, source_row, content], ensure_ascii=False)
            messages.append(
                {
                    "id": "sha256:" + hashlib.sha256(identity.encode()).hexdigest(),
                    "conversation_id": conversation_id,
                    "sent_at": sent_at,
                    "time_context": time_context,
                    "sender": None,
                    "direction": "unknown",
                    "message_type": "attachment",
                    "content": content,
                    "source_snapshot": "AXVisibleRows",
                    "source_row": source_row,
                    "confidence": 0.65,
                    "extracted_at": datetime.now(timezone.utc).isoformat(),
                }
            )
    return messages


def _text(node):
    value = node.get("value") or node.get("title") or node.get("description")
    return " ".join(value.split()) if isinstance(value, str) else None


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _positive_number(value):
    return _number(value) and float(value) > 0
