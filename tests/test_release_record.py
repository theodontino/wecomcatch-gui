import tempfile
import unittest
from pathlib import Path

from scripts.check_release_record import (
    REQUIRED_AUTOMATED_GATES,
    REQUIRED_DISTRIBUTION_GATES,
    REQUIRED_FORMAL_GATES,
    REQUIRED_STAGES,
    validate_record,
)


def _checked_automated_gates() -> str:
    gates = (*REQUIRED_AUTOMATED_GATES, *REQUIRED_DISTRIBUTION_GATES)
    return "\n".join(f"- [x] {gate}" for gate in gates)


class ReleaseRecordTest(unittest.TestCase):
    def test_complete_privacy_safe_record_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.md"
            stages = "\n".join(f"- [x] {stage}" for stage in REQUIRED_STAGES)
            path.write_text(
                """# Synthetic release evidence

- WCG version: 0.6.1
- WCG commit: abcdef1
- Student Track version: 1.1.4
- Protocol conformance: passed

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
            path = Path(directory) / "record.md"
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
            path = Path(directory) / "record.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG commit: abcdef1
- Student Track version: 1.3.0-beta.3
- Protocol conformance: passed
- Manual acceptance: pending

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
            path = Path(directory) / "record.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG commit: abcdef1
- Student Track version: 1.3.0-beta.3
- Protocol conformance: passed
- Manual acceptance: pending

- [ ] 初始化
""",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("release gate" in item for item in errors))

    def test_prerelease_complete_requires_every_manual_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: 1.3.0-beta.3
- Protocol conformance: passed
- Manual acceptance: complete

"""
                + _checked_automated_gates()
                + "\n- [ ] 初始化\n",
                encoding="utf-8",
            )

            errors = validate_record(path)

        self.assertTrue(any("manual stage" in item for item in errors))

    def test_version_tag_can_bind_source_without_self_referential_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "record.md"
            path.write_text(
                """# Synthetic prerelease evidence

- WCG version: 0.8.0-beta.1
- WCG tag: v0.8.0-beta.1
- Student Track version: 1.3.0-beta.3
- Protocol conformance: passed
- Manual acceptance: pending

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
