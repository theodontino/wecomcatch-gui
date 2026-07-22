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
- `conversation_observations`: immutable full-scan observations, including the raw
  label, absolute `observed_message_at`, and `observed_time_precision`.
- `conversation_archive_log`: immutable archive-state transitions plus the
  absolute sidebar timestamp and preview frozen at each successful archive.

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

Every sync performs a complete sidebar scan. The visible time label is resolved
immediately and persisted as `observed_message_at`. After a successful archive,
that exact value and its precision are frozen as `last_observed_message_at` and
`last_observed_time_precision` in the archive log.

The next full scan compares these persisted absolute values. A newer minute/date
becomes a target. Preview and unread changes are fallback signals for multiple
messages inside one minute or a day-only label. Natural label aging such as
`下午 2:00` becoming `昨天` does not count as a change when both resolve to the
same calendar date.

## GUI integration model

The independent GUI database contains no Student Track business records beyond
the minimum selected directory snapshot:

- `directory_snapshots`: versioned students, classes, semesters and class
  sessions for one selected scope.
- `contact_mappings`: one manually confirmed conversation-to-student relation,
  including the confirmed title and snapshot version. A title change or a
  student missing from the latest scope invalidates it.
- `extraction_candidates`: candidate status, target student and session,
  source message IDs, exact evidence quotes, model metadata and extraction
  version.
- `settings`: non-secret model and privacy settings. API keys are never stored
  here.

Candidate statuses are `pending_mapping`, `pending_review`, `confirmed`,
`exported`, and `ignored`. Confirmation requires a student, session, summary and
grounded evidence. Batch status changes and JSON export are capped at 50 items.
