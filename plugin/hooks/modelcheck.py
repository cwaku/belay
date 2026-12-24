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

import errno
import json
import os
import re
import sys
import time
import traceback

try:
    import fcntl
except ImportError:  # No fcntl on Windows: the pending file goes unlocked.
    fcntl = None

from handoff import load_line, notes_root

# Claude Code replaces hook output over about 10KB with a 2KB preview.
MAX_OUTPUT = 7800
STALE_SECONDS = 7 * 24 * 3600
# How long one run of a hook waits for locks, added up over every file it
# opens. A lock covers one small read, write or delete, so a longer wait
# means its holder is stuck. Claude Code stops the hook at 30 seconds.
LOCK_WAIT = 3
# When this run's waiting ends. Set at the first lock that is busy.
lock_deadline = [None]
# A line longer than this is cut, so that one line always fits MAX_OUTPUT.
MAX_LINE = 6000
# The cut for a line that still doesn't fit, because JSON writes each of its
# characters as a six byte escape.
SHORT_LINE = 1000
NEW = ".new"
FOLDER = "model-check"
INTRO = "Belay model check. These subagents did not run as routed:"
CLOSING = ("Tell the user in your reply. Don't count that work as done by the"
           " model you asked for: run it again, or say which model did it.")


def log_error():
    sys.stderr.write("belay model-check\n")
    traceback.print_exc(file=sys.stderr)


def normalize(model):
    """Returns a bare claude-* ID, or None when the value should be ignored."""
    # The first pattern below is quadratic on a long run of "[".
    if not isinstance(model, str) or len(model) > 200:
        return None
    model = re.sub(r"\[[^\]]*\]$", "", model)
    model = re.sub(r"[-@]\d{8}$", "", model)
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
    asked = None
    asked_known = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                # The first request line holds the model the subagent was
                # started with. After a fallback Claude Code writes the
                # fallback model into each reply's requestedModel, so a run
                # that fell back on its first request agrees with itself.
                if not asked_known and '"api-request"' in raw:
                    obj = load_line(raw)
                    if isinstance(obj, dict) and obj.get("type") == "api-request":
                        asked_known = True
                        params = obj.get("params")
                        if isinstance(params, dict):
                            asked = normalize(params.get("model"))
                        continue
                if '"assistant"' not in raw:
                    continue
                obj = load_line(raw)
                if not isinstance(obj, dict) or obj.get("type") != "assistant":
                    continue
                message = obj.get("message")
                if not isinstance(message, dict):
                    continue
                served = normalize(message.get("model"))
                is_refusal = message.get("stop_reason") == "refusal"
                # A refusal counts whatever its model field holds: Claude
                # Code can write a placeholder there, and other providers
                # use IDs that don't start with claude-.
                if served is None and not is_refusal:
                    continue
                # Claude Code writes one line per content block, so several
                # lines can be the same reply. A line with no id counts alone.
                reply = message.get("id")
                if not isinstance(reply, str) or not reply:
                    reply = None
                if reply is None or reply not in counted:
                    counted.add(reply)
                    total += 1
                    if served is not None:
                        served_counts[served] = served_counts.get(served, 0) + 1
                        wanted = {asked, normalize(obj.get("requestedModel"))}
                        wanted -= {None, served}
                        if wanted:
                            mismatches += 1
                            requested_ids |= wanted
                            mismatch_served.add(served)
                if is_refusal and (reply is None or reply not in refused):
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


def make_folder(path):
    # makedirs can fail when another hook removes the folder halfway
    # through. The open that follows finds out and tries again.
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    except OSError:
        pass


def take_lock(fd):
    """True when fd now holds the lock. False where there is no lock to
    take: no fcntl, or a filesystem that refuses flock. Raises OSError when
    this run has waited LOCK_WAIT seconds for locks."""
    if fcntl is None:
        return False
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError as e:
            if e.errno not in (errno.EAGAIN, errno.EACCES):
                return False
            if lock_deadline[0] is None:
                lock_deadline[0] = time.monotonic() + LOCK_WAIT
            if time.monotonic() >= lock_deadline[0]:
                raise
        time.sleep(0.01)


def open_locked(path, flags):
    """Opens path and takes its lock. Returns (fd, locked), or (None, False)
    if the file isn't there, for a call that doesn't create it.

    A hook deletes the file while it holds the lock. A caller that opened
    the file before that and got the lock after it holds a file with no name,
    so the open is tried again until the name and the open file match."""
    for attempt in range(50):
        try:
            fd = os.open(path, flags, 0o600)
        except OSError as e:
            missing = isinstance(e, FileNotFoundError)
            if missing and not flags & os.O_CREAT:
                return None, False
            # macOS can answer EINVAL when the folder is removed mid-open.
            if not missing and e.errno != errno.EINVAL:
                raise
            # report() or delete_stale() removed the empty folder.
            make_folder(path)
            continue
        try:
            if not take_lock(fd):
                return fd, False
            if os.fstat(fd).st_ino == os.stat(path).st_ino:
                return fd, True
        except FileNotFoundError:
            pass
        except OSError:
            os.close(fd)
            raise
        os.close(fd)
    raise OSError("no lock on %s" % path)


def remove_open(f, path, locked):
    """Deletes path and closes f. Returns False if the delete failed.

    With the lock, the delete comes first, so no other hook can add a line
    in between. Without it there is nothing to hold, and Windows won't
    delete a file that is still open."""
    try:
        if locked:
            os.remove(path)
    except OSError:
        return False
    finally:
        f.close()
    if not locked:
        try:
            os.remove(path)
        except OSError:
            return False
    return True


def replace_open(f, path, locked, lines):
    """Puts lines in path in place of what it holds, and closes f. Returns
    False, with path as it was, if that failed.

    The lines go to a second file that then takes path's name, so a full
    disk can't leave path empty. A hook waiting for the lock sees that the
    name now points at another file and opens that one."""
    new = path + NEW
    try:
        fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
        # As in remove_open(): keep the lock across the swap, and where
        # there is none, close first for Windows.
        if not locked:
            f.close()
        os.replace(new, path)
        return True
    except OSError:
        try:
            os.remove(new)
        except OSError:
            pass
        return False
    finally:
        f.close()


def remember(path, line):
    make_folder(path)
    fd, _ = open_locked(path, os.O_RDWR | os.O_APPEND | os.O_CREAT)
    with os.fdopen(fd, "r+", encoding="utf-8", errors="replace") as f:
        if line in f.read().splitlines():
            return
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
        path = os.path.join(folder, name)
        try:
            if os.stat(path).st_mtime >= cutoff:
                continue
            # What a report left behind when it stopped halfway through
            # replace_open(). No hook opens these, so they need no lock.
            if name.endswith(NEW):
                os.remove(path)
                continue
            if not name.endswith(".txt"):
                continue
            # Read and write, because NFS refuses this lock on a file opened
            # for reading only.
            try:
                fd, locked = open_locked(path, os.O_RDWR)
            except PermissionError:
                fd, locked = open_locked(path, os.O_RDONLY)
            if fd is None:
                continue
            f = os.fdopen(fd)
            # Look again under the lock: a subagent can add a line between
            # the first look and the delete.
            if os.fstat(fd).st_mtime < cutoff:
                remove_open(f, path, locked)
            else:
                f.close()
        except OSError:
            pass
    # run-hook.sh skips Python on a Stop while this folder doesn't exist.
    try:
        os.rmdir(folder)
    except OSError:
        pass


def build_report(lines):
    """Returns (output, count): the hook output, and how many lines from the
    top it holds. It takes lines while the whole output fits MAX_OUTPUT."""
    best = None, 0
    for count in range(len(lines) + 1):
        left = len(lines) - count
        more = ["- %d more to follow" % left] if left else []
        text = "\n".join([INTRO] + ["- " + ln for ln in lines[:count]]
                         + more + [CLOSING])
        out = json.dumps({"hookSpecificOutput": {
            "hookEventName": "Stop", "additionalContext": text}})
        if len(out.encode("utf-8")) > MAX_OUTPUT:
            break
        best = out, count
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
        fd, locked = open_locked(path, os.O_RDWR)
    except OSError:
        return
    if fd is None:
        return
    # Read and delete under the lock, so a line that a subagent adds at the
    # same moment lands either in this read or in a new file for next time.
    f = os.fdopen(fd, "r+", encoding="utf-8", errors="replace")
    try:
        lines = [ln.strip() for ln in f.read().splitlines()]
    except OSError:
        f.close()
        return
    # Duplicates go before the cut, so two long lines that differ only past
    # MAX_LINE both arrive.
    lines = list(dict.fromkeys(ln for ln in lines if ln))
    shown = [ln[:MAX_LINE] for ln in lines]
    out, count = build_report(shown)
    if shown and not count:
        shown[0] = shown[0][:SHORT_LINE]
        out, count = build_report(shown)
    rest = lines[count:] if count else []
    # The file changes before anything is printed, so a line can't be
    # delivered twice even when something later in this run fails.
    if rest:
        # More lines than one hook output holds. The rest stay for the next
        # turn's Stop.
        if not replace_open(f, path, locked, rest):
            return
    else:
        if not remove_open(f, path, locked):
            return
        try:
            os.rmdir(os.path.dirname(path))
        except OSError:
            pass
    if out and count:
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
