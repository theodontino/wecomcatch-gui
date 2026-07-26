import hashlib
import json
import time
from datetime import datetime, timezone

from .accessibility import inspect
from .database import initialize, merge_messages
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


def load_current_to_top(config: dict, expected_conversation: dict = None) -> dict:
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
    try:
        for round_index in range(int(settings["fast_top_max_rounds"])):
            before = get_message_scroll(config["application_names"])
            scroll_message_history(0.0, config["application_names"])
            time.sleep(float(settings["top_load_seconds"]))
            after = get_message_scroll(config["application_names"])
            loaded = after > float(settings["fast_top_epsilon"])
            stable = 0 if loaded else stable + 1
            report["rounds"].append(
                {
                    "round": round_index + 1,
                    "before": before,
                    "after_wait": after,
                    "history_loaded": loaded,
                }
            )
            _persist_report(report)
            if stable >= int(settings["fast_top_stable_rounds"]):
                break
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
        try:
            scroll_message_history(original_scroll, config["application_names"])
            report["restored_scroll"] = original_scroll
        except Exception as restore_error:
            report["restore_error"] = str(restore_error)
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        _persist_report(report)
    return report


def _bind_expected_conversation(extracted: dict, expected: dict) -> dict:
    actual_title = " ".join(extracted["conversation"]["title"].split()).casefold()
    expected_title = " ".join(expected["title"].split()).casefold()
    if actual_title != expected_title:
        raise RuntimeError(
            f"selected conversation title {extracted['conversation']['title']!r} "
            f"did not match {expected['title']!r}"
        )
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


def _capture(report, extracted, snapshot_path, requested_position):
    messages = extracted["messages"]
    merge = merge_messages(messages)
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
