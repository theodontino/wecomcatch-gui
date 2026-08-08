import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import gui


class NativeGuiLauncherTest(unittest.TestCase):
    def test_source_launcher_starts_swiftui_without_browser_url(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "macos").mkdir()
            (root / "macos" / "Package.swift").write_text("// synthetic\n", encoding="utf-8")
            with patch.object(gui, "PROJECT_ROOT", root), patch.dict(
                gui.os.environ, {}, clear=True
            ):
                command = gui.native_app_command()

        self.assertEqual(
            ["swift", "run", "--package-path", str(root / "macos"), "WCGApp"],
            command,
        )
        self.assertFalse(any(value.startswith("http") for value in command))


if __name__ == "__main__":
    unittest.main()
