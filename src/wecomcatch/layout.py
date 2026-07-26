from .accessibility import _find_conversation_table, _walk


def analyze_layout(payload: dict) -> dict:
    tree = payload.get("tree")
    conversation_table = _find_conversation_table(tree)
    tables = [node for node, _ in _walk(tree, []) if node.get("role") == "AXTable"]
    message_table = _find_message_table(tables, conversation_table)
    message_scrollbar = _find_message_scrollbar(tree, message_table)
    composer = _find_composer(tree, message_table)
    selected_row = None
    if conversation_table:
        for index, row in enumerate(conversation_table.get("children", [])):
            if row.get("role") == "AXRow" and row.get("selected") is True:
                selected_row = index
                break
    return {
        "application": payload.get("application"),
        "conversation_table": _summary(conversation_table, include_rows=True),
        "selected_conversation_row": selected_row,
        "message_table": _summary(message_table, include_rows=True),
        "message_scroll_value": _numeric_value(message_scrollbar),
        "message_scrollbar": _summary(message_scrollbar),
        "composer_exclusion_zone": _summary(composer),
        "composer_focused": bool(composer and composer.get("focused")),
        "outbound_input_permitted": False,
    }


def _find_message_table(tables, conversation_table):
    scored = []
    for table in tables:
        if table is conversation_table:
            continue
        size = table.get("size") or {}
        rows = [child for child in table.get("children", []) if child.get("role") == "AXRow"]
        width = size.get("width", 0)
        if width >= 450 and rows:
            scored.append((len(rows), width, table))
    return max(scored, default=(0, 0, None), key=lambda item: item[:2])[2]


def _find_composer(tree, message_table):
    if not message_table:
        return None
    table_position = message_table.get("position") or {}
    table_size = message_table.get("size") or {}
    left = table_position.get("x", 0)
    right = left + table_size.get("width", 0)
    candidates = []
    for node, _ in _walk(tree, []):
        if node.get("role") != "AXTextArea":
            continue
        position = node.get("position") or {}
        size = node.get("size") or {}
        x = position.get("x", -1)
        y = position.get("y", -1)
        width = size.get("width", 0)
        height = size.get("height", 0)
        if left <= x <= right and width >= 400 and height >= 50:
            candidates.append((bool(node.get("focused")), y, node))
    return max(candidates, default=(False, -1, None), key=lambda item: (item[0], item[1]))[2]


def _find_message_scrollbar(tree, message_table):
    if not message_table:
        return None
    table_position = message_table.get("position") or {}
    table_size = message_table.get("size") or {}
    expected_x = table_position.get("x", 0) + table_size.get("width", 0)
    candidates = []
    for node, _ancestors in _walk(tree, []):
        if node.get("role") != "AXScrollBar" or node.get("orientation") != "AXVerticalOrientation":
            continue
        position = node.get("position") or {}
        size = node.get("size") or {}
        if abs(position.get("x", -10000) - (expected_x - 17)) <= 4 and size.get("height", 0) >= 250:
            candidates.append(node)
    return candidates[0] if candidates else None


def _numeric_value(node):
    if not node:
        return None
    try:
        return float(node.get("value"))
    except (TypeError, ValueError):
        return None


def _summary(node, include_rows=False):
    if not node:
        return None
    result = {
        "role": node.get("role"),
        "position": node.get("position"),
        "size": node.get("size"),
    }
    if include_rows:
        result["row_count"] = sum(
            child.get("role") == "AXRow" for child in node.get("children", [])
        )
    return result
