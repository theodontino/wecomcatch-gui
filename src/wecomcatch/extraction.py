import hashlib
import json
from datetime import datetime, timezone

from .accessibility import (
    _find_conversation_table,
    _row_text_fields,
    _walk,
    conversation_candidates,
)
from .layout import _find_message_table
from .time_resolver import WECOM_TIMEZONE, is_time_label, resolve_time_context
from .visible import attachment_hint, classify_bubble_direction, extract_avatar_boxes_from_nodes


def extract_current_conversation(payload: dict, source_snapshot: str) -> dict:
    tree = payload.get("tree")
    conversation_table = _find_conversation_table(tree)
    tables = [node for node, _ in _walk(tree, []) if node.get("role") == "AXTable"]
    message_table = _find_message_table(tables, conversation_table)
    if not conversation_table or not message_table:
        raise RuntimeError("conversation or message table not found")

    selected_index = next(
        (
            index
            for index, row in enumerate(conversation_table.get("children", []))
            if row.get("role") == "AXRow" and row.get("selected") is True
        ),
        None,
    )
    candidates = conversation_candidates(payload)
    conversation = next(
        (candidate for candidate in candidates if candidate.get("row_index") == selected_index),
        None,
    )
    if conversation is None:
        raise RuntimeError("selected conversation could not be resolved")

    table_position = message_table.get("position") or {}
    table_size = message_table.get("size") or {}
    table_x = table_position.get("x")
    table_width = table_size.get("width")
    time_context = None
    sent_at = None
    messages = []
    occurrence = {}
    now = datetime.now(WECOM_TIMEZONE)
    for fallback_index, row in enumerate(message_table.get("children", [])):
        if row.get("role") != "AXRow":
            continue
        row_index = row.get("source_index", fallback_index)
        fields = _row_text_fields(row)
        separators = [field["text"] for field in fields if field["role"] == "AXStaticText"]
        for candidate in separators:
            if not is_time_label(candidate):
                continue
            resolved = resolve_time_context(candidate, now)
            if resolved is not None:
                time_context = resolved.strftime("%Y-%m-%d %H:%M")
                sent_at = resolved.isoformat()
            break
        content_fields = [field for field in fields if field["role"] == "AXTextArea"]
        row_images = [node for node, _ in _walk(row, []) if node.get("role") == "AXImage"]
        image_count = len(row_images)
        avatar_boxes = extract_avatar_boxes_from_nodes(row_images)
        if content_fields:
            for field in content_fields:
                content = field["text"]
                direction, confidence = classify_bubble_direction(
                    field.get("x"),
                    field.get("width"),
                    table_x,
                    table_width,
                    avatar_boxes=avatar_boxes,
                    base_confidence=0.85,
                )
                key = (content, time_context, direction)
                occurrence[key] = occurrence.get(key, 0) + 1
                messages.append(
                    _message(
                        conversation["id"],
                        row_index,
                        content,
                        "text",
                        direction,
                        time_context,
                        occurrence[key],
                        source_snapshot,
                        sent_at,
                        confidence=confidence,
                    )
                )
        elif image_count or attachment_hint(separators):
            content = attachment_hint(separators) or "[attachment:image]"
            key = (content, time_context, "unknown")
            occurrence[key] = occurrence.get(key, 0) + 1
            messages.append(
                _message(
                    conversation["id"],
                    row_index,
                    content,
                    "attachment",
                    "unknown",
                    time_context,
                    occurrence[key],
                    source_snapshot,
                    sent_at,
                )
            )
    return {"conversation": conversation, "messages": messages}


def _direction(field, center_x):
    x = field.get("x")
    width = field.get("width")
    if not isinstance(x, (int, float)) or isinstance(x, bool):
        return "unknown"
    if not isinstance(width, (int, float)) or isinstance(width, bool) or width <= 0:
        return "unknown"
    if not isinstance(center_x, (int, float)) or isinstance(center_x, bool):
        return "unknown"
    return "incoming" if x + width / 2 < center_x else "outgoing"


def _message(
    conversation_id,
    row_index,
    content,
    message_type,
    direction,
    time_context,
    occurrence,
    source_snapshot,
    sent_at=None,
    confidence=None,
):
    identity = json.dumps(
        [conversation_id, content, message_type, direction, time_context, occurrence],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    resolved_confidence = (
        float(confidence) if confidence is not None else (0.85 if direction != "unknown" else 0.65)
    )
    return {
        "id": f"sha256:{digest}",
        "conversation_id": conversation_id,
        "sent_at": sent_at,
        "time_context": time_context,
        "sender": None,
        "direction": direction,
        "message_type": message_type,
        "content": content,
        "source_snapshot": source_snapshot,
        "source_row": row_index,
        "confidence": resolved_confidence,
        "extracted_at": datetime.now(timezone.utc).isoformat(),
    }
