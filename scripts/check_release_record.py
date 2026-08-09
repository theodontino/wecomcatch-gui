#!/usr/bin/env python3
"""Validate that a versioned, privacy-safe release record is ready to sign off."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

REQUIRED_STAGES = (
    "初始化",
    "全量扫描",
    "增量同步",
    "LLM triage",
    "handoff 导出",
    "Student Track 消费",
    "反馈链路验证",
)
REQUIRED_METADATA = ("WCG version", "WCG commit", "Student Track version", "Protocol conformance")
FORBIDDEN_LABELS = ("聊天正文", "学生姓名", "家长姓名", "会话 ID", "消息 ID", "模型原文")


def validate_record(path: Path) -> list[str]:
    if not path.is_file():
        return [f"release record does not exist: {path}"]
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    for key in REQUIRED_METADATA:
        match = re.search(rf"(?m)^- {re.escape(key)}:\s*(.+)$", text)
        if not match or match.group(1).strip() in {"", "TBD", "pending"}:
            errors.append(f"missing completed metadata: {key}")
    for stage in REQUIRED_STAGES:
        if f"- [x] {stage}" not in text:
            errors.append(f"manual stage is not signed off: {stage}")
    if re.search(r"(?m)^- \[ \] ", text):
        errors.append("release record still contains unchecked items")
    for label in FORBIDDEN_LABELS:
        if re.search(rf"(?mi)^.*{re.escape(label)}\s*[:：]", text):
            errors.append(f"release record must not contain a {label} field")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("record", type=Path)
    args = parser.parse_args()
    errors = validate_record(args.record)
    if errors:
        for error in errors:
            print(f"release-check: {error}")
        return 1
    print(f"release-check: manual evidence complete: {args.record}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
