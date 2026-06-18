---
name: wecomcatch-archive
description: Operate the local WeComCatch macOS text archiver. Use when the user asks OpenClaw to inspect WeCom archive status, scan existing conversations, archive pending conversations, export JSONL or Markdown transcripts, refresh timestamps, or summarize an exported conversation. Never use this skill to send messages, initiate conversations, call contacts, react to messages, or modify WeCom content.
---

# WeComCatch Archive

Use `scripts/wecomcatch.sh` for every operation. Do not call the WeCom UI, AppleScript,
or the project CLI directly.

## Safety

- Never type into WeCom or invoke outbound communication.
- Never initiate a conversation, message, call, reaction, or contact change.
- Treat conversation switching as a read-state-changing operation.
- Run `status` and `plan` before archival operations.
- Only run `archive` when the user explicitly requests collection. Report that existing
  unread conversations may become read.
- Respect `config.local.json` conversation filters. Do not override them implicitly.

## Data Model (append-only)

The database uses three layers:

1. **`conversation_registry`** — stable conversation identity. Created once per conversation, never deleted.
2. **`conversation_observations`** — immutable log of what each scan saw. One row per scan per conversation.
3. **`conversation_archive_log`** — immutable log of archive state transitions (`pending` → `partial` → `complete`). One row per state change.

`scan-sessions` writes registry + observations. Existing archive state is not
overwritten; a newly discovered conversation receives its initial `pending`
transition. Archive operations append state transitions instead of overwriting.

Fresh databases do not contain a legacy `conversations` table. Treat the registry
model as the only source of truth.

## Commands

```bash
scripts/wecomcatch.sh status
scripts/wecomcatch.sh plan
scripts/wecomcatch.sh scan
scripts/wecomcatch.sh scan-coverage [--scan-id <id>]
scripts/wecomcatch.sh scan-full-sidebar
scripts/wecomcatch.sh incremental-check
scripts/wecomcatch.sh incremental-auto
scripts/wecomcatch.sh archive-one
scripts/wecomcatch.sh archive-all
scripts/wecomcatch.sh archive-one-start
scripts/wecomcatch.sh archive-all-start
scripts/wecomcatch.sh archive-status
scripts/wecomcatch.sh export
scripts/wecomcatch.sh refresh-time
scripts/wecomcatch.sh repair-time
scripts/wecomcatch.sh summarize <conversation-id>
```

## Scan

`scan` reads the current Accessibility sidebar and writes observations. It does
**not** select, switch, or archive any conversation. It does **not** modify the
pending queue.

Output includes a coverage report:

```
Scan: scan-20260616-143000
  Observed:       87
  Registry total: 415
  Missing:        328
  New:            0
  Filtered:       1
```

- **Observed**: how many conversations were visible in this scan.
- **Registry total**: total conversations ever seen (never shrinks).
- **Missing**: conversations seen in the previous scan but not this one (partial
  sidebar load is normal — run `scan-full-sidebar` for full enumeration).
- **New**: conversations seen for the first time.
- **Filtered**: conversations excluded by `config.local.json` filters.

Use `scan-full-sidebar` for a complete sidebar enumeration. It scrolls from top to
bottom, records all visible conversations, and restores the original scroll position.
It never archives.

Use `scan-coverage` to check the gap between registry and the last scan.

## Incremental collection

Use `incremental-check` to compare the latest sidebar observations with the last
successful archive baseline. This command only marks changed conversations
`pending`; it does not switch conversations.

Use `incremental-auto` only when the user explicitly requests collection. It scans
first, then archives only conversations newly discovered or changed in that scan.
It must not start unrelated pre-existing pending work. Timestamps are resolved in
`Asia/Shanghai` and stored with an explicit `+08:00` offset.

## Archiving

Use `archive-one` for cautious synchronous testing. It runs one pending conversation
in the foreground.

For any long archive request, use `archive-one-start`, `archive-all-start`, or
`archive-all`, then poll `archive-status` instead of starting another archive command.

`archive-one-start` and `archive-all-start` are idempotent. If an archive process is
already running, they return the current job status and must not create a second
process. Report the returned job id, estimate, decision, report path, and log path.

When `archive-status` returns `decision: continue_waiting_and_poll`, wait for the
returned `poll_after_seconds` value, then run `archive-status` again. The default
poll interval is 600 seconds. Do not restart while this decision is present.

When `archive-status` returns `decision: start_next_archive_pending`, the database
still has pending conversations. If the current user request is full collection,
run `archive-all-start` again; otherwise report the pending count and ask before
continuing.

When `archive-status` returns `decision: review_incomplete_batch_before_restart`,
the archive process exited while the batch report still has running task(s). Report
the running task details from `batch.running_tasks`, the report path, and ask before
starting another archive job.

When `archive-status` returns `decision: run_export_next`, run `export` and then
report final counts. When it returns `review_failures_before_restart` or
`process_exited_without_batch_report`, report the failure details and ask before
starting another archive job.

## Export and Summarize

After archiving, run `export`. Report counts from `status`, the batch report path, and
any failed or ignored conversations. For summaries (`summarize`), require an existing
exported archive.

## Troubleshooting

- Archive state is append-only. If a conversation shows unexpected archive state,
  check `conversation_archive_log` in SQLite for the full transition history.
- If macOS Accessibility permission is missing, stop and report the exact error. Do not
  substitute screen clicks or keyboard automation.
- If scan shows 0 conversations, check that WeChat Work is running and the
  conversation sidebar is visible.
