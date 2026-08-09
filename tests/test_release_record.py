import tempfile
import unittest
from pathlib import Path

from scripts.check_release_record import REQUIRED_STAGES, validate_record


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
