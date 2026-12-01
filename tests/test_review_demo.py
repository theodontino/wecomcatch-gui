import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SCRIPTS = REPO / "scripts"


class ReviewDemoTest(unittest.TestCase):
    def run_script(self, name, *arguments):
        return subprocess.run(
            [sys.executable, str(SCRIPTS / name), *map(str, arguments)],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_isolated_setup_export_receipt_and_refusal(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "demo"
            source = Path(temporary) / "source.sqlite3"
            sys.path.insert(0, str(REPO / "src"))
            from wecomcatch.database import SCHEMA

            archive_time = "2026-09-06T00:18:00+00:00"
            sent_time = "2026-09-06T08:18:00+08:00"
            with sqlite3.connect(source) as connection:
                connection.executescript(SCHEMA)
                connection.execute("CREATE TABLE source_evidence (value TEXT)")
                connection.execute("INSERT INTO source_evidence VALUES ('synthetic')")
                connection.execute(
                    "INSERT INTO conversation_registry VALUES ('baseline', 'baseline', ?, 0)",
                    (archive_time,),
                )
                connection.execute(
                    "INSERT INTO conversation_observations "
                    "(scan_id,registry_id,observed_title,observed_at) "
                    "VALUES ('baseline-scan','baseline','Baseline copy',?)",
                    (archive_time,),
                )
                connection.execute(
                    "INSERT INTO conversation_archive_log "
                    "(registry_id,archive_status,last_archived_at,transitioned_at) "
                    "VALUES ('baseline','complete',?,?)",
                    (archive_time, archive_time),
                )
                connection.execute(
                    "INSERT INTO messages "
                    "(id,conversation_id,sent_at,direction,message_type,content,created_at) "
                    "VALUES ('baseline-message','baseline',?,'outgoing','text','Baseline copy',?)",
                    (sent_time, archive_time),
                )
            source_bytes = source.read_bytes()
            prepared = self.run_script(
                "prepare_review_demo.py", "--data-root", root, "--archive-copy", source
            )
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            self.assertEqual(source.read_bytes(), source_bytes)
            self.assertEqual(json.loads(prepared.stdout)["candidateCount"], 2)
            with sqlite3.connect(root / "runtime/gui.sqlite3") as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM triage_segments WHERE status='ready_delivery'"
                    ).fetchone()[0],
                    2,
                )
            with sqlite3.connect(root / "runtime/archive.sqlite3") as connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM messages WHERE direction='unknown'"
                    ).fetchone()[0],
                    2,
                )
                self.assertEqual(
                    connection.execute("SELECT value FROM source_evidence").fetchone()[0],
                    "synthetic",
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT MAX(created_at), MAX(sent_at) FROM messages"
                    ).fetchone(),
                    (archive_time, sent_time),
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT MAX(last_seen_at), MAX(last_archived_at) "
                        "FROM conversation_current_state"
                    ).fetchone(),
                    (archive_time, archive_time),
                )
            repeated = self.run_script("prepare_review_demo.py", "--data-root", root)
            self.assertEqual(repeated.returncode, 1)
            environment = dict(os.environ, PYTHONPATH=str(REPO / "src"))
            exported = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sys; from pathlib import Path; "
                    "sys.path.insert(0, 'scripts'); "
                    "from prepare_review_demo import configure_environment; "
                    "configure_environment(Path(sys.argv[1])); "
                    "from wecomcatch.handoff import publish_segment; "
                    "publish_segment('synthetic-segment-a')",
                    str(root),
                ],
                cwd=REPO,
                env=environment,
                capture_output=True,
                text=True,
            )
            self.assertEqual(exported.returncode, 0, exported.stderr)
            args = (
                "--data-root",
                root,
                "--package-id",
                "synthetic-segment-a",
                "--status",
                "accepted",
                "--outcome",
                "pending_review",
            )
            receipt = self.run_script("fake_review_receipt.py", *args)
            self.assertEqual(receipt.returncode, 0, receipt.stderr)
            receipt_root = (
                root / "student-track-exchange/v1/receipts/synthetic-review/synthetic-segment-a"
            )
            receipts = list(receipt_root.glob("*.json"))
            self.assertEqual(len(receipts), 1)
            self.assertEqual(json.loads(receipts[0].read_text())["outcome"], "pending_review")
            marker = (
                root
                / "student-track-exchange/v1/packages/synthetic-review/synthetic-segment-a.sha256"
            )
            marker.write_text("invalid\n")
            refused = self.run_script("fake_review_receipt.py", *args)
            self.assertEqual(refused.returncode, 1)
            self.assertEqual(len(list(receipt_root.glob("*.json"))), 1)


if __name__ == "__main__":
    unittest.main()
