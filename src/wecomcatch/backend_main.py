"""Bundled API-only backend entrypoint for the SwiftUI application."""

import sys

from wecomcatch.gui import run


def main(argv=None) -> int:
    """Dispatch fixed local service, worker, and read-only agent entrypoints."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:2] == ["-m", "wecomcatch.cli"]:
        from wecomcatch.cli import main as cli_main

        return cli_main(arguments[2:])
    if arguments[:2] == ["-m", "wecomcatch.worker"]:
        from wecomcatch.worker import main as worker_main

        return worker_main(arguments[2:])
    if arguments[:2] == ["-m", "wecomcatch.agent_client"]:
        from wecomcatch.agent_client import main as agent_main

        return agent_main(arguments[2:])
    if arguments:
        raise RuntimeError("unsupported bundled backend arguments")
    return run(open_browser=False)


if __name__ == "__main__":
    raise SystemExit(main())
