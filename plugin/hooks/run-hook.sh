#!/usr/bin/env bash
# Entry point for belay's compaction hooks: run-hook.sh instructions|save|restore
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
  save|restore) ;;
  *) exit 0 ;;
esac

PY="$(command -v python3 2>/dev/null)"
# On macOS without the command line tools, /usr/bin/python3 is a stub that
# opens an install dialog instead of running.
if [ -n "$PY" ] && [ "$PY" = "/usr/bin/python3" ] \
   && [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
  xcode-select -p >/dev/null 2>&1 || PY=""
fi
[ -n "$PY" ] || exit 0

NOTES="${BELAY_HANDOFF_DIR:-${CLAUDE_CONFIG_DIR:-${HOME}/.claude}/belay/handoff}"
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
OUT="$("$PY" "${HERE}/handoff.py" "$MODE" 2>>"$LOG")"
if [ $? -eq 0 ] && [ -n "$OUT" ]; then
  printf '%s\n' "$OUT"
fi
exit 0
