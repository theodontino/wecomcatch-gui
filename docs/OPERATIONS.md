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

Optional local path overrides are `WECOMCATCH_GUI_DATABASE_PATH` and
`STUDENT_TRACK_DATABASE_PATH`. Keep development and frozen profiles on separate
runtime, GUI database and configuration paths. Student Track should point all
of its WCC environment variables to the frozen profile, not the development
checkout.

Before a live sync, confirm no other profile owns the WeCom control lease. A
second profile exits before inspecting or moving the WeCom window. The FastAPI
server itself does not hold the lease; only sync scanning and its inherited
background worker do.

The model setting is disabled by default. Enabling it does not call a model by
itself: the user must select evidence and explicitly start extraction. Remote
base URLs require HTTPS; loopback OpenAI-compatible servers may use HTTP.

The privacy controls can export the GUI review database as JSON without model
secrets. The retention job removes only `exported` and `ignored` candidates
older than the configured number of days. The explicit `DELETE` action removes
directory snapshots, contact mappings and extraction candidates while keeping
the message archive, settings, Keychain entry and Student Track database intact.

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
