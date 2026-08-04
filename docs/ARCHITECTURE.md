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
  -> local Markdown export
```

## Independent local GUI

WCG is a React/Vite single-page application served by FastAPI on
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
  -> WCG 本地候选消息包
  -> wcc.student-track-file.v1 + SHA-256 completion marker
  -> downstream consumer + privacy-safe receipt
```

For StudentTrack, the WCG pipeline is deliberately staged: a deterministic roster
scan first builds the complete pending queue without an LLM; the LLM-ingestion
stage then consumes that queue and atomically publishes medium/high-value
learning or communication evidence as `wcc.student-track-file.v1`. The roster
is fetched only by the explicit refresh action and all routine reads use the
cached snapshot. Roster discovery never waits for model throughput, and LLM
ingestion never discovers new archive messages. Routine acknowledgements and
logistics remain local.
StudentTrack owns business extraction, evidence validation, teacher review and
all teaching records. WCG never migrates or writes the StudentTrack database.
Both model stages use deterministic short references (`M001`, `M002`, ...)
inside prompts and restore archive-local message IDs only after validation.
Directory snapshot versions remain WCG-local provenance markers. Packages never
contain StudentTrack student IDs, classes, sessions or formal business records.
StudentTrack business delivery only consumes completed files from the neutral
relay. WCG does not document or provide a network-based business-delivery
fallback.

Published handoff evidence also has a WCG-local lineage. `handoff-evidence-v1`
hashes only normalized evidence, conversation, time range, completeness and
classification. Existing packages become revision-1 baselines without replay;
later changed evidence becomes one mutable candidate until the teacher confirms
publication. Publication requires a fresh StudentTrack capability snapshot,
rechecks the fingerprint and writes a new immutable `.rN` package plus marker.
Older packages, markers and receipts are never updated or deleted.

All local WCG checkouts share a per-user operating-system file lease while
scanning or archiving. The lease descriptor is inherited by the background
worker, so separate WCG checkouts cannot control WeCom at the same time.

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

## Guarded draft operations

Draft insertion is a separate control path and never runs from archive, triage,
summary, report, dashboard or page-load code. The persisted `draft-fill-v1`
authorization is acknowledged once and can be disabled later. Each request takes
the cross-profile WeCom control lease, performs a fresh guarded sidebar scan,
rejects automatic selection of duplicate visible titles, selects the expected existing conversation and
asks a dedicated native helper to set exactly one empty, writable composer.

Automatic same-title selection remains forbidden. The only fallback is an
explicit per-action request after the teacher manually selects the intended
conversation in WeCom; WCG rescans the live sidebar and requires exactly one
selected row with the expected normalized title. Composer discovery retries
only transient missing/mismatch results for a bounded interval.

The draft body is sent to the helper over stdin. It is never placed in process
arguments, diagnostics or task logs. The helper exposes no press, Return-key or
send action and refuses to overwrite any existing composer value. A future
Student Track command channel must remain a separate control-plane protocol; it
must not change or overload immutable `wcc.student-track-file.v1` packages and
receipts.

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
- No content leaves the machine unless the user explicitly configures an
  approved remote model.
- The optional summary model is off by default and requires both an explicit
  setting and an action-time data-boundary acknowledgement. Credentials live in
  macOS Keychain. Core package generation is local and deterministic.
- Outbound communication is forbidden: no messages, calls, reactions, contact
  changes, or new conversations. Navigation actions must never target the
  message composer or communication controls.
