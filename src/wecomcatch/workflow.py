import json
import time
from datetime import datetime, timezone

from .accessibility import (
    conversation_candidates_from_rows,
    inspect,
    inspect_conversations,
    resolve_conversation_candidate,
)
from .config import load_config
from .database import initialize, set_conversation_status
from .directions import classify_current_directions
from .extraction import extract_current_conversation
from .history import load_current_to_top
from .navigation import scroll_conversation_list, select_existing_conversation
from .paths import RUNS_DIR


def archive_conversation_row(
    row: int,
    config: dict = None,
    expected_conversation: dict = None,
    candidate_snapshot: list = None,
    restore_original: bool = True,
) -> dict:
    config = config or load_config()
    initialize()
    original_conversation = None
    if restore_original:
        candidates = candidate_snapshot
        if candidates is None:
            _, conversation_payload = inspect_conversations(config["application_names"])
            candidates = conversation_candidates_from_rows(conversation_payload)
        original_conversation = next(
            (candidate for candidate in candidates if candidate.get("selected")), None
        )
    original_row = original_conversation.get("row_index") if original_conversation else None
    report = {
        "run_id": f"row-{row}-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "mode": "archive_existing_conversation_row",
        "target_row": row,
        "original_row": original_row,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "safety_mode": "no_outbound_communication",
    }
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = RUNS_DIR / f"{report['run_id']}.json"
    report["report_path"] = str(report_path)
    _persist(report)
    try:
        selection = _select_target_conversation(
            row,
            config,
            expected_conversation,
            candidate_snapshot,
        )
        report["selection"] = selection
        wait_seconds, initial_snapshot = _wait_for_selected_conversation_with_snapshot(
            config, expected_conversation
        )
        report["selection_wait_seconds"] = wait_seconds
        history = load_current_to_top(
            config,
            expected_conversation,
            initial_snapshot=initial_snapshot,
        )
        report["history_report"] = history["report_path"]
        report["conversation_id"] = history.get("conversation_id")
        report["history_status"] = history["status"]
        _persist(report)
        try:
            direction_kwargs = {}
            if history.get("verified_conversation") is not None:
                direction_kwargs["verified_conversation"] = history["verified_conversation"]
            if history.get("incremental_short_circuit") and "inserted_message_ids" in history:
                direction_kwargs["target_message_ids"] = history["inserted_message_ids"]
            directions = classify_current_directions(
                config,
                expected_conversation,
                **direction_kwargs,
            )
            if directions["conversation_id"] != report["conversation_id"]:
                raise RuntimeError("conversation changed between history and direction scans")
            report["direction_status"] = directions["status"]
            report["direction_report"] = directions["report_path"]
            report["direction_counts"] = directions.get("direction_counts")
            report["direction_coverage_before"] = directions.get("coverage_before")
            report["direction_coverage_after"] = directions.get("coverage_after")
        except Exception as direction_error:
            report["direction_status"] = "partial"
            report["direction_error"] = str(direction_error)
        final_status = "complete" if history["status"] == "complete" else "client_limit"
        set_conversation_status(report["conversation_id"], final_status)
        report["status"] = final_status
    except KeyboardInterrupt:
        report["status"] = "partial"
        report["error"] = "interrupted"
        if report.get("conversation_id"):
            set_conversation_status(report["conversation_id"], "partial")
        raise
    except Exception as error:
        report["status"] = "partial"
        report["error"] = str(error)
        if report.get("conversation_id"):
            set_conversation_status(report["conversation_id"], "partial")
        raise
    finally:
        if restore_original and original_conversation is not None:
            try:
                _, restore_payload = inspect_conversations(config["application_names"])
                restore_candidate = resolve_conversation_candidate(
                    conversation_candidates_from_rows(restore_payload), original_conversation
                )
                _select_target_conversation(
                    restore_candidate["row_index"],
                    config,
                    restore_candidate,
                    conversation_candidates_from_rows(restore_payload),
                )
                report["restored_row"] = restore_candidate["row_index"]
            except Exception as restore_error:
                report["restore_error"] = str(restore_error)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist(report)
    return report


def _select_target_conversation(
    row: int, config: dict, expected: dict = None, candidates: list = None
) -> dict:
    try:
        result = select_existing_conversation(
            row,
            config["application_names"],
            expected_title=expected.get("title") if expected else None,
            expected_subtitle=_expected_subtitle(expected),
        )
        return {**result, "selection_strategy": "direct"}
    except RuntimeError as error:
        if not _should_retry_with_sidebar_scroll(error):
            raise
        return _select_after_sidebar_scroll(row, config, expected, candidates, error)


def _select_after_sidebar_scroll(
    row: int,
    config: dict,
    expected: dict,
    candidates: list,
    original_error: Exception,
) -> dict:
    if not expected:
        raise original_error
    settings = config.get("conversation_navigation", {})
    settle_seconds = float(settings.get("sidebar_settle_seconds", 0.25))
    offsets = settings.get("scroll_probe_offsets") or [0, -0.03, 0.03, -0.08, 0.08]
    max_row = max(
        [row]
        + [
            int(candidate.get("row_index", 0))
            for candidate in (candidates or [])
            if candidate.get("row_index") is not None
        ]
    )
    base_position = row / max(1, max_row)
    errors = [str(original_error)]
    for offset in offsets:
        position = min(1.0, max(0.0, base_position + float(offset)))
        try:
            scroll_conversation_list(position, config["application_names"])
            time.sleep(settle_seconds)
            _, payload = inspect_conversations(config["application_names"], visible_only=True)
            visible_candidates = conversation_candidates_from_rows(payload)
            resolved = resolve_conversation_candidate(visible_candidates, expected)
            result = select_existing_conversation(
                resolved["row_index"],
                config["application_names"],
                expected_title=resolved["title"],
                expected_subtitle=_expected_subtitle(resolved),
            )
            return {
                **result,
                "selection_strategy": "sidebar_scroll",
                "requested_row": row,
                "resolved_row": resolved["row_index"],
                "scroll_position": position,
            }
        except Exception as error:
            errors.append(str(error))
    # 所有滚动方式都失败后，尝试直接选中目标行。
    # 原生 RowForGlobalIndex 会尝试 tableChildren[row] 直接取值，
    # 即使行不可见也可能通过 offscreen 索引选中，让企微自动滚过去。
    try:
        result = select_existing_conversation(
            row,
            config["application_names"],
            expected_title=expected.get("title"),
            expected_subtitle=_expected_subtitle(expected),
        )
        return {**result, "selection_strategy": "direct_fallback", "requested_row": row}
    except Exception as error:
        errors.append(str(error))
    raise RuntimeError(
        "unable to locate conversation after sidebar scroll: " + " | ".join(errors[-4:])
    )


def _wait_for_selected_conversation(
    config: dict,
    expected: dict = None,
    max_wait: float = 1.0,
    poll_interval: float = 0.12,
) -> float:
    wait_seconds, _ = _wait_for_selected_conversation_with_snapshot(
        config, expected, max_wait=max_wait, poll_interval=poll_interval
    )
    return wait_seconds


def _wait_for_selected_conversation_with_snapshot(
    config: dict,
    expected: dict = None,
    max_wait: float = 1.0,
    poll_interval: float = 0.12,
) -> tuple:
    """Poll until the right-hand message pane reflects the selected conversation."""
    expected_title = " ".join(str((expected or {}).get("title") or "").split()).casefold()
    if not expected_title:
        wait = min(0.15, max_wait)
        time.sleep(wait)
        return round(wait, 3), None

    deadline = time.monotonic() + max_wait
    started = time.monotonic()
    time.sleep(min(poll_interval, max_wait))
    while True:
        try:
            path, payload = inspect(
                config["application_names"],
                int(config.get("accessibility_max_depth", 14)),
                int(config.get("accessibility_max_children", 5000)),
                visible_messages_only=False,
                current_conversation_only=True,
            )
            extracted = extract_current_conversation(payload, str(path))
            actual_title = " ".join(
                str((extracted.get("conversation") or {}).get("title") or "").split()
            ).casefold()
            if actual_title == expected_title:
                return round(time.monotonic() - started, 3), {
                    "path": path,
                    "extracted": extracted,
                }
        except Exception:
            # The header and message table may be replaced asynchronously.
            pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return round(time.monotonic() - started, 3), None
        time.sleep(min(poll_interval, remaining))


def _expected_subtitle(candidate: dict = None):
    return candidate.get("subtitle") if candidate else None


def _should_retry_with_sidebar_scroll(error: Exception) -> bool:
    text = str(error)
    return (
        "Conversation row is outside the guarded table" in text
        or "Conversation row changed before selection" in text
        or "Conversation preview changed before selection" in text
    )


def _persist(report):
    from pathlib import Path

    Path(report["report_path"]).write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
