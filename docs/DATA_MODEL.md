# Data model

SQLite stores orchestration state. Durable message content will be mirrored as
JSONL under each conversation directory so it remains portable.

## Conversation identity

Titles are not unique and may change. During discovery, a provisional identity
combines Accessibility role, title, visual position, avatar fingerprint when
available, and later a sample of message history. Ambiguous identities are
never silently merged.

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

