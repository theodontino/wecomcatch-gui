import hashlib
import json
from datetime import datetime, timezone


def normalize_visible_messages(payload: dict, conversation_id: str) -> list:
    center_x = payload.get("table_x", 0) + payload["table_width"] / 2
    messages = []
    for row in payload.get("rows", []):
        source_row = row.get("source_index")
        nodes = row.get("nodes", [])
        separators = [_text(node) for node in nodes if node.get("role") == "AXStaticText" and _text(node)]
        content_nodes = [node for node in nodes if node.get("role") == "AXTextArea" and _text(node)]
        for node in content_nodes:
            content = _text(node)
            position = node.get("position") or {}
            size = node.get("size") or {}
            local_center = position.get("x", 0) + size.get("width", 0) / 2
            direction = "incoming" if local_center < center_x else "outgoing"
            identity = json.dumps([conversation_id, source_row, content], ensure_ascii=False)
            messages.append({
                "id": "sha256:" + hashlib.sha256(identity.encode()).hexdigest(),
                "conversation_id": conversation_id,
                "sent_at": None,
                "time_context": separators[0] if separators else None,
                "sender": None,
                "direction": direction,
                "message_type": "text",
                "content": content,
                "source_snapshot": "AXVisibleRows",
                "source_row": source_row,
                "confidence": 0.9,
                "extracted_at": datetime.now(timezone.utc).isoformat(),
            })
        if not content_nodes and any(node.get("role") == "AXImage" for node in nodes):
            content = "[attachment:image]"
            identity = json.dumps([conversation_id, source_row, content], ensure_ascii=False)
            messages.append({
                "id": "sha256:" + hashlib.sha256(identity.encode()).hexdigest(),
                "conversation_id": conversation_id,
                "sent_at": None,
                "time_context": separators[0] if separators else None,
                "sender": None,
                "direction": "unknown",
                "message_type": "attachment",
                "content": content,
                "source_snapshot": "AXVisibleRows",
                "source_row": source_row,
                "confidence": 0.65,
                "extracted_at": datetime.now(timezone.utc).isoformat(),
            })
    return messages


def _text(node):
    value = node.get("value") or node.get("title") or node.get("description")
    return " ".join(value.split()) if isinstance(value, str) else None
