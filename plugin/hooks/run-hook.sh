#!/usr/bin/env bash
# Entry point for belay's hooks: run-hook.sh MODE
#   instructions  print the compact instructions
#   save|restore  compaction handoff (handoff.py)
#   model-check|model-report  subagent model warning (modelcheck.py)
#
# This must always exit 0. A PreCompact hook that exits 2 blocks the
# compaction, and stdout from SessionStart goes straight into Claude's
# context, so errors go to a log file and never to stdout.
# Keep it bash 3.2 compatible (stock macOS).

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd)"
MODE="${1:-}"

case "$MODE" in
  instructions)
    cat "${HERE}/compact-instructions.md" 2>/dev/null
    exit 0
    ;;
  save|restore) SCRIPT=handoff.py ;;
  model-check|model-report) SCRIPT=modelcheck.py ;;
  *) exit 0 ;;
esac

NOTES="${BELAY_HANDOFF_DIR:-${CLAUDE_CONFIG_DIR:-${HOME}/.claude}/belay/handoff}"
# Most turns end with nothing pending, so skip starting Python for them.
if [ "$MODE" = "model-report" ] && [ ! -d "${NOTES}/model-check" ]; then
  exit 0
fi

PY="$(command -v python3 2>/dev/null)"
# On macOS without the command line tools, /usr/bin/python3 is a stub that
# opens an install dialog instead of running.
if [ -n "$PY" ] && [ "$PY" = "/usr/bin/python3" ] \
   && [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
  xcode-select -p >/dev/null 2>&1 || PY=""
fi
[ -n "$PY" ] || exit 0

LOG=/dev/null
if mkdir -p "$NOTES" 2>/dev/null; then
  chmod 700 "$NOTES" 2>/dev/null
  if { : >>"${NOTES}/errors.log"; } 2>/dev/null; then
    chmod 600 "${NOTES}/errors.log" 2>/dev/null
    LOG="${NOTES}/errors.log"
  fi
fi

# Hold the output until Python finishes, so a crash halfway through prints
# nothing rather than half a handoff.
OUT="$("$PY" "${HERE}/${SCRIPT}" "$MODE" 2>>"$LOG")"
if [ $? -eq 0 ] && [ -n "$OUT" ]; then
  printf '%s\n' "$OUT"
fi
exit 0
