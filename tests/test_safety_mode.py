import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import config


class SafetyModeConfigTest(unittest.TestCase):
    def test_rejects_disabling_communication_guard(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            example = root / "example.json"
            local = root / "local.json"
            example.write_text(
                json.dumps({"safety_mode": "no_outbound_communication"}),
                encoding="utf-8",
            )
            local.write_text(json.dumps({"safety_mode": "unsafe"}), encoding="utf-8")
            with patch.object(config, "EXAMPLE_CONFIG_PATH", example), patch.object(
                config, "CONFIG_PATH", local
            ):
                with self.assertRaisesRegex(RuntimeError, "safety_mode"):
                    config.load_config()

    def test_ignores_historical_openclaw_local_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            example = root / "example.json"
            local = root / "local.json"
            example.write_text(
                json.dumps({"safety_mode": "no_outbound_communication"}),
                encoding="utf-8",
            )
            local.write_text(
                json.dumps({"openclaw": {"enabled": True}}), encoding="utf-8"
            )
            with patch.object(config, "EXAMPLE_CONFIG_PATH", example), patch.object(
                config, "CONFIG_PATH", local
            ):
                self.assertNotIn("openclaw", config.load_config())


if __name__ == "__main__":
    unittest.main()
