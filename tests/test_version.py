import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import __version__, gui_database
from wecomcatch.gui_api import create_app


class VersionConsistencyTest(unittest.TestCase):
    def test_all_runtime_and_package_versions_match(self):
        root = Path(__file__).resolve().parents[1]
        project_text = (root / "pyproject.toml").read_text(encoding="utf-8")
        project_version = re.search(r'(?m)^version = "([^"]+)"$', project_text).group(1)
        self.assertEqual("0.8.0-beta.1", __version__)
        self.assertEqual(__version__, project_version)
        build_script = (root / "macos" / "scripts" / "build_app.sh").read_text(encoding="utf-8")
        self.assertIn("WCGBuildTime", build_script)
        self.assertIn("WCG_BUILD_TIME", build_script)
        self.assertFalse((root / "web").exists(), "active WebUI tree must not return")
        self.assertFalse(
            (root / "legacy" / "webui").exists(),
            "removed legacy WebUI tree must not return",
        )
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(
                gui_database,
                "GUI_DATABASE_PATH",
                Path(directory) / "gui.sqlite3",
            ),
        ):
            self.assertEqual(__version__, create_app().version)

    def test_python_floor_matches_ruff_and_ci(self):
        root = Path(__file__).resolve().parents[1]
        project_text = (root / "pyproject.toml").read_text(encoding="utf-8")
        workflow_text = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

        requires_python = re.search(r'(?m)^requires-python = "([^"]+)"$', project_text).group(1)
        ruff_target = re.search(r'(?m)^target-version = "([^"]+)"$', project_text).group(1)
        ci_python = re.search(r"(?m)^\s+python-version: '([^']+)'$", workflow_text).group(1)

        self.assertEqual(">=3.9", requires_python)
        self.assertEqual("py39", ruff_target)
        self.assertEqual("3.9", ci_python)


if __name__ == "__main__":
    unittest.main()
