from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = PROJECT_ROOT / "runtime"
BUILD_DIR = PROJECT_ROOT / "build"
DIAGNOSTICS_DIR = RUNTIME_DIR / "diagnostics"
RUNS_DIR = RUNTIME_DIR / "runs"
JOBS_DIR = RUNTIME_DIR / "jobs"
CONVERSATIONS_DIR = RUNTIME_DIR / "conversations"
EXPORTS_DIR = RUNTIME_DIR / "exports"
DATABASE_PATH = RUNTIME_DIR / "archive.sqlite3"
CONFIG_PATH = PROJECT_ROOT / "config.local.json"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.json"


def ensure_layout() -> None:
    for path in (
        RUNTIME_DIR,
        BUILD_DIR,
        DIAGNOSTICS_DIR,
        RUNS_DIR,
        JOBS_DIR,
        CONVERSATIONS_DIR,
        EXPORTS_DIR,
    ):
        path.mkdir(parents=True, exist_ok=True)
