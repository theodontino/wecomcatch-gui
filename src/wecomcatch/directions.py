import json
import math
import time
from datetime import datetime, timezone

from .accessibility import inspect
from .database import direction_counts, direction_coverage, initialize, merge_messages
from .extraction import extract_current_conversation
from .navigation import get_message_scroll, read_visible_messages, scroll_message_history
from .paths import RUNS_DIR
from .visible import normalize_visible_messages


def classify_current_directions(config: dict, expected_conversation: dict = None) -> dict:
    initialize()
    if expected_conversation:
        selected = {
            "id": expected_conversation["id"],
            "title": expected_conversation["title"],
        }
    else:
        path, payload = inspect(
            config["application_names"],
            config["accessibility_max_depth"],
            config["accessibility_max_children"],
            visible_messages_only=True,
            current_conversation_only=True,
        )
        selected = extract_current_conversation(payload, str(path))["conversation"]

    coverage_before = direction_coverage(selected["id"])

    report = {
        "run_id": f"directions-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "mode": "current_conversation_direction_scan",
        "conversation_id": selected["id"],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "page_count": 0,
        "pages": [],
        "coverage_before": coverage_before,
        "status": "running",
        "safety_mode": "no_outbound_communication",
    }
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = RUNS_DIR / f"{report['run_id']}.json"
    report["report_path"] = str(report_path)
    _persist(report)
    if coverage_before["text_unknown"] == 0:
        report["coverage_after"] = coverage_before
        report["direction_counts"] = direction_counts(selected["id"])
        report["status"] = "complete"
        report["skipped_reason"] = "no_unknown_text_directions"
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist(report)
        return report

    original_scroll = get_message_scroll(config["application_names"])
    report["original_scroll"] = original_scroll
    visible = read_visible_messages(config["application_names"])
    settings = config["direction_scan"]
    page_height = max(1.0, visible["viewport_height"] * float(settings["page_overlap"]))
    page_count = max(1, math.ceil(visible["table_height"] / page_height))
    page_count = min(page_count, int(settings["max_pages"]))
    positions = (
        [index / (page_count - 1) for index in range(page_count)] if page_count > 1 else [1.0]
    )
    report["planned_page_count"] = page_count
    covered_rows = set()
    try:
        for page_index, position in enumerate(positions):
            scroll_message_history(position, config["application_names"])
            time.sleep(float(settings["settle_seconds"]))
            page = read_visible_messages(config["application_names"])
            messages = normalize_visible_messages(page, selected["id"])
            merge = merge_messages(messages, canonical_order=False)
            covered_rows.update(
                message["source_row"]
                for message in messages
                if message.get("source_row") is not None
            )
            report["pages"].append(
                {
                    "page": page_index + 1,
                    "position": position,
                    "visible_messages": len(messages),
                    "merge": merge,
                }
            )
            report["page_count"] = len(report["pages"])
            current_coverage = direction_coverage(selected["id"])
            report["coverage_after"] = current_coverage
            if page_index % 10 == 0 or page_index + 1 == page_count:
                report["covered_source_rows"] = len(covered_rows)
                _persist(report)
            if current_coverage["text_unknown"] == 0:
                report["stopped_early"] = True
                break
        report["direction_counts"] = direction_counts(selected["id"])
        report["coverage_after"] = direction_coverage(selected["id"])
        report["covered_source_rows"] = len(covered_rows)
        report["status"] = "complete"
    except KeyboardInterrupt:
        report["status"] = "partial"
        report["error"] = "interrupted"
        raise
    except Exception as error:
        report["status"] = "partial"
        report["error"] = str(error)
        raise
    finally:
        try:
            scroll_message_history(original_scroll, config["application_names"])
            report["restored_scroll"] = original_scroll
        except Exception as restore_error:
            report["restore_error"] = str(restore_error)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist(report)
    return report


def _persist(report):
    from pathlib import Path

    Path(report["report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
