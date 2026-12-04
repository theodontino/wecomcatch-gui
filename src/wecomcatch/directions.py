import json
import math
import time
from datetime import datetime, timezone
from typing import Optional

from .accessibility import inspect
from .database import (
    direction_counts,
    direction_coverage,
    direction_coverage_for_ids,
    initialize,
    merge_messages,
)
from .extraction import extract_current_conversation
from .navigation import get_message_scroll, read_visible_messages, scroll_message_history
from .paths import RUNS_DIR
from .visible import normalize_visible_messages


def classify_current_directions(
    config: dict,
    expected_conversation: dict = None,
    stop_requested=None,
    verified_conversation: Optional[dict] = None,
    target_message_ids: Optional[list] = None,
) -> dict:
    initialize()
    if verified_conversation is not None:
        selected = _validated_conversation(verified_conversation, expected_conversation)
    else:
        path, payload = inspect(
            config["application_names"],
            config.get("accessibility_max_depth", 30),
            config.get("accessibility_max_children", 2000),
            visible_messages_only=True,
            current_conversation_only=True,
        )
        selected = _validated_conversation(
            extract_current_conversation(payload, str(path))["conversation"],
            expected_conversation,
        )

    incremental_scope = target_message_ids is not None
    if incremental_scope:
        coverage_before = direction_coverage_for_ids(selected["id"], target_message_ids)
    else:
        coverage_before = direction_coverage(selected["id"])

    report = {
        "run_id": f"directions-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "mode": "current_conversation_direction_scan",
        "conversation_id": selected["id"],
        "started_at": datetime.now(timezone.utc).isoformat(),
        "page_count": 0,
        "pages": [],
        "coverage_before": coverage_before,
        "incremental_scope": incremental_scope,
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
        report["skipped_reason"] = (
            "no_new_incremental_messages"
            if incremental_scope and not target_message_ids
            else "no_unknown_text_directions"
        )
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
        [1.0 - index / (page_count - 1) for index in range(page_count)] if page_count > 1 else [1.0]
    )
    report["planned_page_count"] = page_count
    covered_rows = set()
    prev_row_set = None
    prev_scroll = None
    unchanged_pages = 0
    try:
        for page_index, position in enumerate(positions):
            if stop_requested and stop_requested():
                report["status"] = "partial"
                report["error_code"] = "direction_coverage_incomplete"
                report["stopped_reason"] = "teacher_requested"
                break
            already_there = (
                page_index == 0
                and original_scroll is not None
                and abs(float(original_scroll) - position) <= 0.01
            )
            if not already_there:
                scroll_message_history(position, config["application_names"])
                time.sleep(float(settings["settle_seconds"]))
            if expected_conversation:
                _, verification_payload = inspect(
                    config["application_names"],
                    config.get("accessibility_max_depth", 30),
                    config.get("accessibility_max_children", 2000),
                    visible_messages_only=True,
                    current_conversation_only=True,
                )
                verified = _validated_conversation(
                    extract_current_conversation(verification_payload, "direction-verification")[
                        "conversation"
                    ],
                    expected_conversation,
                )
                if verified.get("id") != selected.get("id"):
                    raise RuntimeError("conversation changed during direction scan")
            page = read_visible_messages(config["application_names"])
            row_set = frozenset(
                row.get("source_index")
                for row in page.get("rows", [])
                if row.get("source_index") is not None
            )
            cur_scroll = page.get("scroll_value")
            if (
                row_set
                and row_set == prev_row_set
                and cur_scroll is not None
                and prev_scroll is not None
                and abs(float(cur_scroll) - float(prev_scroll)) < 0.001
            ):
                unchanged_pages += 1
                if unchanged_pages >= 2:
                    break
                continue
            unchanged_pages = 0
            prev_row_set = row_set
            prev_scroll = cur_scroll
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
            current_coverage = (
                direction_coverage_for_ids(selected["id"], target_message_ids)
                if incremental_scope
                else direction_coverage(selected["id"])
            )
            report["coverage_after"] = current_coverage
            if page_index % 10 == 0 or page_index + 1 == page_count:
                report["covered_source_rows"] = len(covered_rows)
                _persist(report)
            if current_coverage["text_unknown"] == 0:
                report["stopped_early"] = True
                break
        report["direction_counts"] = direction_counts(selected["id"])
        report["coverage_after"] = (
            direction_coverage_for_ids(selected["id"], target_message_ids)
            if incremental_scope
            else direction_coverage(selected["id"])
        )
        report["covered_source_rows"] = len(covered_rows)
        if (
            report.get("stopped_reason") == "teacher_requested"
            or report["coverage_after"]["text_unknown"]
        ):
            report["status"] = "partial"
            report["error_code"] = "direction_coverage_incomplete"
            report.setdefault("stopped_reason", "unknown_text_directions_remain")
        else:
            report["status"] = "complete"
    except KeyboardInterrupt:
        report["status"] = "partial"
        report["error"] = "interrupted"
        raise
    except Exception as error:
        report["status"] = "partial"
        report["error"] = str(error)
        report["error_code"] = "direction_coverage_incomplete"
    finally:
        try:
            scroll_message_history(original_scroll, config["application_names"])
            report["restored_scroll"] = original_scroll
        except Exception as restore_error:
            report["restore_error"] = str(restore_error)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist(report)
    return report


def _validated_conversation(selected: dict, expected: Optional[dict]) -> dict:
    _validate_selected_conversation(selected, expected)
    if expected and expected.get("id") and selected.get("id") != expected.get("id"):
        # AX candidate IDs are derived from the visible title occurrence and can
        # change when duplicate sidebar rows reorder.  Once the guarded title /
        # subtitle checks pass, archive the scan under the stable registry ID.
        return {**selected, "id": expected["id"]}
    return selected


def _validate_selected_conversation(selected: dict, expected: Optional[dict]) -> None:
    if not expected:
        return
    expected_id = str(expected.get("id") or "")
    expected_title = str(expected.get("title") or "")
    expected_subtitle = expected.get("subtitle")
    if expected_title and selected.get("title") != expected_title:
        raise RuntimeError("selected conversation title did not match direction target")
    if "subtitle" in expected and selected.get("subtitle") != expected_subtitle:
        raise RuntimeError("selected conversation preview did not match direction target")
    if expected_id and selected.get("id") != expected_id and expected.get("identity_ambiguous"):
        raise RuntimeError("selected conversation identity is not uniquely resolvable")


def _persist(report):
    from pathlib import Path

    Path(report["report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
