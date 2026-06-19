---
name: wecomcatch-archive
description: Run the local WeComCatch full-sidebar timestamp sync, monitor its targeted background archive, export transcripts, or summarize an export. Never send WeCom messages or invoke low-level UI commands.
---

# WeComCatch Archive

Use `scripts/wecomcatch.sh` for every operation. Never call the project CLI,
AppleScript, Computer Use, or WeCom UI directly.

## Non-negotiable safety

- Never type into WeCom or send any message.
- Never start a conversation, call, reaction, or contact change.
- Conversation switching may mark unread messages read; report this before sync.
- Respect `config.local.json` filters.
- Keep the Mac unlocked while a sync worker is running.
- Do not resize, minimize, or change the WeCom sidebar width during a sync.
- Let WeComCatch normalize and restore the window size; never adjust it with
  AppleScript or Computer Use.

## Commands

```bash
scripts/wecomcatch.sh init
scripts/wecomcatch.sh doctor
scripts/wecomcatch.sh sync-start
scripts/wecomcatch.sh sync-status
scripts/wecomcatch.sh status
scripts/wecomcatch.sh export
scripts/wecomcatch.sh repair-time
scripts/wecomcatch.sh summarize <conversation-id>
```

`sync-start` is the only command allowed to start archival work. Do not attempt
partial scans, manual row selection, or an unrestricted pending archive.

## Sync contract

Every `sync-start` must:

1. Return the current job without scanning when a worker is already running.
2. Scan the complete loaded sidebar from bottom to top using visible rows only.
   Abort without persisting if the window geometry changes or coverage is below 99%.
3. Persist each conversation's absolute `observed_message_at` in
   `Asia/Shanghai` with explicit `+08:00` offset.
4. Compare it with the absolute timestamp frozen by the last successful archive.
5. Target only new conversations, conversations whose timestamp advanced, and
   unfinished targets from the previous sync that are still visible.
6. Use preview/unread changes only as fallback signals for coarse time labels.
7. Start one background worker with an explicit target manifest.

Unrelated historical `pending` rows must not be added to the job.

## Monitoring

After `sync-start`, report job id, target count, estimate, report path, and log
path. Poll `sync-status` after `poll_after_seconds`.

- `continue_waiting_and_poll`: wait and poll again. Never restart.
- `run_export_next`: run `export`, then report final counts.
- `review_failures_before_restart`: report failed tasks. After the user confirms
  the Mac is unlocked, run `sync-start`; it will full-scan again and resume only
  unfinished targets.
- `review_incomplete_batch_before_restart`: report running-task details and wait
  for user approval before another `sync-start`.
- `process_exited_without_batch_report`: report the log path and do not guess.

## Data model

- `conversation_registry`: stable local identities.
- `conversation_observations`: immutable full-scan observations and absolute
  sidebar message times.
- `conversation_archive_log`: append-only status transitions and successful
  absolute-time baselines.
- `messages`: normalized text and attachment placeholders.

## Troubleshooting

- Zero conversations with missing permission/process is an environment failure.
- Lock/sleep can temporarily remove Accessibility tables and scrollbars.
- A conversation absent from the latest full scan is not selected or retried.
- Unknown timestamps remain null; do not invent them.
