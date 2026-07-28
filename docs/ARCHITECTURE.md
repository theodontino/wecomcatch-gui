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

## Independent local GUI

The GUI is a React/Vite single-page application served by FastAPI on
`127.0.0.1:3210`. API routes use the `/api/v1` prefix and task progress uses
Server-Sent Events. Existing CLI commands remain the orchestration primitives;
the GUI task manager starts only public CLI commands and records no message body
in its task log.

The primary integration boundary is deliberately generic:

```text
WeCom source profile
  -> normalized messages and stable IDs
  -> deduplication and Shanghai-time segmentation
  -> system/ad/no-body filtering
  -> feedback-value triage and minimal supporting message IDs
  -> WCC 本地候选消息包
  -> wcc.student-track-file.v1 + SHA-256 completion marker
  -> downstream consumer + privacy-safe receipt
```

For StudentTrack, the GUI pipeline is deliberately staged: a deterministic roster
scan first builds the complete pending queue without an LLM; the LLM-ingestion
stage then consumes that queue and atomically publishes medium/high-value
learning or communication evidence as `wcc.student-track-file.v1`. The roster
is fetched only by the explicit refresh action and all routine reads use the
cached snapshot. Roster discovery never waits for model throughput, and LLM
ingestion never discovers new archive messages. Routine acknowledgements and
logistics remain local.
StudentTrack owns business extraction, evidence validation, teacher review and
all teaching records. WCC never migrates or writes the StudentTrack database.
Both model stages use deterministic short references (`M001`, `M002`, ...)
inside prompts and restore archive-local message IDs only after validation.
Directory snapshot versions remain WCC-local provenance markers. Packages never
contain StudentTrack student IDs, classes, sessions or formal business records.
The earlier candidate-batch HTTP and legacy JSON adapters are removed. The
generic `/api/v1/message-packages` endpoint remains WCC-local diagnostic data;
StudentTrack business delivery never reads it and only consumes completed files
from the neutral relay.

All local checkouts share a per-user operating-system file lease while scanning
or archiving. The lease descriptor is inherited by the background worker, so a
legacy and development runtime cannot control WeCom at the same time.

The full sidebar scan keeps one guarded native process alive for the complete
visible-row traversal. It locates the window, table and scrollbar once, uses a
two-row overlap between pages, validates window/table dimensions on every round,
and restores the original scrollbar value before returning. Python still applies
the raw coverage guard before any scan observation is committed.

Incremental summaries are an optional add-on and never alter candidate message
packages or their watermarks. They form a separate version chain in the GUI database. Each
version stores the processed sequence range, chunk and cumulative fingerprints,
exact evidence and the previous version ID. A cumulative-prefix mismatch or a
summary-version change resets the plan to a rebuild. Daily and weekly reports are
deterministic views of day-bounded delta versions, so report creation causes no
additional model request.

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
- The optional summary model is off by default and requires both an explicit
  setting and an action-time data-boundary acknowledgement. Credentials live in
  macOS Keychain. Core package generation is local and deterministic.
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
