import hashlib
import json
import time
from datetime import datetime, timezone

from .accessibility import inspect
from .database import conversation_incremental_baseline, initialize, merge_messages
from .desktop_history import tail_anchor, walk_history
from .extraction import extract_current_conversation
from .layout import analyze_layout
from .navigation import get_message_scroll, scroll_message_history
from .paths import CONVERSATIONS_DIR, RUNS_DIR


def archive_current_history(config: dict) -> dict:
    initialize()
    settings = config["history_scan"]
    initial_path, initial_payload = inspect(
        config["application_names"],
        config["accessibility_max_depth"],
        config["accessibility_max_children"],
        current_conversation_only=True,
    )
    initial_layout = analyze_layout(initial_payload)
    original_scroll = initial_layout.get("message_scroll_value")
    initial_extract = extract_current_conversation(initial_payload, str(initial_path))
    conversation = initial_extract["conversation"]
    report = {
        "run_id": f"history-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "mode": "current_conversation_full_history",
        "conversation_id": conversation["id"],
        "original_scroll": original_scroll,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "safety_mode": "no_outbound_communication",
        "captures": [],
        "status": "running",
    }
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = RUNS_DIR / f"{report['run_id']}.json"
    report["report_path"] = str(report_path)
    _persist_report(report)
    try:
        _capture(report, initial_extract, initial_path, original_scroll)
        for position in settings["positions"]:
            scroll_message_history(float(position), config["application_names"])
            time.sleep(float(settings["settle_seconds"]))
            _inspect_capture(report, config, float(position))

        stable_rounds = 0
        previous_signature = None
        for _ in range(int(settings["max_top_rounds"])):
            scroll_message_history(0.0, config["application_names"])
            time.sleep(float(settings["top_load_seconds"]))
            capture = _inspect_capture(report, config, 0.0)
            signature = capture["sequence_signature"]
            stable_rounds = stable_rounds + 1 if signature == previous_signature else 0
            previous_signature = signature
            if stable_rounds >= int(settings["stable_top_rounds"]):
                break
        report["top_stable_rounds"] = stable_rounds
        report["status"] = (
            "complete" if stable_rounds >= int(settings["stable_top_rounds"]) else "client_limit"
        )
    except KeyboardInterrupt:
        report["status"] = "partial"
        report["error"] = "interrupted"
        raise
    except Exception as error:
        report["status"] = "partial"
        report["error"] = str(error)
        raise
    finally:
        if original_scroll is not None:
            try:
                scroll_message_history(float(original_scroll), config["application_names"])
                report["restored_scroll"] = original_scroll
            except Exception as restore_error:
                report["restore_error"] = str(restore_error)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist_report(report)
    return report


def load_current_to_top(
    config: dict,
    expected_conversation: dict = None,
    initial_snapshot: dict = None,
) -> dict:
    initialize()
    settings = config["history_scan"]
    original_scroll = get_message_scroll(config["application_names"])
    report = {
        "run_id": f"topload-{datetime.now().strftime('%Y%m%d-%H%M%S')}",
        "mode": "current_conversation_fast_top_load",
        "original_scroll": original_scroll,
        "started_at": datetime.now(timezone.utc).isoformat(),
        "status": "running",
        "rounds": [],
        "captures": [],
        "safety_mode": "no_outbound_communication",
    }
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = RUNS_DIR / f"{report['run_id']}.json"
    report["report_path"] = str(report_path)
    _persist_report(report)
    stable = 0
    did_scroll = False
    try:
        baseline = {"eligible": False, "rows": []}
        if expected_conversation and expected_conversation.get("id"):
            try:
                baseline = conversation_incremental_baseline(expected_conversation["id"])
            except Exception:
                baseline = {"eligible": False, "rows": []}
        if baseline["eligible"]:
            if initial_snapshot and initial_snapshot.get("extracted") is not None:
                path = initial_snapshot.get("path", "selection-probe")
                extracted = initial_snapshot["extracted"]
            else:
                path, payload = inspect(
                    config["application_names"],
                    config["accessibility_max_depth"],
                    config["accessibility_max_children"],
                    current_conversation_only=True,
                )
                extracted = extract_current_conversation(payload, str(path))
            extracted = _bind_expected_conversation(extracted, expected_conversation)
            if _has_gapless_tail_overlap(baseline["rows"], extracted["messages"]):
                capture = _capture(report, extracted, path, original_scroll, incremental_tail=True)
                report["incremental_short_circuit"] = True
                report["incremental_stop_round"] = 0
                report["conversation_id"] = extracted["conversation"]["id"]
                report["verified_conversation"] = extracted["conversation"]
                report["inserted_message_ids"] = list(
                    (capture.get("merge") or {}).get("inserted_message_ids") or []
                )
                report["final_message_count"] = capture["message_count"]
                report["stable_rounds"] = 0
                report["status"] = "complete"
                return report

        def advance(round_index, stable):
            nonlocal did_scroll
            before = get_message_scroll(config["application_names"])
            did_scroll = True
            scroll_message_history(0.0, config["application_names"])
            after, loaded = _wait_for_top_settle(
                config["application_names"],
                float(settings["top_load_seconds"]),
                float(settings["fast_top_epsilon"]),
                stable,
            )
            report["rounds"].append(
                {
                    "round": round_index + 1,
                    "before": before,
                    "after_wait": after,
                    "history_loaded": loaded,
                }
            )
            _persist_report(report)
            return after, loaded

        for round_index, _, loaded, stable, _ in walk_history(
            int(settings["fast_top_max_rounds"]), int(settings["fast_top_stable_rounds"]), advance
        ):
            if loaded and baseline["eligible"]:
                probe_path, probe_payload = inspect(
                    config["application_names"],
                    config["accessibility_max_depth"],
                    config["accessibility_max_children"],
                    current_conversation_only=True,
                )
                probe_extracted = extract_current_conversation(probe_payload, str(probe_path))
                probe_extracted = _bind_expected_conversation(
                    probe_extracted, expected_conversation
                )
                if _has_gapless_tail_overlap(baseline["rows"], probe_extracted["messages"]):
                    capture = _capture(
                        report,
                        probe_extracted,
                        probe_path,
                        0.0,
                        incremental_tail=True,
                    )
                    report["incremental_short_circuit"] = True
                    report["incremental_stop_round"] = round_index + 1
                    report["conversation_id"] = probe_extracted["conversation"]["id"]
                    report["verified_conversation"] = probe_extracted["conversation"]
                    report["inserted_message_ids"] = list(
                        (capture.get("merge") or {}).get("inserted_message_ids") or []
                    )
                    report["final_message_count"] = capture["message_count"]
                    report["stable_rounds"] = stable
                    report["status"] = "complete"
                    return report
        path, payload = inspect(
            config["application_names"],
            config["accessibility_max_depth"],
            config["accessibility_max_children"],
            current_conversation_only=True,
        )
        extracted = extract_current_conversation(payload, str(path))
        if expected_conversation:
            extracted = _bind_expected_conversation(extracted, expected_conversation)
        capture = _capture(report, extracted, path, 0.0)
        report["conversation_id"] = extracted["conversation"]["id"]
        report["verified_conversation"] = extracted["conversation"]
        report["inserted_message_ids"] = list(
            (capture.get("merge") or {}).get("inserted_message_ids") or []
        )
        report["final_message_count"] = capture["message_count"]
        report["stable_rounds"] = stable
        report["status"] = (
            "complete" if stable >= int(settings["fast_top_stable_rounds"]) else "client_limit"
        )
    except KeyboardInterrupt:
        report["status"] = "partial"
        report["error"] = "interrupted"
        raise
    except Exception as error:
        report["status"] = "partial"
        report["error"] = str(error)
        raise
    finally:
        if did_scroll and report.get("error") != "interrupted":
            try:
                scroll_message_history(original_scroll, config["application_names"])
                report["restored_scroll"] = original_scroll
            except Exception as restore_error:
                report["restore_error"] = str(restore_error)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist_report(report)
    return report


def _has_gapless_tail_overlap(existing_rows: list, snapshot_messages: list) -> bool:
    """Require >= 4 contiguous tail matches with compatible timestamps before skipping scroll."""
    return (
        tail_anchor(
            existing_rows,
            snapshot_messages,
            key=lambda m: (m["message_type"], m["content"]),
            compatible=_baseline_timestamps_compatible,
        )
        is not None
    )


def _baseline_timestamps_compatible(existing: dict, incoming: dict) -> bool:
    existing_ctx = existing.get("time_context")
    incoming_ctx = incoming.get("time_context")
    if existing_ctx and incoming_ctx:
        return existing_ctx == incoming_ctx
    existing_sent = existing.get("sent_at")
    incoming_sent = incoming.get("sent_at")
    if existing_sent and incoming_sent:
        return str(existing_sent)[:16] == str(incoming_sent)[:16]
    return True


def _wait_for_top_settle(
    app_names: list,
    max_wait: float,
    epsilon: float,
    stable_count: int,
) -> tuple[float, bool]:
    """Poll scrollbar deflection early instead of unconditionally sleeping full top_load_seconds."""
    if max_wait <= 0:
        after = get_message_scroll(app_names)
        return after, after > epsilon
    budget = min(max_wait, 0.8 if stable_count == 0 else 0.4)
    step = min(0.2, budget)
    deadline = time.monotonic() + budget
    after = 0.0
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        time.sleep(min(step, remaining))
        after = get_message_scroll(app_names)
        if after > epsilon:
            return after, True
    return after, False


def _bind_expected_conversation(extracted: dict, expected: dict) -> dict:
    actual_title = " ".join(extracted["conversation"]["title"].split()).casefold()
    expected_title = " ".join(expected["title"].split()).casefold()
    if actual_title != expected_title:
        raise RuntimeError("selected conversation title mismatch")
    if expected.get("identity_ambiguous") and (
        not expected.get("subtitle")
        or extracted["conversation"].get("subtitle") != expected["subtitle"]
    ):
        raise RuntimeError("ambiguous conversation identity")
    extracted["conversation"] = {**extracted["conversation"], "id": expected["id"]}
    occurrences = {}
    for message in extracted["messages"]:
        message["conversation_id"] = expected["id"]
        key = (
            message["content"],
            message["message_type"],
            message["direction"],
            message.get("time_context"),
            message.get("source_row"),
        )
        occurrences[key] = occurrences.get(key, 0) + 1
        identity = json.dumps(
            [
                expected["id"],
                *key,
                occurrences[key],
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        message["id"] = "sha256:" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return extracted


def _inspect_capture(report, config, requested_position):
    path, payload = inspect(
        config["application_names"],
        config["accessibility_max_depth"],
        config["accessibility_max_children"],
        current_conversation_only=True,
    )
    extracted = extract_current_conversation(payload, str(path))
    if extracted["conversation"]["id"] != report["conversation_id"]:
        raise RuntimeError("selected conversation changed during history scan")
    return _capture(report, extracted, path, requested_position)


def _capture(report, extracted, snapshot_path, requested_position, incremental_tail: bool = False):
    messages = extracted["messages"]
    merge = merge_messages(messages, incremental_tail=incremental_tail)
    directory = CONVERSATIONS_DIR / extracted["conversation"]["id"]
    directory.mkdir(parents=True, exist_ok=True)
    output_path = directory / f"history-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.jsonl"
    with output_path.open("w", encoding="utf-8") as handle:
        for message in messages:
            handle.write(json.dumps(message, ensure_ascii=False) + "\n")
    sequence = [(message["message_type"], message["content"]) for message in messages]
    signature = hashlib.sha256(
        json.dumps(sequence, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    capture = {
        "requested_position": requested_position,
        "message_count": len(messages),
        "merge": merge,
        "sequence_signature": signature,
        "snapshot": str(snapshot_path),
        "jsonl": str(output_path),
    }
    report["captures"].append(capture)
    _persist_report(report)
    return capture


def _persist_report(report):
    path = report.get("report_path")
    if path:
        from pathlib import Path

        Path(path).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
