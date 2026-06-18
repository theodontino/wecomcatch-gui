# Data model

SQLite stores orchestration state. Durable message content will be mirrored as
JSONL under each conversation directory so it remains portable.

## Conversation identity

Titles are not unique and may change. During discovery, a provisional identity
combines Accessibility role, title, visual position, avatar fingerprint when
available, and later a sample of message history. Ambiguous identities are
never silently merged.

Runtime conversation state is stored in three append-friendly layers:

- `conversation_registry`: stable local conversation identities.
- `conversation_observations`: one immutable observation per scan per visible conversation.
- `conversation_archive_log`: one immutable archive-state transition per status change.

Fresh databases do not create the legacy `conversations` table. A compatibility
reader can import an old database when that table is present, but all live state,
message ownership, and checkpoints use `conversation_registry`.

## Normalized message

```json
{
  "id": "sha256:...",
  "conversation_id": "local-id",
  "sent_at": "2026-06-15T10:32:00+08:00",
  "sender": "Zhang San",
  "direction": "incoming",
  "message_type": "text",
  "content": "Confirm the plan tomorrow",
  "source_image": "screens/000123.png",
  "source_region": [120, 260, 680, 350],
  "confidence": 0.96
}
```

Non-text messages use the same schema with textual content markers. Unknown
times remain null rather than being invented.

WeCom UI labels are interpreted in `Asia/Shanghai`. `sent_at` is stored as an
ISO 8601 timestamp with an explicit `+08:00` offset. Relative labels are resolved
against the capture time before they are persisted.

## Incremental baseline

After a successful archive, `last_archived_at` divides observations into two
groups. Incremental detection compares the newest observation after that time
with the newest observation at or before it. Preview text, unread hints, and
normalized visible-time markers may mark a conversation pending. Natural label
aging such as `下午 2:00` becoming `昨天` does not count as a change when both
labels resolve to the same calendar date.
