#!/bin/sh
set -eu

PROJECT_ROOT="/Users/lizhirui/Documents/engineering/wecomcatch"
CLI="$PROJECT_ROOT/bin/wecomcatch"

cd "$PROJECT_ROOT"

case "${1:-}" in
  init)
    exec "$CLI" init
    ;;
  doctor)
    exec "$CLI" doctor
    ;;
  sync-start)
    exec "$CLI" sync-start
    ;;
  sync-status)
    exec "$CLI" sync-status
    ;;
  status)
    exec "$CLI" status
    ;;
  export)
    exec "$CLI" export
    ;;
  repair-time)
    exec "$CLI" repair-time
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
    echo "allowed commands: init doctor sync-start sync-status status export repair-time summarize" >&2
    exit 2
    ;;
esac
