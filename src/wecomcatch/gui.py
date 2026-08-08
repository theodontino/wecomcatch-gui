"""Local API server and SwiftUI launcher entrypoint."""

import os
import subprocess
import threading
from pathlib import Path

from .paths import PROJECT_ROOT


def native_app_command() -> list[str]:
    """Return the native app command without invoking a browser or a shell."""
    configured = os.environ.get("WCG_NATIVE_APP_EXECUTABLE", "").strip()
    if configured:
        executable = Path(configured).expanduser()
        if not executable.is_file():
            raise RuntimeError("WCG_NATIVE_APP_EXECUTABLE does not exist")
        return [str(executable)]

    packaged_app = PROJECT_ROOT / "build" / "wcg-app" / "WCGApp.app"
    if packaged_app.is_dir():
        return ["open", str(packaged_app)]

    macos_root = PROJECT_ROOT / "macos"
    if not (macos_root / "Package.swift").is_file():
        raise RuntimeError("SwiftUI application sources are missing")
    return ["swift", "run", "--package-path", str(macos_root), "WCGApp"]


def launch_native_app() -> None:
    subprocess.Popen(  # noqa: S603 - fixed argv, no shell, local native UI only
        native_app_command(),
        cwd=PROJECT_ROOT,
        start_new_session=True,
    )


def run(open_browser: bool = True) -> int:
    try:
        import uvicorn
    except ImportError as error:
        raise RuntimeError("GUI dependencies are missing; run `make gui-install` first") from error

    from .gui_api import create_app

    # Keep the historical argument for CLI compatibility. In the SwiftUI era,
    # its enabled state launches the native app; `--no-browser` means API-only.
    if open_browser:
        threading.Timer(0.8, launch_native_app).start()
    uvicorn.run(
        create_app(),
        host="127.0.0.1",
        port=3210,
        log_level="info",
        access_log=False,
        server_header=False,
    )
    return 0
