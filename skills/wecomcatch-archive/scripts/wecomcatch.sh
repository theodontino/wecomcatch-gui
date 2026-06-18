#!/bin/sh
set -eu

PROJECT_ROOT="/Users/lizhirui/Documents/engineering/wecomcatch"
CLI="$PROJECT_ROOT/bin/wecomcatch"

cd "$PROJECT_ROOT"

case "${1:-}" in
  status)
    exec "$CLI" status
    ;;
  plan)
    exec "$CLI" plan-bootstrap
    ;;
  scan)
    exec "$CLI" scan-sessions
    ;;
  scan-coverage)
    shift
    exec "$CLI" scan-coverage "$@"
    ;;
  scan-full-sidebar)
    exec "$CLI" scan-full-sidebar
    ;;
  incremental-check)
    exec "$CLI" check-incremental
    ;;
  incremental-auto)
    exec "$CLI" check-incremental --auto
    ;;
  archive-one)
    exec "$CLI" archive-pending --limit 1
    ;;
  archive-all)
    exec "$CLI" archive-pending-bg --limit 0
    ;;
  archive-one-start)
    exec "$CLI" archive-pending-bg --limit 1
    ;;
  archive-all-start)
    exec "$CLI" archive-pending-bg --limit 0
    ;;
  archive-status)
    exec "$CLI" archive-job-status
    ;;
  export)
    exec "$CLI" export-completed
    ;;
  refresh-time)
    exec "$CLI" refresh-time-context
    ;;
  repair-time)
    exec "$CLI" repair-time-context
    ;;
  summarize)
    if [ "$#" -ne 2 ]; then
      echo "usage: wecomcatch.sh summarize <conversation-id>" >&2
      exit 2
    fi
    case "$2" in
      ax-[0-9a-f]*) ;;
      *) echo "invalid conversation id" >&2; exit 2 ;;
    esac
    exec "$CLI" summarize "$2"
    ;;
  *)
    echo "allowed commands: status plan scan scan-coverage scan-full-sidebar incremental-check incremental-auto archive-one archive-all archive-one-start archive-all-start archive-status export refresh-time repair-time summarize" >&2
    exit 2
    ;;
esac
