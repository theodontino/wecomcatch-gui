import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import gui


class NativeGuiLauncherTest(unittest.TestCase):
    def test_api_port_defaults_to_3210_and_allows_isolated_loopback_override(self):
        with patch.dict(gui.os.environ, {}, clear=True):
            self.assertEqual(3210, gui.api_port())
        with patch.dict(gui.os.environ, {"WECOMCATCH_API_PORT": "43210"}, clear=True):
            self.assertEqual(43210, gui.api_port())

    def test_api_port_rejects_invalid_or_privileged_values(self):
        for value in ("invalid", "80", "70000"):
            with (
                self.subTest(value=value),
                patch.dict(gui.os.environ, {"WECOMCATCH_API_PORT": value}, clear=True),
            ):
                with self.assertRaises(RuntimeError):
                    gui.api_port()

    def test_source_launcher_starts_swiftui_without_browser_url(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "macos").mkdir()
            (root / "macos" / "Package.swift").write_text("// synthetic\n", encoding="utf-8")
            with (
                patch.object(gui, "PROJECT_ROOT", root),
                patch.dict(gui.os.environ, {}, clear=True),
            ):
                command = gui.native_app_command()

        self.assertEqual(
            ["swift", "run", "--package-path", str(root / "macos"), "WCGApp"],
            command,
        )
        self.assertFalse(any(value.startswith("http") for value in command))


if __name__ == "__main__":
    unittest.main()
