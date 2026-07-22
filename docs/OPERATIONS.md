# Operations

## Project location

The bundled wrapper resolves the project beside itself by default. For a detached
Skill, set `WECOMCATCH_PROJECT_ROOT` to an absolute directory, or put that absolute
directory on the first line of `$HOME/.config/wecomcatch/project-root`.
`WECOMCATCH_PROJECT_ROOT_FILE` can select a different plain-text path file.
No configuration file is sourced as shell code.

## Normal run

1. Keep WeCom open, logged in, and the Mac unlocked. Do not resize, minimize,
   or change the sidebar width during scanning or archival.
   WeComCatch temporarily normalizes the main window to the configured size and
   restores the original size after the scan or archive batch.
2. Run `make doctor`.
3. Run `make sync` once. This performs the complete sidebar scan and starts only
   the new, timestamp-advanced, or previously unfinished targets.
4. Poll `make sync-status` at the returned interval. Never launch a second sync
   while the decision is `continue_waiting_and_poll`.
5. Run `make export` after `run_export_next`.

## GUI run

Install local Python and frontend dependencies once, then start the loopback
service:

```bash
make gui-install
./bin/wecomcatch gui
```

Use `./bin/wecomcatch gui --no-browser` when another supervisor opens the page.
The launcher uses `build/venv` for the GUI but unchanged CLI commands continue to
use the system Python runtime. The built web assets remain rebuildable output
and are not committed.

Optional local path overrides include `WECOMCATCH_GUI_DATABASE_PATH`. Keep
development and frozen profiles on separate runtime, GUI database and
configuration paths. Student Track should point all
of its WCC environment variables to the frozen profile, not the development
checkout.

Before a live sync, confirm no other profile owns the WeCom control lease. A
second profile exits before inspecting or moving the WeCom window. The FastAPI
server itself does not hold the lease; only sync scanning and its inherited
background worker do.

The optional summary model is disabled by default. Enabling it does not call a
model by itself: the user must select conversations, acknowledge the data
boundary and explicitly start a summary batch. Core message-package generation
never calls a model. Remote base URLs require HTTPS; loopback
OpenAI-compatible servers may use HTTP.

Downstream consumers should poll `/api/v1/message-packages` with their last
`afterWatermark` and persist the returned source ID plus `nextWatermark` only
after accepting the batch. A watermark is local to one configured
`source_profile`; never reuse it for another account or runtime profile.

Before starting a summary batch, use impact preview. It reports selected
conversations, pending messages, rebuilds and estimated calls. Batches continue
after an item failure and expose failed conversation IDs for retry. A single
conversation is limited to 20 chunks per task; choose a later initial start date
when the preview exceeds that bound. Report generation is local and deterministic.

The optimized sidebar engine uses the `sidebar_scan` settings. Keep
`settle_seconds` within `0.05..0.5` and `overlap_rows` within `1..10`; the shipped
values are `0.08` and `2`. Do not lower them without comparing candidate IDs and
raw coverage against a known-good full scan.

The privacy controls can export optional GUI data without model secrets.
Retention removes old non-head summary versions and old reports while preserving
each conversation's latest summary watermark. The explicit `DELETE` action also
removes temporary migration-compatibility data while keeping the message archive,
settings and Keychain entry intact.

## Failure handling

- Missing Accessibility permission or a missing WeCom process is an environment
  failure, not an empty successful scan.
- Locking or sleeping the Mac can remove scrollbars and tables from the
  Accessibility tree. The batch stops after consecutive structural failures.
- The full scan aborts without persisting when the window/sidebar size changes,
  visible rows disappear, or raw row coverage falls below 50%.
- After unlocking, run `sync-start` again. The full scan is repeated and only
  unfinished targets from the previous sync are resumed.
- A conversation absent from the latest full sidebar scan is not selected.

## No outbound communication

The native helpers expose no text entry, send action, call action, reaction, or
contact mutation. The composer and all communication controls remain prohibited.
