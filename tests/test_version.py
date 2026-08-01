import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import __version__
from wecomcatch import gui_database
from wecomcatch.gui_api import create_app


class VersionConsistencyTest(unittest.TestCase):
    def test_all_runtime_and_package_versions_match(self):
        root = Path(__file__).resolve().parents[1]
        project_text = (root / "pyproject.toml").read_text(encoding="utf-8")
        project_version = re.search(
            r'(?m)^version = "([^"]+)"$', project_text
        ).group(1)
        web = json.loads((root / "web" / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((root / "web" / "package-lock.json").read_text(encoding="utf-8"))

        self.assertEqual("0.5.0-beta.2", __version__)
        self.assertEqual(__version__, project_version)
        self.assertEqual(__version__, web["version"])
        self.assertEqual(__version__, lock["version"])
        self.assertEqual(__version__, lock["packages"][""]["version"])
        with tempfile.TemporaryDirectory() as directory, patch.object(
            gui_database,
            "GUI_DATABASE_PATH",
            Path(directory) / "gui.sqlite3",
        ):
            self.assertEqual(__version__, create_app().version)


if __name__ == "__main__":
    unittest.main()
