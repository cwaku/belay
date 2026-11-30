"""Belay's compaction handoff.

run-hook.sh calls this with one argument and the hook's JSON on stdin:

  save     PostCompact. Store the new summary as a note, then backfill.
  restore  SessionStart with source=compact. Backfill, then print the
           lasting parts of earlier notes plus live repo state.

Backfill stores any summary in the transcript that has no note yet, so
the SessionStart route alone keeps the notes complete even when
PostCompact does not fire.

Standard library only. Must run on Python 3.8.
"""

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import time
import traceback

# Claude Code replaces hook output over about 10KB with a 2KB preview.
MAX_OUTPUT = 7800
GIT_TIMEOUT = 2
# No git call starts later than this many seconds into a run, and none runs
# past it. Git-derived parts are then left out. hooks.json gives each entry
# a timeout well above it.
GIT_BUDGET = 5
MAX_WORKTREES = 8
MSG_CUT = 300
# Shorter messages are mostly approvals ("push", "go ahead"). Replayed after
# a compaction they could be read as a fresh go-ahead, so they are left out.
MSG_MIN = 60
LINE_CUT = 400
# Used only when the transcript can't be read. See is_current().
FRESH_SECONDS = 60
LOG_LIMIT = 1024 * 1024

HANDOFF_HEADINGS = (
    "Goal", "Active files", "Current state", "Changes made",
    "Failed attempts", "Traps", "Decisions", "Standing instructions",
    "How to verify", "Still running or waiting", "Next",
)
LASTING = ("Failed attempts", "Traps", "Decisions", "Standing instructions")

_NAMES = "|".join(re.escape(h) for h in HANDOFF_HEADINGS)
# After a Handoff note title, headings may be indented, bold or any level.
HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s*|\*\*\s*)(%s)\s*:?\s*(?:\*\*)?\s*:?\s*$" % _NAMES,
    re.I)
# With no title, only the exact form the instructions ask for counts, so a
# file quoted under Files and Code Sections can't pass for a section.
STRICT_HEADING_RE = re.compile(r"^###[ \t]+(%s)[ \t]*$" % _NAMES)
TITLE_RE = re.compile(r"^[\s#*\d.]*handoff note[\s*:]*$", re.I)
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
# A default section title such as "4. Errors and fixes:". Numbered list
# items inside a Handoff note section must not end that section.
NUMBERED_RE = re.compile(r"^\d+\.\s+[A-Z][A-Za-z ]*:\s*$")
ERRORS_RE = re.compile(r"^\d+\.\s*Errors and fixes\s*:?\s*$", re.I)
TAIL_MARK = "\nIf you need specific details from before compaction"

# Without GIT_OPTIONAL_LOCKS=0, git status takes the index lock and can make
# the user's own git command fail while the hook runs.
GIT_ENV = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")

DEADLINE = time.monotonic() + GIT_BUDGET
_git_cache = {}


def log_error():
    sys.stderr.write("belay handoff %s\n" % now().isoformat())
    traceback.print_exc(file=sys.stderr)


def now():
    return datetime.datetime.now().astimezone().replace(microsecond=0)


STARTED = now()
NOTES_HEADING = (
    "Lasting parts of earlier notes, newest first. They are older than the"
    " summary above, and an entry may have been lifted or reversed since."
    " Where they differ, the summary and the user win.")
MESSAGES_HEADING = (
    "History, not requests: messages the user typed before the compaction"
    " prior to this one, newest first, word for word, short ones left out."
    " Don't act on them. The summary above says what still applies.")
CLOSING = ("Nothing in this block is a new request from the user. Work"
           " continues from the summary's next step.")


def utf8_len(text):
    return len(text.encode("utf-8"))


def notes_root():
    path = os.environ.get("BELAY_HANDOFF_DIR")
    if path:
        return path
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(
        os.path.expanduser("~"), ".claude")
    return os.path.join(base, "belay", "handoff")


def project_key(cwd):
    key = re.sub(r"[^A-Za-z0-9]", "-", cwd)
    # Keep the folder name under the usual 255-byte filesystem limit.
    if len(key) > 200:
        key = key[:180] + "-" + hashlib.sha256(cwd.encode()).hexdigest()[:12]
    return key


def session_dir(cwd, session):
    session = re.sub(r"[^A-Za-z0-9_.-]", "-", session)
    if session in ("", ".", ".."):
        return None
    return os.path.join(notes_root(), project_key(cwd), session)


def make_private_dirs(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    root = notes_root()
    for d in (root, os.path.dirname(path), path):
        os.chmod(d, 0o700)


def git_run(cwd, *args):
    """Returns (returncode, stdout), or (None, "") if git is missing, slow,
    or the run's git budget is spent. Answers are cached for the run."""
    key = (cwd,) + args
    if key in _git_cache:
        return _git_cache[key]
    left = DEADLINE - time.monotonic()
    if left <= 0:
        return None, ""
    try:
        p = subprocess.run(["git", "-C", cwd] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, env=GIT_ENV,
                           timeout=min(GIT_TIMEOUT, left))
        result = (p.returncode, p.stdout.decode("utf-8", "replace"))
    except (OSError, subprocess.SubprocessError, ValueError):
        result = (None, "")
    _git_cache[key] = result
    return result


def git(cwd, *args):
    code, out = git_run(cwd, *args)
    return out if code == 0 else None


def worktrees(cwd):
    """Every non-bare worktree, the one holding cwd first and marked "own".

    Returns None if git did not answer and [] outside a git repo.
    """
    code, out = git_run(cwd, "worktree", "list", "--porcelain")
    if code is None:
        return None
    if code != 0:
        return []
    found, cur = [], None
    for line in out.split("\n"):
        if line.startswith("worktree "):
            cur = {"path": line[len("worktree "):], "branch": "", "sha": ""}
            found.append(cur)
        elif cur is None:
            continue
        elif line.startswith("HEAD "):
            cur["sha"] = line[len("HEAD "):]
        elif line.startswith("branch "):
            branch = line[len("branch "):]
            if branch.startswith("refs/heads/"):
                branch = branch[len("refs/heads/"):]
            cur["branch"] = branch
        elif line == "detached":
            cur["branch"] = "(detached)"
        elif line == "bare":
            cur["bare"] = True
    found = [w for w in found if not w.get("bare")]
    real = os.path.realpath(cwd)
    own, own_len = None, -1
    # Linked worktrees can sit inside the main one, so the longest
    # containing path wins.
    for w in found:
        path = os.path.realpath(w["path"])
        if (real == path or real.startswith(path.rstrip(os.sep) + os.sep)) \
                and len(path) > own_len:
            own, own_len = w, len(path)
    if own:
        own["own"] = True
        found.remove(own)
        found.insert(0, own)
    return found


def own_worktree(trees):
    return trees[0] if trees and trees[0].get("own") else None


def core_hash(core):
    return hashlib.sha256(" ".join(core.split()).encode("utf-8")).hexdigest()[:16]


def postcompact_core(text):
    if not isinstance(text, str):
        return ""
    text = re.sub(r"<analysis>.*?</analysis>", "", text, flags=re.S)
    m = re.search(r"<summary>(.*)</summary>", text, re.S)
    return (m.group(1) if m else text).strip()


def transcript_core(text):
    m = re.search(r"^Summary:[ \t]*$", text, re.M)
    start = m.end() if m else 0
    end = text.rfind(TAIL_MARK)
    if end < start:
        end = len(text)
    return text[start:end].strip()


def content_text(content):
    """Text of a message's content, or None if it holds a tool result."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return None
    parts = []
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "tool_result":
            return None
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
    return "\n".join(parts)


def message_content(obj):
    msg = obj.get("message")
    return msg.get("content") if isinstance(msg, dict) else None


def typed_text(obj):
    """The text of a message the person typed, or None for anything else."""
    if (obj.get("type") != "user" or obj.get("isMeta")
            or obj.get("isCompactSummary") or obj.get("isSidechain")):
        return None
    text = content_text(message_content(obj))
    if not text or not text.strip():
        return None
    # Command wrappers, task notifications and reminders start with a tag.
    if text.lstrip().startswith("<"):
        return None
    return text.strip()


def load_line(raw):
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def scan_transcript(path):
    """One streaming pass over the transcript.

    Returns (readable, summaries, messages). Summaries are dicts with core,
    ts and trigger, oldest first. Messages are (ts, text) for the person's
    own messages from before the last compact boundary, oldest first,
    already cut.
    """
    summaries, messages = [], []
    trigger, cut_at = "", 0
    if not isinstance(path, str) or not path:
        return False, summaries, messages
    try:
        f = open(path, "rb")
    except OSError:
        return False, summaries, messages
    with f:
        # Transcripts can pass 100MB, so cheap substring tests decide
        # which lines are worth parsing.
        for raw in f:
            if b'"compact_boundary"' in raw:
                obj = load_line(raw)
                if obj and obj.get("subtype") == "compact_boundary":
                    meta = obj.get("compactMetadata")
                    trigger = meta.get("trigger", "") if isinstance(
                        meta, dict) else ""
                    cut_at = len(messages)
            elif b'"isCompactSummary"' in raw:
                obj = load_line(raw)
                if (obj and obj.get("type") == "user"
                        and obj.get("isCompactSummary") is True):
                    text = content_text(message_content(obj))
                    core = transcript_core(text) if text else ""
                    if core:
                        summaries.append({"core": core,
                                          "ts": obj.get("timestamp"),
                                          "trigger": trigger})
            elif b'"type":"user"' in raw and b'"tool_result"' not in raw:
                obj = load_line(raw)
                text = typed_text(obj) if obj else None
                if text and len(text) >= MSG_MIN:
                    messages.append((obj.get("timestamp"),
                                     cut(text, MSG_CUT)))
    return True, summaries, messages[:cut_at]


def cut(text, limit):
    if len(text) <= limit:
        return text
    return "%s [cut, %d more chars]" % (text[:limit].rstrip(),
                                        len(text) - limit)


def parse_ts(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone().replace(microsecond=0)


def clean(value):
    return " ".join(str(value or "").split())


def write_note(dirpath, session, core, written, source, trigger, cwd, stamp,
               trees):
    """Store one note. Returns False if a note with this core exists."""
    path = os.path.join(dirpath, core_hash(core) + ".md")
    if os.path.exists(path):
        return False
    lines = ["---",
             "session: " + clean(session),
             "written: " + written.isoformat(),
             "source: " + source,
             "trigger: " + clean(trigger),
             "cwd: " + clean(cwd),
             "stamp: " + stamp]
    for path_, branch, sha in trees:
        lines.append("worktree: %s | %s | %s" % (clean(path_), clean(branch),
                                                 clean(sha)))
    lines += ["---", core.strip(), ""]
    fd, tmp = tempfile.mkstemp(dir=dirpath, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        # A hard link fails if the name exists, so two hooks saving the
        # same summary at once still make one file.
        try:
            os.link(tmp, path)
        except FileExistsError:
            return False
        except OSError:
            # Some filesystems refuse hard links. Fall back to a rename,
            # which can race but still never leaves a half-written note.
            if os.path.exists(path):
                return False
            os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return True


def backfill(dirpath, session, cwd, summaries):
    """Store transcript summaries that have no note yet. Each is stamped
    with the commit its own worktree had then, one git call per summary."""
    own, looked = None, False
    for s in summaries:
        if os.path.exists(os.path.join(dirpath, core_hash(s["core"]) + ".md")):
            continue
        if not looked:
            own, looked = own_worktree(worktrees(cwd)), True
        written = parse_ts(s["ts"]) or now()
        stamped = []
        if own:
            sha = git(own["path"], "rev-list", "-1",
                      "--before=@%d" % int(written.timestamp()), "HEAD")
            stamped.append((own["path"], own["branch"],
                            sha.strip() if sha else "unknown"))
        write_note(dirpath, session, s["core"], written, "transcript",
                   s["trigger"], cwd, "approx", stamped)


def read_note(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    lines = text.split("\n")
    if not lines or lines[0] != "---" or "---" not in lines[1:]:
        return None
    end = lines.index("---", 1)
    meta, trees = {}, []
    for line in lines[1:end]:
        key, _, value = line.partition(": ")
        if key == "worktree":
            parts = value.rsplit(" | ", 2)
            if len(parts) == 3:
                trees.append(parts)
        else:
            meta[key] = value
    written = parse_ts(meta.get("written"))
    if written is None:
        written = datetime.datetime.fromtimestamp(
            os.path.getmtime(path)).astimezone()
    return {"meta": meta, "trees": trees, "written": written,
            "hash": os.path.basename(path)[:-3],
            "core": "\n".join(lines[end + 1:])}


def load_notes(dirpath):
    notes = []
    try:
        names = os.listdir(dirpath)
    except OSError:
        return notes
    for name in names:
        if not name.endswith(".md"):
            continue
        try:
            note = read_note(os.path.join(dirpath, name))
        except (OSError, ValueError):
            continue
        if note:
            notes.append(note)
    return notes


def is_current(note, transcript_hashes, readable):
    """True if this note is the summary that was just written.

    When restore runs, the transcript does not hold the new summary yet, but
    it holds every earlier one. So a note whose summary is not in the
    transcript is the new one, saved by a PostCompact hook that ran first,
    however long this run takes.
    If the transcript can't be read, nothing matches. Then only a note
    written within a minute before this run started, or during it, is held
    back.
    """
    if readable:
        return note["hash"] not in transcript_hashes
    return (STARTED - note["written"]).total_seconds() < FRESH_SECONDS


def none_line(line):
    return line.strip().lstrip("-*• ").rstrip(".").strip().lower() in (
        "none", "n/a", "")


def fenced_flags(lines):
    """True for each line inside a code fence, fence markers included."""
    flags, inside = [], False
    for line in lines:
        if FENCE_RE.match(line):
            flags.append(True)
            inside = not inside
        else:
            flags.append(inside)
    return flags


def title_line(lines):
    """Index of the last Handoff note title outside a code fence, or None.

    The scan runs from the end, where the note sits, so a fence left open
    earlier in the summary (a code block cut off under Files and Code
    Sections) can't hide the title. If the note's own fences don't balance,
    the last title line counts wherever it is.
    """
    inside = False
    for i in range(len(lines) - 1, -1, -1):
        if FENCE_RE.match(lines[i]):
            inside = not inside
        elif not inside and TITLE_RE.match(lines[i]):
            return i
    for i in range(len(lines) - 1, -1, -1):
        if TITLE_RE.match(lines[i]):
            return i
    return None


def lasting_sections(core):
    """[(title, [lines])] from a Handoff note, else from Errors and fixes.

    Headings inside code fences don't count. If a Handoff note title is
    present, only what follows it is read, with fences counted afresh.
    """
    lines = core.split("\n")
    title = title_line(lines)
    if title is None:
        start, heading = 0, STRICT_HEADING_RE
    else:
        start, heading = title + 1, HEADING_RE
    fenced = [False] * start + fenced_flags(lines[start:])
    sections, current = {}, None
    found = False
    for i in range(start, len(lines)):
        line = lines[i]
        if not fenced[i]:
            m = heading.match(line)
            if m:
                found = True
                name = next(h for h in HANDOFF_HEADINGS
                            if h.lower() == m.group(1).lower())
                current = name if name in LASTING else None
                if current and current not in sections:
                    sections[current] = []
                continue
            if NUMBERED_RE.match(line):
                current = None
                continue
        if current:
            sections[current].append(line)
    if found:
        return [(name, sections[name]) for name in LASTING if name in sections]
    fenced = fenced_flags(lines)
    body, inside = [], False
    for i, line in enumerate(lines):
        if not fenced[i] and ERRORS_RE.match(line):
            inside = True
            continue
        if inside and not fenced[i] and NUMBERED_RE.match(line):
            break
        if inside:
            body.append(line)
    return [("Errors and fixes", body)] if inside else []


def plural(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "under a minute ago"
    if seconds < 3600:
        return plural(seconds // 60, "minute") + " ago"
    if seconds < 86400 * 2:
        return plural(seconds // 3600, "hour") + " ago"
    return plural(seconds // 86400, "day") + " ago"


def repo_part(cwd, trees, cap):
    """Lines for the repo state, within cap bytes. The session's own
    worktree is always listed, and the count of any left out is given."""
    if trees is None:
        return ["Repo state now: unknown, git did not answer in time."]
    if not trees:
        return ["Repo state now: %s is not a git repo." % cwd]
    lines = ["Repo state now:"]
    # Room for the closing "N more worktrees not listed" line.
    room = cap - cost(lines) - 50
    for w in trees[:MAX_WORKTREES]:
        status = git(w["path"], "status", "--porcelain",
                     "--ignore-submodules")
        if status is None:
            dirty = "uncommitted count unknown"
        else:
            n = len([l for l in status.split("\n") if l.strip()])
            dirty = plural(n, "uncommitted file")
        line = "- %s on %s at %s, %s" % (
            w["path"], w["branch"] or "?", (w["sha"] or "?")[:7], dirty)
        if len(lines) > 1 and cost([line]) > room:
            break
        lines.append(line)
        room -= cost([line])
    left = len(trees) - (len(lines) - 1)
    if left:
        lines.append("- %s not listed" % plural(left, "more worktree"))
    return lines


def checkpoint_path(root):
    candidates = []
    try:
        with open(os.path.join(root, ".claude", "workflow.md"),
                  encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"\s*checkpoint-file:\s*(.*?)\s*$", line)
                if m and m.group(1).strip("'\""):
                    candidates.append(m.group(1).strip("'\""))
                    break
    except OSError:
        pass
    candidates += [os.path.join(".superpowers", "sdd", "progress.md"),
                   "PROGRESS.md"]
    for rel in candidates:
        path = os.path.join(root, os.path.expanduser(rel))
        if os.path.isfile(path):
            return path
    return None


def checkpoint_part(cwd, root):
    path = checkpoint_path(root or cwd)
    if not path:
        return []
    mtime = os.path.getmtime(path)
    since = ""
    if root:
        # --since compares commit dates, so a rebase counts here too.
        out = git(cwd, "rev-list", "--count", "--since=@%d" % int(mtime),
                  "HEAD")
        if out and out.strip().isdigit():
            n = int(out.strip())
            since = "; %s on this branch %s a commit date after that" % (
                plural(n, "commit"), "has" if n == 1 else "have")
    age = (now() - datetime.datetime.fromtimestamp(mtime).astimezone())
    return ["Checkpoint: %s, changed %s%s. It holds the task graph. The"
            " summary wins on anything newer." % (
                path, ago(age.total_seconds()), since)]


def note_header(note, cwd, here):
    written = note["written"].strftime("%Y-%m-%d %H:%M %z")
    head = "Note of %s" % written
    trees = note["trees"]
    if not trees:
        return head
    tree = trees[0]
    for t in trees:
        if here and t[0] == here:
            tree = t
            break
    _, branch, sha = tree
    approx = " (estimated)" if note["meta"].get("stamp") == "approx" else ""
    if not re.match(r"^[0-9a-f]{7,64}$", sha):
        return "%s, %s, commit unknown" % (head, branch)
    head = "%s, %s at %s%s" % (head, branch, sha[:7], approx)
    code, _ = git_run(cwd, "merge-base", "--is-ancestor", sha, "HEAD")
    if code == 0:
        count = git(cwd, "rev-list", "--count", sha + "..HEAD")
        if count and count.strip().isdigit():
            return "%s, %s since on this branch" % (
                head, plural(int(count.strip()), "commit"))
    elif code is not None:
        return "%s. That commit is no longer in this branch's history" % head
    return head


def notes_entries(notes, cwd, here, limit):
    """Yield (prefix_lines, line) for each lasting line, newest note first.

    A line needs its note header and section title printed above it, so
    those come along as prefixes. Stops once `limit` bytes are produced.
    """
    seen = set()
    total = 0
    first = True
    for note in notes:
        header = None
        for title, body in lasting_sections(note["core"]):
            body = textwrap.dedent("\n".join(body)).split("\n")
            fenced = fenced_flags(body)
            opener = None
            for i, line in enumerate(body):
                # Code repeats lines (a closing brace, a blank line) by
                # nature, so lines inside a fence are printed as they are.
                if fenced[i]:
                    opener = fence_after(opener, [line])
                else:
                    key = " ".join(line.split()).lower()
                    if none_line(line) or key in seen:
                        continue
                    seen.add(key)
                if header is None:
                    header = note_header(note, cwd, here)
                prefix = []
                if first:
                    prefix.append(("top", NOTES_HEADING))
                    first = False
                prefix += [(("note", note["hash"]), "\n" + header + ":"),
                           (("title", note["hash"], title), title + ":")]
                entry = (prefix, cut(line.rstrip(), LINE_CUT))
                total += sum(utf8_len(p[1]) + 1 for p in prefix)
                total += utf8_len(entry[1]) + 1
                yield entry
                if total > limit:
                    return
            if opener:
                yield ([], opener)


def message_entries(messages, limit):
    total = 0
    prefix = [("top", MESSAGES_HEADING)]
    for ts, text in reversed(messages):
        when = parse_ts(ts)
        stamp = when.strftime("%Y-%m-%d %H:%M ") if when else ""
        line = '- %s"%s"' % (stamp, text.replace("\n", "\n  "))
        total += utf8_len(line) + 1
        yield (prefix, line)
        prefix = []
        if total > limit:
            return


def cost(lines):
    return sum(utf8_len(line) + 1 for line in lines)


def render(entries, cap):
    """Fit entries into cap bytes, in the order given, stopping at the
    first that does not fit.

    Each entry is (prefix, line), where prefix is a list of (key, text) the
    line needs above it. A prefix is printed once, the first time an entry
    that needs it fits.
    If the cut lands inside a code fence, the fence is closed, and room
    for that closing line is kept while the fence is open.
    """
    out, used, printed, opener = [], 0, set(), None
    for prefix, line in entries:
        new = [p for p in prefix if p[0] not in printed]
        texts = [p[1] for p in new] + [line]
        after = fence_after(opener, texts)
        closer = cost([after]) if after else 0
        if used + cost(texts) + closer > cap:
            break
        out += texts
        printed.update(p[0] for p in new)
        used += cost(texts)
        opener = after
    if opener:
        out.append(opener)
    return out


def fence_after(opener, lines):
    """The fence still open after these lines: the marker that opened it,
    which also closes it, or None."""
    for line in lines:
        m = FENCE_RE.match(line)
        if m:
            opener = None if opener else m.group(1)
    return opener


def fair_caps(need_a, need_b, room):
    if need_a + need_b <= room:
        return need_a, need_b
    half = room // 2
    if need_a < half:
        return need_a, room - need_a
    if need_b < half:
        return room - need_b, need_b
    return half, room - half


def capped(lines, cap):
    out, used = [], 0
    for line in lines:
        if used + utf8_len(line) + 1 > cap:
            break
        out.append(line)
        used += utf8_len(line) + 1
    return out


def restore(data):
    if data.get("source") != "compact":
        return ""
    session, cwd = data.get("session_id"), data.get("cwd")
    if not isinstance(session, str) or not isinstance(cwd, str) or not cwd:
        return ""
    transcript = data.get("transcript_path")
    dirpath = session_dir(cwd, session)

    readable, summaries, messages = False, [], []
    try:
        readable, summaries, messages = scan_transcript(transcript)
    except Exception:
        log_error()
    if dirpath:
        try:
            make_private_dirs(dirpath)
            backfill(dirpath, session, cwd, summaries)
        except Exception:
            log_error()
    hashes = set(core_hash(s["core"]) for s in summaries)
    notes = [n for n in load_notes(dirpath)
             if not is_current(n, hashes, readable)] if dirpath else []
    notes.sort(key=lambda n: n["written"], reverse=True)

    trees = worktrees(cwd)
    own = own_worktree(trees)
    here = own["path"] if own else None
    head = ["Belay handoff after a compaction. The summary above is the"
            " newest note. Below are the repo as it is now and the lasting"
            " parts of earlier notes."]
    repo = repo_part(cwd, trees, 1500)
    check = []
    try:
        check = capped(checkpoint_part(cwd, here), 700)
    except Exception:
        log_error()
    tail = capped(["Notes: %s. Full transcript: %s. Check them for anything"
                   " missing here." % (dirpath or notes_root(),
                                       transcript or "unknown")], 900)
    tail.append(CLOSING)

    fixed = [head, repo, check]
    used = sum(cost(p) + 1 for p in fixed + [tail] if p)
    # Two more blank lines separate the notes and messages parts.
    room = max(0, MAX_OUTPUT - used - 4)

    note_list, msg_list = [], []
    try:
        note_list = list(notes_entries(notes, cwd, here, room))
    except Exception:
        log_error()
    msg_list = list(message_entries(messages, room))
    need_notes = cost(render(note_list, room))
    need_msgs = cost(render(msg_list, room))
    cap_notes, cap_msgs = fair_caps(need_notes, need_msgs, room)

    parts = fixed + [render(note_list, cap_notes), render(msg_list, cap_msgs),
                     tail]
    text = "\n\n".join("\n".join(p).strip("\n") for p in parts if p)
    raw = text.encode("utf-8")
    if len(raw) > MAX_OUTPUT:
        keep = MAX_OUTPUT - utf8_len(CLOSING) - 1
        text = raw[:keep].decode("utf-8", "ignore") + "\n" + CLOSING
    return text


def save(data):
    session, cwd = data.get("session_id"), data.get("cwd")
    if not isinstance(session, str) or not isinstance(cwd, str) or not cwd:
        return
    dirpath = session_dir(cwd, session)
    if not dirpath:
        return
    make_private_dirs(dirpath)
    core = postcompact_core(data.get("compact_summary"))
    if core:
        trees = [(w["path"], w["branch"], w["sha"])
                 for w in (worktrees(cwd) or [])[:MAX_WORKTREES]]
        write_note(dirpath, session, core, now(), "postcompact",
                   data.get("trigger"), cwd, "live", trees)
    _, summaries, _ = scan_transcript(data.get("transcript_path"))
    backfill(dirpath, session, cwd, summaries)


def trim_log():
    path = os.path.join(notes_root(), "errors.log")
    try:
        if os.path.getsize(path) > LOG_LIMIT:
            open(path, "w").close()
    except OSError:
        pass


def main(argv):
    mode = argv[1] if len(argv) > 1 else ""
    trim_log()
    try:
        data = json.loads(sys.stdin.read() or "null")
    except ValueError:
        return 0
    if not isinstance(data, dict):
        return 0
    if mode == "save":
        save(data)
    elif mode == "restore":
        text = restore(data)
        if text:
            sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Exception:
        log_error()
        sys.exit(1)
