"""Belay's subagent model check.

run-hook.sh calls this with one argument and the hook's JSON on stdin:

  model-check   SubagentStop. Read the subagent's transcript. If a reply came
                from a model other than the one asked for, warn the user and
                leave a line for the orchestrator.
  model-report  Stop. Hand any waiting lines for this session to the
                orchestrator, once.

The transcript format is internal to Claude Code and can change, so every
read fails quietly.

Standard library only. Must run on Python 3.8.
"""

import json
import os
import re
import sys
import time
import traceback

from handoff import load_line, notes_root

# Claude Code replaces hook output over about 10KB with a 2KB preview.
MAX_OUTPUT = 7800
STALE_SECONDS = 7 * 24 * 3600
FOLDER = "model-check"
INTRO = "Belay model check. These subagents did not run as routed:"
CLOSING = ("Tell the user in your reply. Don't count that work as done by the"
           " model you asked for: run it again, or say which model did it.")


def log_error():
    sys.stderr.write("belay model-check\n")
    traceback.print_exc(file=sys.stderr)


def normalize(model):
    """Returns a bare claude-* ID, or None when the value should be ignored."""
    if not isinstance(model, str):
        return None
    model = re.sub(r"\[[^\]]*\]$", "", model)
    model = re.sub(r"-\d{8}$", "", model)
    return model if model.startswith("claude-") else None


def clean(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^A-Za-z0-9._:-]", "", value)[:80]


def scan(path):
    """Returns (total, served counts, requested IDs, served IDs on mismatched
    lines, mismatches, refusals), or None if the file can't be read."""
    total = mismatches = refusals = 0
    served_counts = {}
    requested_ids = set()
    mismatch_served = set()
    counted = set()
    refused = set()
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                if '"assistant"' not in raw:
                    continue
                obj = load_line(raw)
                if not isinstance(obj, dict) or obj.get("type") != "assistant":
                    continue
                message = obj.get("message")
                if not isinstance(message, dict):
                    continue
                served = normalize(message.get("model"))
                if served is None:
                    continue
                # Claude Code writes one line per content block, so several
                # lines can be the same reply. A line with no id counts alone.
                reply = message.get("id")
                if not isinstance(reply, str) or not reply:
                    reply = None
                if reply is None or reply not in counted:
                    counted.add(reply)
                    total += 1
                    served_counts[served] = served_counts.get(served, 0) + 1
                    wanted = normalize(obj.get("requestedModel"))
                    if wanted is not None and wanted != served:
                        mismatches += 1
                        requested_ids.add(wanted)
                        mismatch_served.add(served)
                if (message.get("stop_reason") == "refusal"
                        and (reply is None or reply not in refused)):
                    refused.add(reply)
                    refusals += 1
    except OSError:
        return None
    return (total, served_counts, requested_ids, mismatch_served,
            mismatches, refusals)


def warning_line(data, result):
    total, counts, requested, mismatch_served, mismatches, refusals = result
    if not (mismatches or len(counts) > 1 or refusals):
        return None
    agent_type = clean(data.get("agent_type"))
    agent_id = clean(data.get("agent_id"))
    text = "Belay: subagent"
    if agent_type:
        text += " " + agent_type
    if agent_id:
        text += " (%s)" % agent_id
    text += " did not run as routed."
    if mismatches:
        text += " Asked for %s, but %d of %d replies came from %s." % (
            ", ".join(sorted(clean(m) for m in requested)), mismatches, total,
            ", ".join(sorted(clean(m) for m in mismatch_served)))
    elif len(counts) > 1:
        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        text += " Its replies came from more than one model: %s." % ", ".join(
            "%s (%d)" % (clean(m), n) for m, n in ranked)
    if refusals:
        text += " %d of %d replies were refusals." % (refusals, total)
    return text


def pending_path(session):
    if not isinstance(session, str):
        return None
    name = re.sub(r"[^A-Za-z0-9_.-]", "-", session)
    if name in ("", ".", ".."):
        return None
    return os.path.join(notes_root(), FOLDER, name + ".txt")


def remember(path, line):
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            if line in f.read().splitlines():
                return
    except OSError:
        pass
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def check(data):
    path = data.get("agent_transcript_path")
    if not isinstance(path, str) or not path:
        return
    result = scan(os.path.expanduser(path))
    if result is None:
        return
    line = warning_line(data, result)
    if line is None:
        return
    target = pending_path(data.get("session_id"))
    if target:
        try:
            remember(target, line)
        except OSError:
            log_error()
    # Never print "decision" or "hookSpecificOutput" here. On SubagentStop
    # they keep the subagent running instead of letting it finish.
    sys.stdout.write(json.dumps({"systemMessage": line}) + "\n")


def delete_stale():
    folder = os.path.join(notes_root(), FOLDER)
    cutoff = time.time() - STALE_SECONDS
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if not name.endswith(".txt"):
            continue
        path = os.path.join(folder, name)
        try:
            if os.stat(path).st_mtime < cutoff:
                os.remove(path)
        except OSError:
            pass
    # run-hook.sh skips Python on a Stop while this folder doesn't exist.
    try:
        os.rmdir(folder)
    except OSError:
        pass


def build_report(lines):
    """Keeps lines from the top while the whole output fits MAX_OUTPUT."""
    lines = list(dict.fromkeys(lines))
    best = None
    for count in range(len(lines) + 1):
        left = len(lines) - count
        more = ["- and %d more" % left] if left else []
        text = "\n".join([INTRO] + ["- " + ln for ln in lines[:count]]
                         + more + [CLOSING])
        out = json.dumps({"hookSpecificOutput": {
            "hookEventName": "Stop", "additionalContext": text}})
        if len(out.encode("utf-8")) > MAX_OUTPUT:
            break
        best = out
    return best


def report(data):
    delete_stale()
    # Output from this hook makes Claude continue, and that turn ends in
    # another Stop. stop_hook_active is set on that second Stop, so it must
    # print nothing or the two would loop.
    if data.get("stop_hook_active"):
        return
    path = pending_path(data.get("session_id"))
    if not path:
        return
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [ln.strip() for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return
    if not lines:
        return
    # Delete before printing, so a line can't be delivered twice even when
    # something later in this run fails.
    try:
        os.remove(path)
    except OSError:
        return
    try:
        os.rmdir(os.path.dirname(path))
    except OSError:
        pass
    out = build_report(lines)
    if out:
        sys.stdout.write(out + "\n")


def main(argv):
    mode = argv[1] if len(argv) > 1 else ""
    try:
        data = json.loads(sys.stdin.read() or "null")
    except ValueError:
        return 0
    if not isinstance(data, dict):
        return 0
    if mode == "model-check":
        check(data)
    elif mode == "model-report":
        report(data)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception:
        log_error()
        sys.exit(1)
