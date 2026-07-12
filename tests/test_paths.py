import importlib
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from wecomcatch import paths


PATH_ENV_VARS = (
    "WECOMCATCH_RUNTIME_DIR",
    "WECOMCATCH_CONFIG_PATH",
    "WECOMCATCH_BUILD_DIR",
)


class ConfigurablePathsTest(unittest.TestCase):
    def tearDown(self):
        importlib.reload(paths)

    def test_defaults_remain_inside_project(self):
        with patch.dict(os.environ, {}, clear=False):
            for name in PATH_ENV_VARS:
                os.environ.pop(name, None)
            reloaded = importlib.reload(paths)

            self.assertEqual(reloaded.RUNTIME_DIR, reloaded.PROJECT_ROOT / "runtime")
            self.assertEqual(reloaded.CONFIG_PATH, reloaded.PROJECT_ROOT / "config.local.json")
            self.assertEqual(reloaded.BUILD_DIR, reloaded.PROJECT_ROOT / "build")

    def test_absolute_overrides_are_used(self):
        overrides = {
            "WECOMCATCH_RUNTIME_DIR": "/tmp/wecomcatch-shared-runtime",
            "WECOMCATCH_CONFIG_PATH": "/tmp/wecomcatch-shared-config.json",
            "WECOMCATCH_BUILD_DIR": "/tmp/wecomcatch-shared-build",
        }
        with patch.dict(os.environ, overrides):
            reloaded = importlib.reload(paths)

            self.assertEqual(reloaded.RUNTIME_DIR, Path(overrides["WECOMCATCH_RUNTIME_DIR"]))
            self.assertEqual(reloaded.CONFIG_PATH, Path(overrides["WECOMCATCH_CONFIG_PATH"]))
            self.assertEqual(reloaded.BUILD_DIR, Path(overrides["WECOMCATCH_BUILD_DIR"]))

    def test_relative_overrides_are_resolved_from_project_root(self):
        overrides = {
            "WECOMCATCH_RUNTIME_DIR": "shared/runtime",
            "WECOMCATCH_CONFIG_PATH": "shared/config.json",
            "WECOMCATCH_BUILD_DIR": "shared/build",
        }
        with patch.dict(os.environ, overrides):
            reloaded = importlib.reload(paths)

            self.assertEqual(reloaded.RUNTIME_DIR, reloaded.PROJECT_ROOT / "shared/runtime")
            self.assertEqual(reloaded.CONFIG_PATH, reloaded.PROJECT_ROOT / "shared/config.json")
            self.assertEqual(reloaded.BUILD_DIR, reloaded.PROJECT_ROOT / "shared/build")


if __name__ == "__main__":
    unittest.main()
