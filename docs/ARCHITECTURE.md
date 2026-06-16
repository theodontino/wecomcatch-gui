# Architecture

## Operating modes

### Bootstrap archive

Enumerate every conversation currently present in the WeCom conversation
list. Each conversation becomes a durable task. Scroll its history until the
client reaches the earliest loadable boundary, extract visible text, and mark
the result with an explicit completeness state.

### Incremental archive

Scan conversations active during the last two calendar days. Reopen each one,
locate its latest stored message anchor, and append only unseen messages.

The bootstrap archive is the baseline, not something to repeat every day.
Incremental discovery should compare a lightweight sidebar activity fingerprint
(`latest_preview`, visible time, and unread count) with the stored fingerprint.
Changed conversations are then read from newest to oldest until several stored
message anchors overlap. A two-day reconciliation window handles delayed or
reordered messages without rebuilding older history.

## Pipeline

```text
Accessibility discovery
  -> durable conversation registry
  -> guarded navigation of existing conversations
  -> per-screen capture
  -> Accessibility text or Vision OCR
  -> message reconstruction and deduplication
  -> JSONL archive
  -> OpenClaw Markdown documents
```

Conversation discovery uses a dedicated read-only sidebar index. Batch runs
reuse that index and refresh it only when guarded selection reports that an
incoming message reordered the rows. Selection verifies the expected title
before changing `AXSelected`, so a stale row cannot silently archive another
conversation.

Message capture serializes only the selected sidebar row plus the message
table. Direction repair scans visible message pages and runs only while text
messages with unknown direction remain. Non-text attachment placeholders do
not trigger direction repair.

## Completeness states

- `complete`: the client exposed an unambiguous start-of-history boundary.
- `client_limit`: the oldest history the client could load was reached.
- `stalled`: repeated scrolling produced no progress without a clear boundary.
- `partial`: collection stopped because of an error or interruption.
- `needs_review`: identity, ordering, OCR, or boundary confidence is inadequate.

## Data policy

- Text is the durable source of truth.
- Screenshots are temporary evidence for OCR verification.
- Attachments are not downloaded. Their visible presence is normalized to a
  marker such as `[image]`, `[voice: 18 seconds]`, or `[file: budget.xlsx]`.
- Every normalized message retains a pointer to its source screenshot and
  region until screenshot retention expires.
- No content leaves the machine unless OpenClaw is explicitly configured to
  use a remote model.
- Outbound communication is forbidden: no messages, calls, reactions, contact
  changes, or new conversations. Navigation actions must never target the
  message composer or communication controls.

## Planned milestones

1. Accessibility diagnostics and stable conversation enumeration. Complete.
2. Guarded navigation with explicit exclusion zones and control-role checks. Complete.
3. Resumable full-history text capture without touching communication controls. Complete.
4. Stable sequence merging, attachment placeholders, and direction classification. Complete.
5. Bootstrap batch archive and completeness report. Implemented, pending broader validation.
6. Two-day incremental mode. Activity fields and bootstrap baseline are available; change scheduling and overlap-anchor collection are pending.
7. OpenClaw document generation and cross-conversation summaries. Adapter implemented; pending live validation.
