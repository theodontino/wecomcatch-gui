#!/usr/bin/env python3
"""Validate that a versioned, privacy-safe release record is ready to sign off."""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import subprocess
from pathlib import Path
from typing import Optional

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
    "假企微 no-send 安全烟测通过",
    "`.app` 构建与 `codesign --verify --deep --strict` 通过",
    "packaged smoke 通过，且只使用隔离运行目录和 loopback",
    "程序版本、证据文件名和预定 tag 名一致",
    "已有 v1 协议 snapshot/conformance 在精确产品提交上通过并记录",
)
REQUIRED_DISTRIBUTION_GATES = ("发布类别、预定 tag 与预期 ZIP 名称已在发布前复核",)
REQUIRED_FORMAL_GATES = ("正式 ZIP 使用连续的 Developer ID 身份签名，非 ad-hoc",)
REQUIRED_METADATA = (
    "WCG version",
    "Student Track version",
    "Protocol conformance",
    "Release class",
)
EXACT_CHECKOUT_METADATA = ("Student Track commit", "Protocol repository commit")
FORMAL_METADATA = ("Signing Team ID",)
FORBIDDEN_LABELS = ("聊天正文", "学生姓名", "家长姓名", "会话 ID", "消息 ID", "模型原文")
SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?$")
COMMIT = re.compile(r"^[0-9a-f]{40}$")
PROTOCOLS = {
    "wcc.student-track-file.v1 + student-track.wecom-receipt.v1",
    "student-track.wecom-draft-package.v1",
    "GET /api/integrations/wecomcatch/v1/directory",
}


def _metadata_is_pending(value: str) -> bool:
    normalized = value.strip().lower()
    return normalized in {"", "tbd", "pending"} or normalized.startswith(
        ("not recorded", "not completed")
    )


def _metadata_values(text: str, key: str) -> list[str]:
    return [item.strip() for item in re.findall(rf"(?m)^- {re.escape(key)}:\s*(.+)$", text)]


def _metadata(text: str, key: str) -> str:
    values = _metadata_values(text, key)
    return values[0] if len(values) == 1 else ""


def _requires_exact_checkout_metadata(version: str) -> bool:
    match = re.match(r"^(\d+)\.(\d+)\.", version)
    return bool(match and (int(match.group(1)), int(match.group(2))) >= (0, 8))


def validate_record(path: Path) -> list[str]:
    if not path.is_file():
        return [f"release record does not exist: {path}"]
    text = path.read_text(encoding="utf-8")
    errors: list[str] = []
    for key in (
        *REQUIRED_METADATA,
        *EXACT_CHECKOUT_METADATA,
        *FORMAL_METADATA,
        "WCG tag",
        "WCG commit",
    ):
        if len(_metadata_values(text, key)) > 1:
            errors.append(f"duplicate metadata: {key}")
    version = _metadata(text, "WCG version")
    prerelease = "-" in version
    if version and not SEMVER.fullmatch(version):
        errors.append("WCG version is not a supported semantic version")
    if version and path.name != f"{version}.md":
        errors.append(f"release record filename must be {version}.md")
    for key in REQUIRED_METADATA:
        value = _metadata(text, key)
        if not value or _metadata_is_pending(value):
            errors.append(f"missing completed metadata: {key}")
    if _requires_exact_checkout_metadata(version):
        for key in EXACT_CHECKOUT_METADATA:
            value = _metadata(text, key)
            if not value or _metadata_is_pending(value):
                errors.append(f"missing completed metadata: {key}")
            elif not COMMIT.fullmatch(value):
                errors.append(f"invalid commit metadata: {key}")
    student_track_version = _metadata(text, "Student Track version")
    if student_track_version and not _metadata_is_pending(student_track_version):
        if not SEMVER.fullmatch(student_track_version):
            errors.append("Student Track version is not a supported semantic version")
    conformance = _metadata(text, "Protocol conformance")
    if conformance and not _metadata_is_pending(conformance):
        if not conformance.strip().lower().startswith("passed"):
            errors.append("Protocol conformance must record a passed result")
    release_class = _metadata(text, "Release class")
    expected_class = "prerelease" if prerelease else "formal"
    if release_class and release_class != expected_class:
        errors.append(f"Release class must be {expected_class}")
    source_tag = _metadata(text, "WCG tag")
    source_commit = _metadata(text, "WCG commit")
    expected_tag = f"v{version}" if version else ""
    if source_tag:
        if source_tag != expected_tag:
            errors.append(f"WCG tag does not match version: expected {expected_tag}")
    elif not source_commit or _metadata_is_pending(source_commit):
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
            if re.search(r"(?m)^\|\s*待填写\s*\|", text):
                errors.append("completed prerelease record still contains placeholder evidence")
    else:
        for key in FORMAL_METADATA:
            value = _metadata(text, key)
            if not value or _metadata_is_pending(value):
                errors.append(f"missing completed metadata: {key}")
        for gate in REQUIRED_FORMAL_GATES:
            if f"- [x] {gate}" not in text:
                errors.append(f"formal release gate is not signed off: {gate}")
        for stage in REQUIRED_STAGES:
            if f"- [x] {stage}" not in text:
                errors.append(f"manual stage is not signed off: {stage}")
        if re.search(r"(?m)^- \[ \] ", text):
            errors.append("release record still contains unchecked items")
        if re.search(r"(?m)^\|\s*待填写\s*\|", text):
            errors.append("formal release record still contains placeholder evidence")
    for label in FORBIDDEN_LABELS:
        if re.search(rf"(?mi)^.*{re.escape(label)}\s*[:：]", text):
            errors.append(f"release record must not contain a {label} field")
    return errors


def _run_git(root: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(root), *arguments],
        text=True,
        capture_output=True,
        check=False,
    )


def _git_head(root: Path) -> Optional[str]:
    result = _run_git(root, "rev-parse", "HEAD")
    return result.stdout.strip() if result.returncode == 0 else None


def _git_is_dirty(root: Path) -> bool:
    result = _run_git(root, "status", "--porcelain")
    return result.returncode != 0 or bool(result.stdout.strip())


def _read_project_version(project_root: Path) -> str:
    path = project_root / "pyproject.toml"
    if not path.is_file():
        return ""
    match = re.search(r'(?m)^version = "([^"]+)"$', path.read_text(encoding="utf-8"))
    return match.group(1) if match else ""


def _read_student_track_version(student_track_root: Path) -> str:
    path = student_track_root / "package.json"
    if not path.is_file():
        return ""
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("version") or "")
    except (OSError, ValueError, TypeError):
        return ""


def _commit_matches(recorded: str, actual: Optional[str]) -> bool:
    return bool(recorded and actual and recorded == actual)


def _validate_formal_compatibility(
    compatibility_path: Path,
    *,
    wcg_version: str,
    wcg_commit: str,
    student_track_version: str,
    student_track_commit: str,
) -> list[str]:
    if not compatibility_path.is_file():
        return ["protocol compatibility matrix is missing"]
    try:
        payload = json.loads(compatibility_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return ["protocol compatibility matrix is invalid"]
    if (
        not isinstance(payload, dict)
        or payload.get("schemaVersion") != 1
        or not isinstance(payload.get("pairs"), list)
    ):
        return ["protocol compatibility matrix is invalid"]
    matched = set()
    for item in payload["pairs"]:
        if not isinstance(item, dict):
            continue
        if item.get("status") not in {"verified", "released"}:
            continue
        endpoints = [item.get("producer") or {}, item.get("consumer") or {}]
        by_product = {endpoint.get("product"): endpoint for endpoint in endpoints}
        wcg = by_product.get("wecomcatch-gui") or {}
        student_track = by_product.get("student-track") or {}
        if (
            wcg.get("version") == wcg_version
            and wcg.get("commit") == wcg_commit
            and student_track.get("version") == student_track_version
            and student_track.get("commit") == student_track_commit
        ):
            matched.add(item.get("protocol"))
    missing = sorted(PROTOCOLS - matched)
    return [f"protocol compatibility matrix is missing: {item}" for item in missing]


def validate_release_context(
    path: Path,
    *,
    project_root: Path,
    app_path: Path,
    student_track_root: Optional[Path] = None,
    protocol_root: Optional[Path] = None,
    check_cross_repo: bool = True,
) -> list[str]:
    """Bind the human record to the checkout and app that were actually verified."""
    if not path.is_file():
        return [f"release record does not exist: {path}"]
    text = path.read_text(encoding="utf-8")
    version = _metadata(text, "WCG version")
    prerelease = "-" in version
    errors: list[str] = []

    project_version = _read_project_version(project_root)
    if project_version != version:
        errors.append(
            f"project version does not match release record: {project_version or 'missing'}"
        )
    wcg_head = _git_head(project_root)
    if _git_is_dirty(project_root):
        errors.append("WCG checkout is not clean")
    tag = _metadata(text, "WCG tag")
    tag_result = _run_git(project_root, "rev-parse", f"refs/tags/{tag}^{{commit}}") if tag else None
    tag_commit = tag_result.stdout.strip() if tag_result and tag_result.returncode == 0 else ""
    if not tag_commit:
        errors.append("release tag does not exist in the WCG checkout")
    elif tag_commit != wcg_head:
        errors.append("release tag does not point at the checked-out WCG commit")

    info_plist = app_path / "Contents" / "Info.plist"
    if not info_plist.is_file():
        errors.append("release app Info.plist is missing")
    else:
        try:
            with info_plist.open("rb") as handle:
                app_metadata = plistlib.load(handle)
        except (OSError, ValueError, TypeError):
            errors.append("release app Info.plist is invalid")
        else:
            if app_metadata.get("WCGFullVersion") != version:
                errors.append("release app version does not match release record")
            if app_metadata.get("CFBundleIdentifier") != "local.wecomcatch.wcg":
                errors.append("release app bundle identifier is unexpected")
    signature = subprocess.run(
        ["codesign", "-dv", "--verbose=4", str(app_path)],
        text=True,
        capture_output=True,
        check=False,
    )
    signature_output = f"{signature.stdout}\n{signature.stderr}"
    if signature.returncode != 0:
        errors.append("release app signature cannot be inspected")
    elif not prerelease:
        if (
            "Signature=adhoc" in signature_output
            or "Authority=Developer ID Application:" not in signature_output
        ):
            errors.append("formal release app is not signed with Developer ID Application")
        team_match = re.search(r"(?m)^TeamIdentifier=(.+)$", signature_output)
        if not team_match or team_match.group(1).strip() in {"", "not set"}:
            errors.append("formal release app does not have a signing TeamIdentifier")
        elif team_match.group(1).strip() != _metadata(text, "Signing Team ID"):
            errors.append("formal release signing TeamIdentifier does not match release record")

    if not check_cross_repo:
        if not prerelease:
            errors.append("formal release cannot skip cross-repository validation")
        return errors
    if student_track_root is None or protocol_root is None:
        errors.append("cross-repository release context is missing")
        return errors
    student_track_version = _read_student_track_version(student_track_root)
    student_track_head = _git_head(student_track_root)
    protocol_head = _git_head(protocol_root)
    if student_track_version != _metadata(text, "Student Track version"):
        errors.append("Student Track checkout version does not match release record")
    if not _commit_matches(_metadata(text, "Student Track commit"), student_track_head):
        errors.append("Student Track checkout commit does not match release record")
    if not _commit_matches(_metadata(text, "Protocol repository commit"), protocol_head):
        errors.append("protocol checkout commit does not match release record")
    if _git_is_dirty(student_track_root):
        errors.append("Student Track checkout is not clean")
    if _git_is_dirty(protocol_root):
        errors.append("protocol checkout is not clean")
    if not prerelease and wcg_head and student_track_head:
        errors.extend(
            _validate_formal_compatibility(
                protocol_root / "compatibility.json",
                wcg_version=version,
                wcg_commit=wcg_head,
                student_track_version=student_track_version,
                student_track_commit=student_track_head,
            )
        )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("record", type=Path)
    parser.add_argument("--project-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--app", type=Path, default=Path("build/wcg-app/WCGApp.app"))
    parser.add_argument("--student-track", type=Path, default=Path("../student-track"))
    parser.add_argument(
        "--protocol-repo", type=Path, default=Path("../student-track-wcg-protocols")
    )
    parser.add_argument("--skip-cross-repo", action="store_true")
    args = parser.parse_args()
    errors = validate_record(args.record)
    if not errors:
        errors.extend(
            validate_release_context(
                args.record,
                project_root=args.project_root.resolve(),
                app_path=args.app.resolve(),
                student_track_root=args.student_track.resolve(),
                protocol_root=args.protocol_repo.resolve(),
                check_cross_repo=not args.skip_cross_repo,
            )
        )
    if errors:
        for error in errors:
            print(f"release-check: {error}")
        return 1
    print(f"release-check: version-specific release evidence is valid: {args.record}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
