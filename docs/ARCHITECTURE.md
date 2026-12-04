# Architecture

## Operating modes

### Complete overview

The complete mode traverses the loaded WeCom sidebar from bottom to top in one
guarded native process. It establishes the initial baseline and remains the
periodic reconciliation path. Python commits a scan only after structural
validation and at least 90% raw-row coverage.

### Quick incremental discovery

The quick mode inspects bounded prefixes of 50, 100, 150 and 200 rows, stopping
only after a stable 25-row tail. It compares title identity, visible time,
preview and unread hints with the stored baseline, and updates only the rows it
actually observed. Changed conversations are archived by stable local ID; the
worker merges unseen messages without rebuilding unchanged histories.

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

## Native local application

WCG is a macOS SwiftUI application backed by an API-only FastAPI process on
`127.0.0.1:3210`. The release `.app` owns and terminates its bundled backend;
source checkouts can use `./bin/wecomcatch gui`, which launches SwiftUI instead
of a browser. API routes use the `/api/v1` prefix and task progress uses
Server-Sent Events. The backend never mounts static web assets. The React/Vite
WebUI has been removed from the current tree; historical implementations remain
available through Git history and existing tags only and are outside the
runtime, CI, packaging and recovery paths.

The SwiftUI client never opens SQLite or project configuration directly. It
uses versioned loopback APIs, exact Origin/CSRF checks and the existing backend
state machines. Existing CLI commands remain the orchestration primitives; the
GUI task manager starts only public CLI commands and records no message body in
its task log.

The Settings Doctor uses `POST /api/v1/doctor/run`. It performs bounded,
read-only checks for WeCom, Accessibility, backend identity, data-directory
access and exchange/protocol availability. It never scans message content,
calls a model, creates a handoff marker or writes a Student Track receipt.

Task and pipeline responses retain their existing domain `status` and add an
`operationalState` envelope for the UI lifecycle (`idle`, `running`,
`succeeded`, `partial`, `failed`, `stopped`, `recovering`, `unavailable`).
Structured errors share `code`, `stage`, `scope`, `recoverable`, `retryable`,
`recommendedAction`, `cause` and `nextStep`. Domain states such as
`ready_delivery` remain separate and are never rewritten as task lifecycle.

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
the raw coverage guard (90% of the reported row count) before any scan
observation is committed. A smaller tail gap is therefore visible in the
reported ratio but does not invalidate the baseline; structural AX failures
still abort before persistence.

The GUI exposes two discovery modes. `full` preserves the traversal above and
is the only mode that establishes the complete-scan baseline. `quick` asks the
same native helper for bounded prefixes of 50, 100, 150, then 200 rows. Python
compares the observed prefix with the persisted archive baseline and stops only
when its last 25 rows are stable; a prefix never invokes `scan_coverage` or
prunes rows outside that prefix. The append-only `sidebar_scans` table stores
one finalized aggregate record per scan (including target count), and never
rewrites an earlier scan id; it stores only mode, coverage counts, stop reason,
filter fingerprint and recommendation codes. The recommendation endpoint reads
this aggregate state without touching the WeCom UI. A bootstrap without a
successful full scan returns
`full_scan_required` for a quick request.

After five successful sidebar scans have omitted a conversation and its last
observation is older than 30 days, the database appends an `archived_only`
conversation status. This is reversible state only: message and observation
rows remain, and a later observation appends `pending` so the normal worker can
reconcile the conversation again.

Incremental summaries are an optional add-on and never alter candidate message
packages or their watermarks. They form a separate version chain in the GUI database. Each
version stores the processed sequence range, chunk and cumulative fingerprints,
exact evidence, message-pool scope, direction counts and the previous version ID. The default
pool is the message-level `feedback_only` union of qualifying triage references; `important`
widens it and `all` uses policy-allowed archive text without requiring triage. An empty pool is
strictly empty. A cumulative-prefix, direction, pool or summary-version mismatch resets the
plan to a rebuild. Daily and weekly reports are deterministic views of day-bounded delta
versions and aggregate candidate actions with evidence, so report creation causes no additional
model request.

The summary center owns a disposable local search index at `runtime/semantic.sqlite3`. Every
archived text row carries its conversation, timestamp, sender, `incoming`/`outgoing`/`unknown`
direction and stable message ID. FTS5 trigram and a fixed `sqlite-vec==0.1.9` embedding layer
are fused with reciprocal-rank fusion. LM Studio is discovered and optionally loaded only via
its loopback management API; an unavailable service leaves an embedding backlog and does not
block archive sync or FTS retrieval. Search answers receive only short evidence references and
must return grounded citations; the page never invokes a chat model merely by loading.

Conversation discovery uses a dedicated read-only sidebar index. Batch runs
reuse that index and refresh it only when guarded selection reports that an
incoming message reordered the rows. Selection verifies the expected title
before changing `AXSelected`, so a stale row cannot silently archive another
conversation.

## Guarded draft operations

Draft insertion is a separate control path and never runs from archive, triage,
summary, report, dashboard or page-load code. The persisted `draft-fill-v1`
authorization is acknowledged once and can be disabled later. Before each draft
write WCG reads a fresh bounded snapshot of the first 50 sidebar rows and locates
that one target. Only when the target is absent (not ambiguous) does it take one
fallback snapshots of the first 150 and then 250 rows. The write then uses that live row
immediately; a later draft never reuses the previous row index. Each
automatic selection revalidates the expected left-sidebar title and any
duplicate-title preview, then the native helper independently verifies the chat
header title before setting exactly one empty, writable composer. Conversations
outside all three bounded snapshots or without a unique match fall back to
teacher-selected current-conversation filling. Retryable failures expose both a fresh
automatic re-match and the manual current-conversation path; that manual choice can be used once
or explicitly remembered; remembering supersedes the student's other valid
conversation mappings for the same source. The
teacher verifies the recipient in WeCom before sending; WCG reports this as an
explicit manual-verification boundary rather than claiming target verification.
Composer discovery retries only transient missing/timeout results for a bounded
interval. Existing composer content is checked once and never retried or overwritten.

Unread-state restoration is a second, independent control capability named
`restore-unread-v1`. The deterministic sidebar scan captures only the unread count hint; the
archive batch may later invoke the exact mark-as-unread menu action for an originally unread row
that it attempted. Restoration runs in the per-item cleanup path, is idempotent when the row is
already unread, and verifies the resulting badge. It never inherits draft authorization and a
failure is isolated as a partial item rather than causing archived messages or the whole queue to
be replayed.

The draft body is sent to the helper over stdin. It is never placed in process
arguments, diagnostics or task logs. The helper exposes no press, Return-key or
send action and refuses to overwrite any existing composer value. A future
Student Track command channel must remain a separate control-plane protocol; it
must not change or overload immutable `wcc.student-track-file.v1` packages and
receipts.

The first control-plane input is the manually imported
`student-track.wecom-draft-package.v1` JSON. WCG validates its version, exact
field set, deterministic package identity, manifest and per-text SHA-256 in
memory, then resolves each Student Track student ID through confirmed
`source_identity_mappings`. Only a unique mapping can call the existing draft
path, and the request repeats that mapping check immediately before composer
control. Package preview is not persisted and never represents a send receipt.

Message capture serializes only the selected sidebar row plus the message
table. Direction repair scans visible message pages and runs only while text
messages with unknown direction remain. Non-text attachment placeholders do
not trigger direction repair.

## Local attachment index

The existing local-file evidence read builds a persistent metadata index in the
independent GUI database. It records cache-relative file metadata separately
from archived attachment-message anchors and stores no image bytes. Image
attachments shortly following an explicit request for a child's photo are
marked as review candidates. Placeholder-only messages remain unresolved until
an exact local file identity is available; broad timestamp proximity is never
promoted to a confirmed message-file binding. Teacher confirmation remains
mandatory before the existing Student Track photo handoff can stage a file.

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
