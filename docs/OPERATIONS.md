# Operations

## Normal run

1. Keep WeCom open, logged in, and the Mac unlocked.
2. Run `make doctor`.
3. Run `make sync` once. This performs the complete sidebar scan and starts only
   the new, timestamp-advanced, or previously unfinished targets.
4. Poll `make sync-status` at the returned interval. Never launch a second sync
   while the decision is `continue_waiting_and_poll`.
5. Run `make export` after `run_export_next`.

## Failure handling

- Missing Accessibility permission or a missing WeCom process is an environment
  failure, not an empty successful scan.
- Locking or sleeping the Mac can remove scrollbars and tables from the
  Accessibility tree. The batch stops after consecutive structural failures.
- After unlocking, run `sync-start` again. The full scan is repeated and only
  unfinished targets from the previous sync are resumed.
- A conversation absent from the latest full sidebar scan is not selected.

## No outbound communication

The native helpers expose no text entry, send action, call action, reaction, or
contact mutation. The composer and all communication controls remain prohibited.
