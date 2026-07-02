import unittest
from pathlib import Path
from subprocess import CompletedProcess, TimeoutExpired
from tempfile import TemporaryDirectory
from unittest.mock import patch

from wecomcatch.openclaw import _find_text, summarize_archive


class OpenClawTest(unittest.TestCase):
    def test_extracts_nested_text(self):
        self.assertEqual("summary", _find_text({"result": {"content": "summary"}}))

    def test_summarize_retries_after_nonzero_exit(self):
        failed = CompletedProcess(args=[], returncode=1, stdout="", stderr="busy")
        succeeded = CompletedProcess(
            args=[],
            returncode=0,
            stdout='{"result":{"content":"summary"}}',
            stderr="",
        )
        with TemporaryDirectory() as directory, \
             patch("wecomcatch.openclaw.subprocess.run",
                   side_effect=[failed, succeeded]) as run, \
             patch("wecomcatch.openclaw.time.sleep") as sleep:
            archive = Path(directory) / "archive.md"
            output = Path(directory) / "summary.md"
            archive.write_text("chat text", encoding="utf-8")

            result = summarize_archive(str(archive), str(output), {
                "enabled": True,
                "command": ["openclaw"],
                "max_retries": 2,
            })

            self.assertEqual(str(output), result["output"])
            self.assertEqual(2, result["attempts"])
            self.assertEqual("summary\n", output.read_text(encoding="utf-8"))

        self.assertEqual(2, run.call_count)
        sleep.assert_called_once()

    def test_summarize_reports_timeout(self):
        with TemporaryDirectory() as directory, \
             patch("wecomcatch.openclaw.subprocess.run",
                   side_effect=TimeoutExpired(cmd=["openclaw"], timeout=5)), \
             patch("wecomcatch.openclaw.time.sleep"):
            archive = Path(directory) / "archive.md"
            output = Path(directory) / "summary.md"
            archive.write_text("chat text", encoding="utf-8")

            with self.assertRaisesRegex(RuntimeError, "timed out after 5s"):
                summarize_archive(str(archive), str(output), {
                    "enabled": True,
                    "command": ["openclaw"],
                    "max_retries": 1,
                    "timeout_seconds": 5,
                })


if __name__ == "__main__":
    unittest.main()
