"""Local GUI server entrypoint."""

import threading
import webbrowser


def run(open_browser: bool = True) -> int:
    try:
        import uvicorn
    except ImportError as error:
        raise RuntimeError(
            "GUI dependencies are missing; run `make gui-install` first"
        ) from error

    from .gui_api import create_app

    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open("http://127.0.0.1:3210")).start()
    uvicorn.run(
        create_app(),
        host="127.0.0.1",
        port=3210,
        log_level="info",
        access_log=False,
        server_header=False,
    )
    return 0
