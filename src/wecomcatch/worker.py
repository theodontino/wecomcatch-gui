"""Internal background worker. Public callers should use ``sync-start``."""

import argparse
import json
from pathlib import Path

from .batch import archive_pending
from .config import load_config
from .paths import JOBS_DIR


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="wecomcatch-worker")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--target-file", required=True)
    args = parser.parse_args(argv)

    path = Path(args.target_file).resolve()
    if path.parent != JOBS_DIR.resolve() or not path.name.endswith("-targets.json"):
        raise RuntimeError("target file must be a WeComCatch job manifest")
    payload = json.loads(path.read_text(encoding="utf-8"))
    conversation_ids = payload.get("conversation_ids")
    if not isinstance(conversation_ids, list) or not conversation_ids:
        raise RuntimeError("target manifest contains no conversations")

    report = archive_pending(
        args.limit,
        load_config(),
        conversation_ids=conversation_ids,
    )
    print(
        json.dumps(
            {
                "status": report["status"],
                "task_count": report["task_count"],
                "completed": sum(
                    item.get("status") in {"complete", "client_limit"} for item in report["tasks"]
                ),
                "failed": sum(item.get("status") == "failed" for item in report["tasks"]),
                "report": report["report_path"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
