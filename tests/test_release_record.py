import json
import plistlib
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.check_release_record import (
    REQUIRED_AUTOMATED_GATES,
    REQUIRED_DISTRIBUTION_GATES,
    REQUIRED_FORMAL_GATES,
    REQUIRED_STAGES,
    _validate_formal_compatibility,
    validate_record,
    validate_release_context,
)


def _checked_automated_gates() -> str:
    gates = (*REQUIRED_AUTOMATED_GATES, *REQUIRED_DISTRIBUTION_GATES)
    return "\n".join(f"- [x] {gate}" for gate in gates)


class ReleaseRecordTest(unittest.TestCase):
    def test_complete_privacy_safe_record_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.6.1.md"
            stages = "\n".join(f"- [x] {stage}" for stage in REQUIRED_STAGES)
            path.write_text(
                """# Synthetic release evidence

- WCG version: 0.6.1
- WCG commit: abcdef1
- Student Track version: 1.1.4
- Protocol conformance: passed
- Signing Team ID: ABCDE12345
- Release class: formal

"""
                + _checked_automated_gates()
                + "\n"
                + "\n".join(f"- [x] {gate}" for gate in REQUIRED_FORMAL_GATES)
                + "\n"
                + stages,
                encoding="utf-8",
            )

            self.assertEqual([], validate_record(path))

    def test_pending_or_sensitive_record_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            path.write_text(
                """# Pending

- WCG version: 0.6.1
- WCG commit: pending
- Student Track version: 1.1.4
- Protocol conformance: pending
- [ ] 初始化
- 聊天正文: 不应记录
""",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("unchecked" in item for item in errors))
        self.assertTrue(any("聊天正文" in item for item in errors))

    def test_prerelease_allows_explicitly_pending_manual_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG commit: abcdef1
- Student Track version: 1.3.0-beta.3
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: passed
- Manual acceptance: pending
- Release class: prerelease

"""
                + _checked_automated_gates()
                + """

- [ ] 初始化
- [ ] 全量扫描
""",
                encoding="utf-8",
            )

            self.assertEqual([], validate_record(path))

    def test_prerelease_still_requires_automated_gates(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG commit: abcdef1
- Student Track version: 1.3.0-beta.3
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: passed
- Manual acceptance: pending
- Release class: prerelease

- [ ] 初始化
""",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("release gate" in item for item in errors))

    def test_prerelease_complete_requires_every_manual_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: 1.3.0-beta.3
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: passed
- Manual acceptance: complete
- Release class: prerelease

"""
                + _checked_automated_gates()
                + "\n- [ ] 初始化\n",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("manual stage" in item for item in errors))

    def test_version_tag_can_bind_source_without_self_referential_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: 1.3.0-beta.3
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: passed
- Manual acceptance: pending
- Release class: prerelease

"""
                + _checked_automated_gates(),
                encoding="utf-8",
            )

            self.assertEqual([], validate_record(path))

    def test_prerelease_must_disclose_manual_acceptance_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG commit: abcdef1
- Student Track version: 1.3.0-beta.3
- Protocol conformance: passed
""",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("Manual acceptance" in item for item in errors))

    def test_descriptive_placeholder_metadata_is_still_incomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG commit: not recorded; bind before dispatch
- Student Track version: 1.1.4
- Protocol conformance: not completed for this candidate
- Manual acceptance: pending
""",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("WCG commit" in item for item in errors))
        self.assertTrue(any("Protocol conformance" in item for item in errors))

    def test_filename_nonsense_version_and_duplicate_metadata_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "wrong-name.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: nonsense
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: probably
- Manual acceptance: pending
- Release class: prerelease
"""
                + _checked_automated_gates(),
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("duplicate metadata" in item for item in errors))
        self.assertTrue(any("Student Track version" in item for item in errors))
        self.assertTrue(any("Protocol conformance" in item for item in errors))

    def test_completed_prerelease_rejects_placeholder_run_record(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            stages = "\n".join(f"- [x] {stage}" for stage in REQUIRED_STAGES)
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: 1.3.0-beta.3
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: passed
- Manual acceptance: complete
- Release class: prerelease

"""
                + _checked_automated_gates()
                + "\n"
                + stages
                + "\n\n| 待填写 | — | — |\n",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("placeholder" in item for item in errors))

    def test_completed_record_allows_placeholder_word_in_explanatory_prose(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            stages = "\n".join(f"- [x] {stage}" for stage in REQUIRED_STAGES)
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: 1.3.0-beta.3
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: passed
- Manual acceptance: complete
- Release class: prerelease

说明：若记录未完成，应保留“待填写”字样；本合成记录已经完成。

"""
                + _checked_automated_gates()
                + "\n"
                + stages,
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertEqual([], errors)

    def test_checkout_metadata_requires_full_commits(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "0.8.0-beta.1.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: 1.3.0-beta.3
- Student Track commit: 1111111
- Protocol repository commit: 2222222
- Protocol conformance: passed
- Manual acceptance: pending
- Release class: prerelease

"""
                + _checked_automated_gates(),
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertEqual(2, sum("invalid commit metadata" in item for item in errors))

    def test_formal_context_checks_real_tag_app_version_and_signer(self):
        real_run = subprocess.run
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "build" / "WCGApp.app"
            info = app / "Contents" / "Info.plist"
            info.parent.mkdir(parents=True)
            with info.open("wb") as handle:
                plistlib.dump(
                    {
                        "WCGFullVersion": "0.8.0",
                        "CFBundleIdentifier": "local.wecomcatch.wcg",
                    },
                    handle,
                )
            (root / "pyproject.toml").write_text(
                '[project]\nname = "wecomcatch"\nversion = "0.8.0"\n', encoding="utf-8"
            )
            record = root / "0.8.0.md"
            stages = "\n".join(f"- [x] {stage}" for stage in REQUIRED_STAGES)
            record.write_text(
                """# Synthetic formal evidence

- WCG version: 0.8.0
- WCG tag: v0.8.0
- Student Track version: 1.3.0
- Student Track commit: 1111111111111111111111111111111111111111
- Protocol repository commit: 2222222222222222222222222222222222222222
- Protocol conformance: passed
- Signing Team ID: ABCDE12345
- Release class: formal

"""
                + _checked_automated_gates()
                + "\n"
                + "\n".join(f"- [x] {gate}" for gate in REQUIRED_FORMAL_GATES)
                + "\n"
                + stages,
                encoding="utf-8",
            )
            real_run(["git", "init", "-q", str(root)], check=True)
            real_run(["git", "-C", str(root), "add", "."], check=True)
            real_run(
                [
                    "git",
                    "-C",
                    str(root),
                    "-c",
                    "user.name=Synthetic",
                    "-c",
                    "user.email=synthetic@example.invalid",
                    "commit",
                    "-q",
                    "-m",
                    "synthetic",
                ],
                check=True,
            )
            real_run(["git", "-C", str(root), "tag", "v0.8.0"], check=True)

            def command(args, **kwargs):
                if args[0] == "codesign":
                    return subprocess.CompletedProcess(
                        args,
                        0,
                        stdout="",
                        stderr="Signature=adhoc\nTeamIdentifier=not set\n",
                    )
                return real_run(args, **kwargs)

            with patch("scripts.check_release_record.subprocess.run", side_effect=command):
                errors = validate_release_context(
                    record,
                    project_root=root,
                    app_path=app,
                    check_cross_repo=False,
                )

            def signed_command(args, **kwargs):
                if args[0] == "codesign":
                    return subprocess.CompletedProcess(
                        args,
                        0,
                        stdout="",
                        stderr=(
                            "Authority=Developer ID Application: Synthetic (ABCDE12345)\n"
                            "TeamIdentifier=ABCDE12345\n"
                        ),
                    )
                return real_run(args, **kwargs)

            with patch("scripts.check_release_record.subprocess.run", side_effect=signed_command):
                signed_errors = validate_release_context(
                    record,
                    project_root=root,
                    app_path=app,
                    check_cross_repo=False,
                )

        self.assertTrue(any("Developer ID Application" in item for item in errors))
        self.assertEqual(["formal release cannot skip cross-repository validation"], signed_errors)

    def test_formal_compatibility_requires_all_three_existing_protocols(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "compatibility.json"
            path.write_text('{"schemaVersion":1,"pairs":[]}', encoding="utf-8")
            errors = _validate_formal_compatibility(
                path,
                wcg_version="0.8.0",
                wcg_commit="a" * 40,
                student_track_version="1.3.0",
                student_track_commit="b" * 40,
            )

        self.assertEqual(3, len(errors))

    def test_formal_compatibility_accepts_exact_three_protocol_pair(self):
        wcg_commit = "a" * 40
        student_track_commit = "b" * 40
        pairs = []
        for protocol in (
            "wcc.student-track-file.v1 + student-track.wecom-receipt.v1",
            "student-track.wecom-draft-package.v1",
            "GET /api/integrations/wecomcatch/v1/directory",
        ):
            pairs.append(
                {
                    "protocol": protocol,
                    "status": "verified",
                    "producer": {
                        "product": "wecomcatch-gui",
                        "version": "0.8.0",
                        "commit": wcg_commit,
                    },
                    "consumer": {
                        "product": "student-track",
                        "version": "1.3.0",
                        "commit": student_track_commit,
                    },
                }
            )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "compatibility.json"
            path.write_text(
                json.dumps({"schemaVersion": 1, "pairs": pairs}),
                encoding="utf-8",
            )
            errors = _validate_formal_compatibility(
                path,
                wcg_version="0.8.0",
                wcg_commit=wcg_commit,
                student_track_version="1.3.0",
                student_track_commit=student_track_commit,
            )

        self.assertEqual([], errors)
