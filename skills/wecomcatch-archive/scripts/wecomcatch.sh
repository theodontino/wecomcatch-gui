#!/bin/sh
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
DEFAULT_PROJECT_ROOT=$(CDPATH= cd -- "$SCRIPT_DIR/../../.." && pwd)
PROJECT_ROOT_FILE=${WECOMCATCH_PROJECT_ROOT_FILE:-"${XDG_CONFIG_HOME:-$HOME/.config}/wecomcatch/project-root"}

if [ -n "${WECOMCATCH_PROJECT_ROOT:-}" ]; then
  PROJECT_ROOT=$WECOMCATCH_PROJECT_ROOT
elif [ -r "$PROJECT_ROOT_FILE" ]; then
  IFS= read -r PROJECT_ROOT < "$PROJECT_ROOT_FILE"
else
  PROJECT_ROOT=$DEFAULT_PROJECT_ROOT
fi

case "$PROJECT_ROOT" in
  /*) ;;
  *) echo "WeComCatch project root must be an absolute path" >&2; exit 2 ;;
esac

if [ ! -x "$PROJECT_ROOT/bin/wecomcatch" ]; then
  echo "WeComCatch CLI not found: $PROJECT_ROOT/bin/wecomcatch" >&2
  exit 2
fi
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
