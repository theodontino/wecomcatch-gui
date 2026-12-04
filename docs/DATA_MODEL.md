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

## Local candidate and published handoff contracts

The archive generates a WCG-local candidate package without writing delivery
state. It contains a source profile ID and archive-local
watermark, conversation ID/title, Shanghai-time range, archive completeness,
generic classification, stable fingerprint and the normalized source messages.
It deliberately contains no student ID, lesson/session, communication record or
other downstream business field. Semantic triage persists feedback category and
priority in the existing reason-code JSON, so no archive or GUI schema migration
is required. Delivery rebuilds only the selected supporting messages from the
local archive; unrelated messages remain in WCG and do not cross into
StudentTrack.

Only a selected, evidence-validated subset is published as
`wcc.student-track-file.v1`. The published JSON is written atomically, followed
by a SHA-256 completion marker, and is immutable after publication. It contains
no Student Track student ID, lesson/session, score, tag or formal communication
record. Student Track owns student matching, business extraction, lesson binding
and teacher confirmation; receipts travel only in the opposite direction through
the neutral exchange directory.

`handoff_package_lineage` records the immutable package root, parent, revision
number, source segment, `handoff-evidence-v1` fingerprint, candidate state,
safe diff summary and published SHA-256. The fingerprint covers normalized
messages, conversation, time range, completeness and classification; it excludes
producer time/version and package identity. Existing packages receive baseline
rows on first 0.5 startup without creating historical revision candidates.

At most one unpublished candidate exists for a root. Further evidence changes
replace that candidate and invalidate prior confirmation. Publishing rechecks
the fingerprint and writes a new `.rN.json` plus marker; it never updates or
removes a prior package, marker or receipt.

Model-facing message references are ephemeral and are never stored. The
`delivery_ledger` stores only an allowlisted error code, safe scope/status,
attempt count and timestamp. A repeated failure increments attempts but remains
one quarantined segment, so queue counts describe unique work rather than model
or network attempts.

Messages are split when the Shanghai calendar day changes, the gap exceeds four
hours, or a segment reaches 80 messages. Empty messages, system notices,
non-text placeholders without a body and conservatively matched advertisements
are omitted from packages but remain in the source archive.

## Optional GUI data

The independent WCG database stores settings and optional summary artifacts:

- `settings`: non-secret model and privacy settings. API keys are never stored
  here.
- `conversation_summary_versions`: immutable cumulative and delta summaries,
  processed sequence range, source message IDs, evidence, chunk/cumulative
  fingerprints, model metadata and previous version.
- `summary_reports`: deterministic daily/weekly Markdown with Shanghai-time
  boundaries, source summary IDs and a source fingerprint.

Legacy `directory_snapshots`, `contact_mappings` and `extraction_candidates`
tables remain as frozen historical data, not as active integration state. They
remain covered by privacy export and deletion; no migration deletes or rewrites
their rows. New downstream integrations must consume handoff message packages.

Summary selection is capped at 50 conversations. Initial and rebuild plans
can use a user-selected start date; subsequent plans always continue after the
stored watermark. Summary chunks do not cross an `Asia/Shanghai` calendar day.

## Local attachment index

WCG keeps attachment metadata in the independent GUI database; image and file
bytes never enter SQLite. `local_attachment_files` records the stable local file
ID, cache-relative path, type, size, modified time and current availability.
Rows remain as unavailable history when WeCom evicts a cache file.

`message_attachment_index` records archive message identity, conversation,
sequence position, direction and whether an image follows an explicit request
for a child's photo. It deliberately does not duplicate message bodies,
conversation titles or student names. Exact filename matches may bind a message
to a local file; placeholder-only image messages remain `unresolved` instead of
being guessed from a broad timestamp window. Teacher confirmation is still
required before a local image enters the Student Track photo handoff.
