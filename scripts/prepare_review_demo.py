#!/usr/bin/env python3
"""Prepare an isolated, explicitly synthetic candidate-review runtime."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

SOURCE_ID = "synthetic-review"
SEGMENT_IDS = ["synthetic-segment-a", "synthetic-segment-b"]
MARKER_NAME = "synthetic-review-demo.json"


def configure_environment(root: Path) -> None:
    for name, value in {
        "WECOMCATCH_RUNTIME_DIR": root / "runtime",
        "WECOMCATCH_GUI_DATABASE_PATH": root / "runtime/gui.sqlite3",
        "WECOMCATCH_SEMANTIC_DATABASE_PATH": root / "runtime/semantic.sqlite3",
        "WECOMCATCH_CONFIG_PATH": root / "config.local.json",
        "WECOMCATCH_ST_EXCHANGE_ROOT": root / "student-track-exchange",
        "WECOMCATCH_BUILD_DIR": root / "build",
    }.items():
        os.environ[name] = str(value)


def prepare(root: Path, archive_copy: Path | None = None) -> dict:
    if not root.is_absolute():
        raise ValueError("data root must be absolute")
    root = root.resolve()
    if root.exists() and (not root.is_dir() or any(root.iterdir())):
        raise ValueError("data root must be new or empty; existing data is never reset")
    if archive_copy is not None:
        archive_copy = archive_copy.resolve(strict=True)
        if not archive_copy.is_file() or root == archive_copy or root in archive_copy.parents:
            raise ValueError("archive copy must be an existing file outside the data root")
    root.mkdir(parents=True, exist_ok=True)
    configure_environment(root)
    (root / "runtime").mkdir()
    config = {
        "safety_mode": "no_outbound_communication",
        "source_profile": {
            "id": SOURCE_ID,
            "label": "合成演练数据",
            "account_label": "synthetic",
        },
    }
    (root / "config.local.json").write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    if archive_copy is not None:
        with closing(sqlite3.connect(archive_copy.as_uri() + "?mode=ro", uri=True)) as source:
            with closing(sqlite3.connect(root / "runtime/archive.sqlite3")) as destination:
                source.backup(destination)

    # Environment is deliberately established before importing path constants.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from wecomcatch import database, gui_database, message_packages

    database.initialize()
    gui_database.initialize_gui_database()
    directory = {
        "version": "synthetic-directory-v1",
        "source": "synthetic-demo",
        "scope": {},
        "students": [],
        "classes": [],
        "semesters": [],
        "sessions": [],
    }
    gui_database.save_directory_snapshot(directory)
    gui_database.save_setting("studentTrack", {"enabled": False, "baseUrl": ""})
    gui_database.save_setting("model", {"cloudModelEnabled": False})
    gui_database.save_setting(
        "syntheticWorkflow",
        {
            "sourceId": SOURCE_ID,
            "segmentIds": SEGMENT_IDS,
        },
    )
    conversations = [
        {
            "id": f"synthetic-conversation-{suffix}",
            "title": f"合成演练会话 {suffix.upper()}",
            "subtitle": "合成演练；不代表真实业务记录",
            "identity_hint": f"synthetic-{suffix}",
            "row_index": index,
            "archive_filter": {"excluded": False},
        }
        for index, suffix in enumerate(("a", "b"), 1)
    ]
    database.record_scan(conversations, "synthetic-review-scan")
    # record_scan uses the current clock. Date only our fixture rows back to
    # the copied archive's historical clock so evidence freshness stays honest.
    archive_time = "2026-09-06T00:18:00+00:00"
    conversation_ids = [conversation["id"] for conversation in conversations]
    with database.connect() as connection:
        connection.executemany(
            "UPDATE conversation_registry SET first_seen_at=? WHERE registry_id=?",
            [(archive_time, identifier) for identifier in conversation_ids],
        )
        connection.executemany(
            "UPDATE conversation_observations SET observed_at=? WHERE registry_id=? "
            "AND scan_id='synthetic-review-scan'",
            [(archive_time, identifier) for identifier in conversation_ids],
        )
        connection.executemany(
            "UPDATE conversation_archive_log SET transitioned_at=? WHERE registry_id=?",
            [(archive_time, identifier) for identifier in conversation_ids],
        )
    for suffix, segment_id in zip(("a", "b"), SEGMENT_IDS):
        conversation_id = f"synthetic-conversation-{suffix}"
        messages = [
            {
                "id": f"synthetic-message-{suffix}-{index}",
                "conversation_id": conversation_id,
                "sent_at": f"2026-09-06T08:{14 + index:02d}:00+08:00",
                "time_context": "2026-09-06",
                "sender": "合成演练参与者",
                "direction": direction,
                "message_type": "text",
                "content": f"合成演练 {suffix.upper()}：{content}",
                "source_snapshot": "synthetic-review.json",
                "source_row": index,
                "confidence": 1.0,
                "extracted_at": "2026-09-06T08:18:00+08:00",
            }
            for index, (direction, content) in enumerate(
                [
                    ("incoming" if suffix == "a" else "unknown", "请复核这条虚构反馈。"),
                    ("outgoing" if suffix == "a" else "unknown", "这条内容只用于本地中转演练。"),
                ],
                1,
            )
        ]
        database.merge_messages(messages)
        with database.connect() as connection:
            connection.executemany(
                "UPDATE messages SET created_at=? WHERE id=? AND conversation_id=?",
                [(archive_time, message["id"], conversation_id) for message in messages],
            )
        package = message_packages.load_archived_message_package(
            [message["id"] for message in messages], conversation_id, source_id=SOURCE_ID
        )
        package["id"] = segment_id
        gui_database.save_triage_segment(
            package,
            {
                "decision": "student_related",
                "studentNames": [],
                "relevantMessageIds": [message["id"] for message in messages],
                "reasonCodes": ["synthetic_review_demo"],
                "classifier": "synthetic-demo",
            },
            directory,
            override_status="ready_delivery",
        )
    metadata = {
        "format": "wcg.synthetic-review-demo.v1",
        "sourceId": SOURCE_ID,
        "segmentIds": SEGMENT_IDS,
    }
    (root / MARKER_NAME).write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return {**metadata, "candidateCount": 2, "syntheticMessageCount": 4}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--archive-copy", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(prepare(args.data_root, args.archive_copy), ensure_ascii=False))
    except (ValueError, OSError, sqlite3.Error):
        print("Demo preparation refused or failed; existing data was not reset.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
