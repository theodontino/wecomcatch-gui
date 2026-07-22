import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import control


class WeComControlLeaseTest(unittest.TestCase):
    def test_rejects_a_second_profile_while_first_holds_the_lease(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(control, "CONTROL_LOCK_PATH", Path(directory) / "control.lock"):
            with control.WeComControlLease.acquire("legacy"):
                with self.assertRaisesRegex(RuntimeError, "legacy"):
                    control.WeComControlLease.acquire("development")

    def test_releases_lease_when_context_exits(self):
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(control, "CONTROL_LOCK_PATH", Path(directory) / "control.lock"):
            with control.WeComControlLease.acquire("legacy"):
                pass
            with control.WeComControlLease.acquire("development") as lease:
                self.assertGreaterEqual(lease.descriptor, 0)
                self.assertEqual(0o600, os.stat(lease.path).st_mode & 0o777)


if __name__ == "__main__":
    unittest.main()
