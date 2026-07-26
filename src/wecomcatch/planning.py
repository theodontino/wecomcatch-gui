from datetime import datetime, timezone

from .accessibility import conversation_candidates
from .filtering import conversation_filter
from .layout import analyze_layout


def bootstrap_plan(payload: dict, config: dict = None) -> dict:
    layout = analyze_layout(payload)
    candidates = conversation_candidates(payload)
    selected_row = layout.get("selected_conversation_row")
    tasks = []
    for order, candidate in enumerate(candidates):
        filter_result = conversation_filter(candidate, config or {})
        tasks.append(
            {
                "order": order,
                "conversation_id": candidate["id"],
                "row_index": candidate["row_index"],
                "originally_selected": candidate["row_index"] == selected_row,
                "unread_state_risk": bool(candidate.get("unread_hint")),
                "unread_count_hint": candidate.get("unread_count_hint", 0),
                "status": "ignored" if filter_result["excluded"] else "planned",
                "filter_reason": filter_result["reason"],
            }
        )
    return {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "mode": "bootstrap_full_archive",
        "safety_mode": "no_outbound_communication",
        "original_selected_row": selected_row,
        "task_count": sum(task["status"] == "planned" for task in tasks),
        "ignored_count": sum(task["status"] == "ignored" for task in tasks),
        "unread_risk_count": sum(task["unread_state_risk"] for task in tasks),
        "requires_live_conversation_switching": True,
        "may_change_read_state": True,
        "tasks": tasks,
    }
