import json
from pathlib import Path

from .database import connect, initialize
from .paths import EXPORTS_DIR


def export_conversation(conversation_id: str) -> dict:
    initialize()
    with connect() as connection:
        conversation = connection.execute(
            "SELECT id, title, archive_status FROM conversation_current_state WHERE id=?",
            (conversation_id,),
        ).fetchone()
        if conversation is None:
            raise RuntimeError("conversation not found")
        messages = connection.execute(
            """
            SELECT id, sent_at, time_context, sender, direction, message_type,
                   content, confidence, source_row
            FROM messages WHERE conversation_id=?
            ORDER BY sequence_order, source_row, created_at
            """,
            (conversation_id,),
        ).fetchall()
    directory = EXPORTS_DIR / "conversations" / conversation_id
    directory.mkdir(parents=True, exist_ok=True)
    jsonl_path = directory / "messages.jsonl"
    markdown_path = directory / "archive.md"
    with jsonl_path.open("w", encoding="utf-8") as handle:
        for row in messages:
            handle.write(json.dumps(dict(row), ensure_ascii=False) + "\n")

    lines = [
        f"# {conversation['title']}",
        "",
        f"- Conversation ID: `{conversation_id}`",
        f"- Archive status: `{conversation['archive_status']}`",
        f"- Message records: {len(messages)}",
        "",
        "## Transcript",
        "",
    ]
    current_context = None
    labels = {"outgoing": "Me", "incoming": "Other", "unknown": "Unknown"}
    for row in messages:
        context = row["time_context"]
        if context and context != current_context:
            lines.extend([f"### {context}", ""])
            current_context = context
        label = labels.get(row["direction"], row["direction"] or "Unknown")
        content = row["content"].replace("\n", "  \n")
        lines.append(f"- **{label}**: {content}")
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {
        "conversation_id": conversation_id,
        "message_count": len(messages),
        "jsonl": str(jsonl_path),
        "markdown": str(markdown_path),
    }


def export_completed() -> list:
    initialize()
    with connect() as connection:
        ids = [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM conversation_current_state WHERE archive_status IN ('complete', 'client_limit') AND is_filtered = 0 ORDER BY id"
            ).fetchall()
        ]
    return [export_conversation(conversation_id) for conversation_id in ids]


def refresh_time_context_from_captures() -> dict:
    initialize()
    candidates = sorted(Path(EXPORTS_DIR.parent / "conversations").glob("*/history-*.jsonl"))
    candidates += sorted(Path(EXPORTS_DIR.parent / "conversations").glob("*/snapshot-*.jsonl"))
    updates = 0
    with connect() as connection:
        for path in candidates:
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line:
                    continue
                message = json.loads(line)
                context = message.get("time_context")
                source_row = message.get("source_row")
                if context and source_row is not None:
                    cursor = connection.execute(
                        """
                        UPDATE messages SET time_context=?
                        WHERE conversation_id=? AND source_row=?
                          AND (time_context IS NULL OR time_context='')
                        """,
                        (context, message["conversation_id"], source_row),
                    )
                    updates += cursor.rowcount
    return {"capture_files": len(candidates), "updated_messages": updates}
