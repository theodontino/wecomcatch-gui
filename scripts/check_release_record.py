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
REQUIRED_AUTOMATED_GATES = (
    "Python 3.9、Ruff、Python tests 与 privacy 通过",
    "Swift tests 通过",
    "`.app` 构建与 `codesign --verify --deep --strict` 通过",
    "packaged smoke 通过，且只使用隔离运行目录和 loopback",
    "程序版本、证据文件名和预定 tag 名一致",
    "已有 v1 协议 snapshot/conformance 在精确产品提交上通过并记录",
)
REQUIRED_DISTRIBUTION_GATES = ("发布类别、预定 tag 与预期 ZIP 名称已在发布前复核",)
REQUIRED_FORMAL_GATES = ("正式 ZIP 使用连续的 Developer ID 身份签名，非 ad-hoc",)
REQUIRED_METADATA = ("WCG version", "Student Track version", "Protocol conformance")
FORBIDDEN_LABELS = ("聊天正文", "学生姓名", "家长姓名", "会话 ID", "消息 ID", "模型原文")


def _metadata_is_pending(value: str) -> bool:
    normalized = value.strip().lower()
    return normalized in {"", "tbd", "pending"} or normalized.startswith(
        ("not recorded", "not completed")
    )


def validate_record(path: Path) -> list[str]:
    if not path.is_file():
        return [f"release record does not exist: {path}"]
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    version_match = re.search(r"(?m)^- WCG version:\s*(.+)$", text)
    version = version_match.group(1).strip() if version_match else ""
    prerelease = "-" in version
    for key in REQUIRED_METADATA:
        match = re.search(rf"(?m)^- {re.escape(key)}:\s*(.+)$", text)
        if not match or _metadata_is_pending(match.group(1)):
            errors.append(f"missing completed metadata: {key}")
    source_tag = re.search(r"(?m)^- WCG tag:\s*(.+)$", text)
    source_commit = re.search(r"(?m)^- WCG commit:\s*(.+)$", text)
    expected_tag = f"v{version}" if version else ""
    if source_tag:
        if source_tag.group(1).strip() != expected_tag:
            errors.append(f"WCG tag does not match version: expected {expected_tag}")
    elif not source_commit or _metadata_is_pending(source_commit.group(1)):
        errors.append("missing completed source binding: WCG tag or WCG commit")
    for gate in (*REQUIRED_AUTOMATED_GATES, *REQUIRED_DISTRIBUTION_GATES):
        if f"- [x] {gate}" not in text:
            errors.append(f"release gate is not signed off: {gate}")
    if prerelease:
        acceptance = re.search(r"(?m)^- Manual acceptance:\s*(pending|complete)$", text)
        if not acceptance:
            errors.append("prerelease record must state Manual acceptance: pending or complete")
        elif acceptance.group(1) == "complete":
            for stage in REQUIRED_STAGES:
                if f"- [x] {stage}" not in text:
                    errors.append(f"manual stage is not signed off: {stage}")
    else:
        for gate in REQUIRED_FORMAL_GATES:
            if f"- [x] {gate}" not in text:
                errors.append(f"formal release gate is not signed off: {gate}")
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
    print(f"release-check: version-specific release evidence is valid: {args.record}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
