#!/usr/bin/env bash
# Belay's plain-copy installer: puts the four skills in ~/.claude/skills and
# the hooks in ~/.claude/belay/hooks, for setups that skip the
# plugin marketplace route. If CLAUDE_CONFIG_DIR is set, everything goes
# there instead of ~/.claude.
# Prefer the plugin install (see README). Don't use both on one machine,
# or every skill and hook registers twice.
# Keep it bash 3.2 compatible (stock macOS).
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG="${CLAUDE_CONFIG_DIR:-${HOME}/.claude}"
DEST="${CONFIG}/skills"
mkdir -p "$DEST"

echo "Installing Belay's four skills to ${DEST}"
echo

for skill in task-router codex-plan-review codex-gate-review handoff-checkpoint; do
  rm -rf "${DEST:?}/${skill}"
  cp -r "${SRC}/plugin/skills/${skill}" "${DEST}/${skill}"
  echo "  ✓ ${skill}"
done

# The hooks. Belay's entries in settings.json are the ones whose
# command points at this script, so a re-run replaces them instead of
# adding a second set.
HOOKS_DIR="${CONFIG}/belay/hooks"
HOOK_SCRIPT="${HOOKS_DIR}/run-hook.sh"
SETTINGS="${CONFIG}/settings.json"

echo
mkdir -p "${CONFIG}/belay"
rm -rf "${HOOKS_DIR:?}"
cp -r "${SRC}/plugin/hooks" "$HOOKS_DIR"
# A clone that has run the tests has Python's cache folder in plugin/hooks.
rm -rf "${HOOKS_DIR:?}/__pycache__"
chmod +x "$HOOK_SCRIPT"
echo "  ✓ hooks in ${HOOKS_DIR}"

PY="$(command -v python3 2>/dev/null || true)"
# On macOS without the command line tools, /usr/bin/python3 is a stub that
# opens an install dialog instead of running.
if [ -n "$PY" ] && [ "$PY" = "/usr/bin/python3" ] \
   && [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
  xcode-select -p >/dev/null 2>&1 || PY=""
fi

print_hook_snippet() {
  cat <<EOF
{
  "hooks": {
    "SessionStart": [
      { "matcher": "startup|clear|compact",
        "hooks": [{ "type": "command", "command": "bash \"${HOOK_SCRIPT}\" instructions", "timeout": 30 }] },
      { "matcher": "compact",
        "hooks": [{ "type": "command", "command": "bash \"${HOOK_SCRIPT}\" restore", "timeout": 30 }] }
    ],
    "PreCompact": [
      { "hooks": [{ "type": "command", "command": "bash \"${HOOK_SCRIPT}\" instructions", "timeout": 30 }] }
    ],
    "PostCompact": [
      { "hooks": [{ "type": "command", "command": "bash \"${HOOK_SCRIPT}\" save", "timeout": 30 }] }
    ],
    "SubagentStop": [
      { "hooks": [{ "type": "command", "command": "bash \"${HOOK_SCRIPT}\" model-check", "timeout": 30 }] }
    ],
    "Stop": [
      { "hooks": [{ "type": "command", "command": "bash \"${HOOK_SCRIPT}\" model-report", "timeout": 30 }] }
    ]
  }
}
EOF
}

merge_status=0
if [ -n "$PY" ]; then
  "$PY" - "$SETTINGS" "$HOOK_SCRIPT" <<'MERGE' || merge_status=$?
import json
import os
import sys
import tempfile
import time

path, script = sys.argv[1], sys.argv[2]


def entry(mode, matcher=None):
    # handoff.py caps its own git work at about 5 seconds.
    group = {"hooks": [{"type": "command",
                        "command": 'bash "%s" %s' % (script, mode),
                        "timeout": 30}]}
    if matcher:
        group = dict([("matcher", matcher)] + list(group.items()))
    return group


ours = {
    "SessionStart": [entry("instructions", "startup|clear|compact"),
                     entry("restore", "compact")],
    "PreCompact": [entry("instructions")],
    "PostCompact": [entry("save")],
    "SubagentStop": [entry("model-check")],
    "Stop": [entry("model-report")],
}

# Write through a symlink (stow, home-manager) instead of replacing it.
shown = path
path = os.path.realpath(path)


def give_up(verb, err):
    print("  \u2022 I couldn't %s %s (%s), so I left it alone."
          % (verb, shown, getattr(err, "strerror", None) or err))
    sys.exit(4)


old = None
mode = 0o644
settings = {}
if os.path.exists(path):
    try:
        mode = os.stat(path).st_mode & 0o777
        with open(path, encoding="utf-8") as f:
            old = f.read()
    except (OSError, UnicodeDecodeError) as err:
        give_up("read", err)
    try:
        settings = json.loads(old) if old.strip() else {}
    except ValueError:
        sys.exit(2)
if not isinstance(settings, dict):
    sys.exit(2)
hooks = settings.setdefault("hooks", {})
if not isinstance(hooks, dict):
    sys.exit(2)
if any(not isinstance(groups, list) for groups in hooks.values()):
    sys.exit(2)

for event, groups in list(hooks.items()):
    kept = []
    for group in groups:
        inner = group.get("hooks") if isinstance(group, dict) else None
        if isinstance(inner, list):
            mine = [h for h in inner if isinstance(h, dict)
                    and script in str(h.get("command", ""))]
            if mine:
                inner = [h for h in inner if h not in mine]
                if not inner:
                    continue
                group = dict(group, hooks=inner)
        kept.append(group)
    hooks[event] = kept
for event, groups in ours.items():
    hooks.setdefault(event, []).extend(groups)

new = json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
if new == old:
    sys.exit(3)
tmp = backup = None
try:
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".settings-")
    os.fchmod(fd, mode)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new)
    if old is not None:
        stamp = time.strftime("%Y%m%d-%H%M%S")
        backup = "%s.bak-belay-%s" % (path, stamp)
        n = 1
        while os.path.exists(backup):
            n += 1
            backup = "%s.bak-belay-%s-%d" % (path, stamp, n)
        # Settings can hold keys under "env", so the backup gets the
        # original's mode from the start, never the umask's.
        fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(old)
    os.replace(tmp, path)
except OSError as err:
    # Leave nothing behind: a stray backup would look like a real one.
    for leftover in (tmp, backup):
        if leftover:
            try:
                os.unlink(leftover)
            except OSError:
                pass
    give_up("write", err)
if backup:
    print("    backup of the old file: " + backup)
MERGE
  case "$merge_status" in
    0) echo "  ✓ registered the hooks in ${SETTINGS}" ;;
    3) echo "  ✓ hooks already registered in ${SETTINGS}" ;;
    4)
      echo "    Merge this into it yourself to turn the hooks on:"
      echo
      print_hook_snippet
      ;;
    *)
      echo "  • ${SETTINGS} isn't JSON I can safely edit, so I left it alone."
      echo "    Merge this into it yourself to turn the hooks on:"
      echo
      print_hook_snippet
      ;;
  esac
else
  echo "  • No python3 here, so I left ${SETTINGS} alone."
  echo "    The hooks need python3 to save and restore notes. Once you have it,"
  echo "    re-run this script, or merge this into settings.json yourself:"
  echo
  print_hook_snippet
fi

# The global CLAUDE.md makes Belay instruction-strength in every session.
# Never overwrite an existing one. That file is yours.
GLOBAL_MD="${CONFIG}/CLAUDE.md"
echo
if [ ! -f "$GLOBAL_MD" ]; then
  cp "${SRC}/templates/CLAUDE.md" "$GLOBAL_MD"
  echo "  ✓ global CLAUDE.md, so Belay applies in every session"
else
  echo "  • You already have ${GLOBAL_MD}, so I left it alone."
  echo "    Merge the bullets from templates/CLAUDE.md into it yourself"
  echo "    if you want Belay to apply in every session, not just when skills trigger."
fi

echo
echo "Done. Start a new Claude Code session to pick up the skills and hooks."
echo "One more thing: the two review skills use the Codex CLI, so run 'codex login'"
echo "when you get a chance. Without it they fall back to internal review. Nothing blocks."
