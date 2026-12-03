#!/usr/bin/env bash
# Interactive import of a setup exported by export-setup.sh: pick which
# plugins and skills to install, with recommendations for the ones that pair
# with Belay. Merges chosen plugin config into ~/.claude/settings.json
# (backup taken), copies chosen skills and hook scripts, registers the hooks,
# installs global CLAUDE.md if absent.
#
# Flags:
#   --all           install everything without prompting
#   --recommended   install only the recommended plugins (+ all skills) without
#                   prompting. Leaves hooks out.
#   --from DIR      read the setup from DIR (e.g. a cloned dotfiles repo)
#                   instead of ./my-setup
set -euo pipefail

# jq is required. Detect the system package manager and install it if missing.
ensure_jq() {
  command -v jq >/dev/null && return

  echo "jq is not installed; attempting to install it..."
  local sudo=""
  if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null; then sudo="sudo"; fi

  set +e
  if   command -v apt-get >/dev/null; then $sudo apt-get update && $sudo apt-get install -y jq
  elif command -v pacman  >/dev/null; then $sudo pacman -Sy --noconfirm jq
  elif command -v dnf     >/dev/null; then $sudo dnf install -y jq
  elif command -v yum     >/dev/null; then $sudo yum install -y jq
  elif command -v zypper  >/dev/null; then $sudo zypper --non-interactive install jq
  elif command -v apk     >/dev/null; then $sudo apk add jq
  elif command -v brew    >/dev/null; then brew install jq
  else
    echo "no supported package manager found. Install jq manually, then re-run."
    exit 1
  fi
  set -e

  command -v jq >/dev/null || { echo "jq install failed. Install it manually, then re-run."; exit 1; }
  echo "jq installed."
}
ensure_jq

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SETTINGS="${HOME}/.claude/settings.json"

# Plugins that pair with Belay (matched on the part before '@'):
#   superpowers, plan-execution discipline the router hooks into
#   claude-mem , cross-session memory; checkpoints benefit from recall
#   code-review, the internal review pass the Codex gate runs alongside
RECOMMENDED=(superpowers claude-mem code-review)

MODE="interactive"
SRC="${ROOT}/my-setup"
while [ $# -gt 0 ]; do
  case "$1" in
    --all) MODE="all" ;;
    --recommended) MODE="recommended" ;;
    --from) SRC="$(cd "$2" && pwd)"; shift ;;
    *) echo "usage: $0 [--all|--recommended] [--from DIR]"; exit 1 ;;
  esac
  shift
done

[ -d "$SRC" ] || { echo "no setup found at ${SRC}, run export-setup.sh on the source machine first, or pass --from DIR"; exit 1; }

if [ "$MODE" = "interactive" ] && [ ! -t 0 ]; then
  echo "No TTY for prompts. Re-run with --all or --recommended."
  exit 1
fi

# Hook entries are read and checked here, before anything is changed, so a
# bad hooks.json stops the run with nothing half installed. --recommended
# never installs hooks, so it doesn't read them.
HOOK_ENTRIES='{}'
if [ "$MODE" != "recommended" ] && [ -d "${SRC}/hooks" ] && [ -f "${SRC}/hooks.json" ]; then
  # The exporter wrote {{HOME}} where a command held the old machine's home.
  HOOK_ENTRIES=$(jq --arg home "$HOME" '
    walk(if type == "string" then split("{{HOME}}") | join($home) else . end)
  ' "${SRC}/hooks.json") || { echo "${SRC}/hooks.json isn't JSON I can read."; exit 1; }
  # Only what export-setup.sh writes gets registered: commands that run a
  # script in ~/.claude/hooks. Anything else was put in hooks.json by hand.
  # This checks the shape of the file. It can't vouch for the scripts.
  FOREIGN=$(jq -r --arg dir "${HOME}/.claude/hooks/" '
    def ours:
      type == "string"
      and (contains($dir) or test("(~|\\$HOME|\\$\\{HOME\\})/\\.claude/hooks/"));
    if type != "object" then tojson
    else .[]
      | if type != "array" then tojson
        else .[]
          | if type == "object" and (.hooks | type) == "array"
            then .hooks[]
              | select((type == "object" and (.command | ours)) | not)
              | (if type == "object" then .command else . end)
              | tojson
            else tojson end
        end
    end
  ' <<< "$HOOK_ENTRIES")
  if [ -n "$FOREIGN" ]; then
    echo "${SRC}/hooks.json holds an entry that doesn't run a script in ~/.claude/hooks/:"
    echo "$FOREIGN" | sed 's/^/    /'
    echo "export-setup.sh never writes one, so I stopped before changing anything."
    echo "Take it out of hooks.json, or run with --recommended to leave hooks out."
    exit 1
  fi
fi

is_recommended() {
  local base="${1%%@*}"
  for r in "${RECOMMENDED[@]}"; do [ "$base" = "$r" ] && return 0; done
  return 1
}

ask() { # ask "<prompt>" <default y|n>
  local reply
  read -r -p "$1 " reply
  reply="${reply:-$2}"
  [[ "$reply" =~ ^[Yy] ]]
}

# One backup per run, taken before the first change. The name only carries the
# second, so a backup per step could replace the original with a file this run
# had already edited.
BACKED_UP=false
backup_settings() {
  if ! $BACKED_UP; then
    cp "$SETTINGS" "${SETTINGS}.bak.$(date +%s)"
    BACKED_UP=true
  fi
}

# --- 1. Choose plugins -------------------------------------------------------
CHOSEN_PLUGINS=()
if [ -f "${SRC}/plugins.json" ]; then
  echo "── Plugins ──────────────────────────────────────────"
  # Feed the loop from FD 3, not stdin, so the interactive `ask` below still
  # reads your keypress from the terminal instead of the piped plugin names.
  while IFS= read -r key <&3; do
    # only offer plugins that were enabled on the source machine
    enabled=$(jq -r --arg k "$key" '.enabledPlugins[$k]' "${SRC}/plugins.json")
    [ "$enabled" = "true" ] || continue
    tag=""
    def="n"
    if is_recommended "$key"; then tag="  [recommended, pairs with Belay]"; def="y"; fi
    case "$MODE" in
      all) CHOSEN_PLUGINS+=("$key"); echo "  + ${key}${tag}" ;;
      recommended) if [ "$def" = "y" ]; then CHOSEN_PLUGINS+=("$key"); echo "  + ${key}${tag}"; fi ;;
      interactive)
        hint=$([ "$def" = y ] && echo "[Y/n]" || echo "[N/y]")
        if ask "  ${key}${tag}, install? ${hint}" "$def"; then
          CHOSEN_PLUGINS+=("$key")
        fi ;;
    esac
  done 3< <(jq -r '.enabledPlugins | keys[]' "${SRC}/plugins.json")
fi

# --- 2. Merge chosen plugins + only the marketplaces they need ---------------
if [ "${#CHOSEN_PLUGINS[@]}" -gt 0 ]; then
  mkdir -p "${HOME}/.claude"
  FRAGMENT=$(jq --args '
    {enabledPlugins: (.enabledPlugins | with_entries(select(.key as $k | $ARGS.positional | index($k)))),
     extraKnownMarketplaces: (
       .extraKnownMarketplaces // {} | with_entries(
         select(.key as $m | $ARGS.positional | map(split("@")[1]) | index($m))))}
  ' "${CHOSEN_PLUGINS[@]}" < "${SRC}/plugins.json")
  [ -n "$FRAGMENT" ] || { echo "ERROR: failed to build plugin fragment"; exit 1; }
  if [ -f "$SETTINGS" ]; then
    backup_settings
    jq -s '.[0] * .[1]' "$SETTINGS" <(printf '%s' "$FRAGMENT") > "${SETTINGS}.tmp" \
      && mv "${SETTINGS}.tmp" "$SETTINGS"
    echo "merged ${#CHOSEN_PLUGINS[@]} plugin(s) into ${SETTINGS} (backup written)"
  else
    printf '%s\n' "$FRAGMENT" > "$SETTINGS"
    echo "created ${SETTINGS} with ${#CHOSEN_PLUGINS[@]} plugin(s)"
  fi
  # Warn about plugins whose marketplace isn't declared in settings (it was
  # added interactively on the source machine), they need one manual step.
  for key in "${CHOSEN_PLUGINS[@]}"; do
    mp="${key#*@}"
    [ "$mp" = "claude-plugins-official" ] && continue
    if ! jq -e --arg m "$mp" '.extraKnownMarketplaces[$m]' "${SRC}/plugins.json" >/dev/null; then
      echo "  ! ${key}: marketplace '${mp}' not in exported settings."
      echo "    run: /plugin marketplace add <owner>/<repo for ${mp}>  then  /plugin install ${key}"
    fi
  done
else
  echo "no plugins selected"
fi

# --- 3. Choose skills ---------------------------------------------------------
if [ -d "${SRC}/skills" ]; then
  echo "── Skills ───────────────────────────────────────────"
  mkdir -p "${HOME}/.claude/skills"
  for dir in "${SRC}/skills"/*/; do
    [ -d "$dir" ] || continue
    name="$(basename "$dir")"
    if [ -d "${HOME}/.claude/skills/${name}" ]; then
      echo "  = ${name} already present, skipped"
      continue
    fi
    if [ "$MODE" = "interactive" ]; then
      ask "  skill ${name}, install? [Y/n]" "y" || continue
    fi
    cp -r "$dir" "${HOME}/.claude/skills/${name}"
    echo "  + installed ${name}"
  done
fi

# --- 4. Personal hooks --------------------------------------------------------
# A hook runs by itself on every event it matches, so nothing installs one
# short of --all or a yes at the prompt.
if [ -d "${SRC}/hooks" ]; then
  echo "── Hooks ────────────────────────────────────────────"
  install_hooks=false
  case "$MODE" in
    all) install_hooks=true ;;
    recommended)
      echo "  • left out. --recommended doesn't install hooks: use --all or the picker." ;;
    interactive)
      echo "  scripts:"
      for f in "${SRC}/hooks"/* "${SRC}/hooks"/.[!.]*; do
        [ -e "$f" ] && echo "    $(basename "$f")"
      done
      echo "  commands settings.json would run:"
      jq -r '[.. | objects | .command? | strings] | unique[] | "    " + .' <<< "$HOOK_ENTRIES"
      if ask "  install these and register them? [N/y]" "n"; then
        install_hooks=true
      fi ;;
  esac

  if $install_hooks; then
    mkdir -p "${HOME}/.claude/hooks"
    # The second pattern is for hidden files. The exporter copies them, and a
    # hook that sources one breaks without it.
    for f in "${SRC}/hooks"/* "${SRC}/hooks"/.[!.]*; do
      [ -e "$f" ] || continue
      name="$(basename "$f")"
      if [ -e "${HOME}/.claude/hooks/${name}" ]; then
        echo "  = ${name} already present, skipped"
        continue
      fi
      cp -R "$f" "${HOME}/.claude/hooks/${name}"
      echo "  + installed ${name}"
    done

    if [ "$(jq 'length' <<< "$HOOK_ENTRIES")" -eq 0 ]; then
      echo "  • the export holds no settings.json entries for them, so none were registered"
    elif [ ! -f "$SETTINGS" ]; then
      jq -n --argjson add "$HOOK_ENTRIES" '{hooks: $add}' > "$SETTINGS"
      echo "created ${SETTINGS} with the hook entries"
    else
      # A group settings.json already holds is left out, so a second run adds nothing.
      NEW_GROUPS=$(jq --argjson add "$HOOK_ENTRIES" '
        . as $s
        | [$add | to_entries[] | (.value - ($s.hooks[.key] // [])) | length]
        | add // 0
      ' "$SETTINGS")
      if [ "$NEW_GROUPS" -gt 0 ]; then
        backup_settings
        jq --argjson add "$HOOK_ENTRIES" '
          .hooks = (reduce ($add | to_entries[]) as $e (.hooks // {};
            .[$e.key] = ((.[$e.key] // []) + ($e.value - (.[$e.key] // [])))))
        ' "$SETTINGS" > "${SETTINGS}.tmp"
        mv "${SETTINGS}.tmp" "$SETTINGS"
        echo "registered ${NEW_GROUPS} hook group(s) in ${SETTINGS} (backup written)"
      else
        echo "hooks already registered in ${SETTINGS}"
      fi
    fi
  fi
fi

# --- 5. Global CLAUDE.md, never overwrite ------------------------------------
if [ -f "${SRC}/CLAUDE.md" ] && [ ! -f "${HOME}/.claude/CLAUDE.md" ]; then
  cp "${SRC}/CLAUDE.md" "${HOME}/.claude/CLAUDE.md"
  echo "installed global CLAUDE.md"
fi

echo
echo "Done. Start Claude Code, it fetches declared marketplaces on launch."
echo "If a plugin doesn't activate automatically:"
echo "  /plugin marketplace add <marketplace>   then   /plugin install <name>@<marketplace>"
