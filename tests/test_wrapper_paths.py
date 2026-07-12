import os
from pathlib import Path
import subprocess
import tempfile
import unittest


WRAPPER = Path(__file__).parents[1] / "skills" / "wecomcatch-archive" / "scripts" / "wecomcatch.sh"


class WrapperPathTest(unittest.TestCase):
    def make_project(self, root: Path) -> Path:
        cli = root / "bin" / "wecomcatch"
        cli.parent.mkdir(parents=True)
        cli.write_text('#!/bin/sh\nprintf "%s|%s\\n" "$PWD" "$1"\n', encoding="utf-8")
        cli.chmod(0o755)
        return root

    def run_wrapper(self, env: dict[str, str]) -> str:
        result = subprocess.run([str(WRAPPER), "status"], env=env, text=True, capture_output=True, check=True)
        return result.stdout.strip()

    def test_environment_override_selects_project(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self.make_project(Path(directory) / "env-project")
            env = {**os.environ, "WECOMCATCH_PROJECT_ROOT": str(root)}
            self.assertEqual(self.run_wrapper(env), f"{root}|status")

    def test_plain_text_config_selects_project(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = self.make_project(home / "configured-project")
            config = home / ".config" / "wecomcatch" / "project-root"
            config.parent.mkdir(parents=True)
            config.write_text(f"{root}\n", encoding="utf-8")
            env = {key: value for key, value in os.environ.items() if key not in {"WECOMCATCH_PROJECT_ROOT", "WECOMCATCH_PROJECT_ROOT_FILE", "XDG_CONFIG_HOME"}}
            env["HOME"] = str(home)
            self.assertEqual(self.run_wrapper(env), f"{root}|status")


if __name__ == "__main__":
    unittest.main()
