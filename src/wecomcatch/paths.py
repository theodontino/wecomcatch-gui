import os
from pathlib import Path


def _project_root() -> Path:
    """Resolve read-only application resources without changing source-checkout defaults."""
    source_root = Path(__file__).resolve().parents[2]
    configured = os.environ.get("WECOMCATCH_PROJECT_ROOT", "").strip()
    if not configured:
        return source_root
    candidate = Path(configured).expanduser()
    return candidate if candidate.is_absolute() else source_root / candidate


PROJECT_ROOT = _project_root()


def _path_from_env(name: str, default: Path) -> Path:
    raw_value = os.environ.get(name, "").strip()
    if not raw_value:
        return default

    configured = Path(raw_value).expanduser()
    if not configured.is_absolute():
        configured = PROJECT_ROOT / configured
    return configured


RUNTIME_DIR = _path_from_env("WECOMCATCH_RUNTIME_DIR", PROJECT_ROOT / "runtime")
BUILD_DIR = _path_from_env("WECOMCATCH_BUILD_DIR", PROJECT_ROOT / "build")
DIAGNOSTICS_DIR = RUNTIME_DIR / "diagnostics"
RUNS_DIR = RUNTIME_DIR / "runs"
JOBS_DIR = RUNTIME_DIR / "jobs"
CONVERSATIONS_DIR = RUNTIME_DIR / "conversations"
EXPORTS_DIR = RUNTIME_DIR / "exports"
DATABASE_PATH = RUNTIME_DIR / "archive.sqlite3"
GUI_DATABASE_PATH = _path_from_env("WECOMCATCH_GUI_DATABASE_PATH", RUNTIME_DIR / "gui.sqlite3")
SEMANTIC_DATABASE_PATH = _path_from_env(
    "WECOMCATCH_SEMANTIC_DATABASE_PATH", RUNTIME_DIR / "semantic.sqlite3"
)
CONFIG_PATH = _path_from_env("WECOMCATCH_CONFIG_PATH", PROJECT_ROOT / "config.local.json")
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.json"
STUDENT_TRACK_EXCHANGE_ROOT = _path_from_env(
    "WECOMCATCH_ST_EXCHANGE_ROOT",
    Path.home() / "Library" / "Application Support" / "WCC Student Track Exchange",
)
WECOM_LOCAL_DATA_ROOT = _path_from_env(
    "WECOMCATCH_WECOM_DATA_ROOT",
    Path.home()
    / "Library"
    / "Containers"
    / "com.tencent.WeWorkMac"
    / "Data"
    / "Documents"
    / "Profiles",
)


def ensure_layout() -> None:
    for path in (
        RUNTIME_DIR,
        BUILD_DIR,
        DIAGNOSTICS_DIR,
        RUNS_DIR,
        JOBS_DIR,
        CONVERSATIONS_DIR,
        EXPORTS_DIR,
        SEMANTIC_DATABASE_PATH.parent,
    ):
        path.mkdir(parents=True, exist_ok=True)
