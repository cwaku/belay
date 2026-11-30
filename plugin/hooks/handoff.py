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
import traceback

# Claude Code replaces hook output over about 10KB with a 2KB preview.
MAX_OUTPUT = 7800
GIT_TIMEOUT = 2
MAX_WORKTREES = 8
MSG_CUT = 300
LINE_CUT = 400
# How long a note that is not in the transcript yet counts as the summary
# being restored right now. See is_current().
FRESH_SECONDS = 60
LOG_LIMIT = 1024 * 1024

HANDOFF_HEADINGS = (
    "Goal", "Active files", "Current state", "Changes made",
    "Failed attempts", "Traps", "Decisions", "Standing instructions",
    "How to verify", "Still running or waiting", "Next",
)
LASTING = ("Failed attempts", "Traps", "Decisions", "Standing instructions")

HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s*|\*\*\s*)(%s)\s*:?\s*(?:\*\*)?\s*:?\s*$"
    % "|".join(re.escape(h) for h in HANDOFF_HEADINGS), re.I)
ANY_HEADING_RE = re.compile(r"^\s*#{1,6}\s")
# A default section title such as "4. Errors and fixes:". Numbered list
# items inside a Handoff note section must not end that section.
NUMBERED_RE = re.compile(r"^\d+\.\s+[A-Z][A-Za-z ]*:\s*$")
ERRORS_RE = re.compile(r"^\d+\.\s*Errors and fixes\s*:?\s*$", re.I)
TAIL_MARK = "\nIf you need specific details from before compaction"

# Without GIT_OPTIONAL_LOCKS=0, git status takes the index lock and can make
# the user's own git command fail while the hook runs.
GIT_ENV = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")


def log_error():
    sys.stderr.write("belay handoff %s\n" % now().isoformat())
    traceback.print_exc(file=sys.stderr)


def now():
    return datetime.datetime.now().astimezone().replace(microsecond=0)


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
    """Returns (returncode, stdout). (None, "") if git is missing or slow."""
    try:
        p = subprocess.run(["git", "-C", cwd] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           stdin=subprocess.DEVNULL, env=GIT_ENV,
                           timeout=GIT_TIMEOUT)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None, ""
    return p.returncode, p.stdout.decode("utf-8", "replace")


def git(cwd, *args):
    code, out = git_run(cwd, *args)
    return out if code == 0 else None


def worktrees(cwd):
    out = git(cwd, "worktree", "list", "--porcelain")
    if not out:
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
    return [w for w in found if not w.get("bare")][:MAX_WORKTREES]


def toplevel(cwd):
    out = git(cwd, "rev-parse", "--show-toplevel")
    return out.strip() if out else None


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

    Returns (summaries, messages). Summaries are dicts with core, ts and
    trigger, oldest first. Messages are the person's own messages from
    before the last compact boundary, oldest first, already cut.
    """
    summaries, messages = [], []
    trigger, cut_at = "", 0
    if not isinstance(path, str) or not path:
        return summaries, messages
    try:
        f = open(path, "rb")
    except OSError:
        return summaries, messages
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
                if text:
                    messages.append(cut(text, MSG_CUT))
    return summaries, messages[:cut_at]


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
    trees = None
    for s in summaries:
        if os.path.exists(os.path.join(dirpath, core_hash(s["core"]) + ".md")):
            continue
        if trees is None:
            trees = worktrees(cwd)
        written = parse_ts(s["ts"]) or now()
        before = "--before=@%d" % int(written.timestamp())
        stamped = []
        for w in trees:
            sha = git(w["path"], "rev-list", "-1", before, "HEAD")
            stamped.append((w["path"], w["branch"],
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


def is_current(note, transcript_hashes):
    """True if this note is the summary that was just written.

    When restore runs, the transcript does not hold the new summary yet, but
    it holds every earlier one. So a note whose summary is not in the
    transcript is the new one, saved by a PostCompact hook that ran first.
    The age check covers a transcript that is missing or unreadable: then
    nothing matches, and only a note written in the last minute is held back.
    """
    if note["hash"] in transcript_hashes:
        return False
    age = (now() - note["written"]).total_seconds()
    return age < FRESH_SECONDS


def none_line(line):
    return line.strip().lstrip("-*• ").rstrip(".").strip().lower() in (
        "none", "n/a", "")


def lasting_sections(core):
    """[(title, [lines])] from a Handoff note, else from Errors and fixes."""
    lines = core.split("\n")
    sections, current = {}, None
    found = False
    for line in lines:
        m = HEADING_RE.match(line)
        if m:
            found = True
            name = next(h for h in HANDOFF_HEADINGS
                        if h.lower() == m.group(1).lower())
            current = name if name in LASTING else None
            if current and current not in sections:
                sections[current] = []
            continue
        if ANY_HEADING_RE.match(line) or NUMBERED_RE.match(line):
            current = None
            continue
        if current:
            sections[current].append(line)
    if found:
        return [(name, sections[name]) for name in LASTING if name in sections]
    body, inside = [], False
    for line in lines:
        if ERRORS_RE.match(line):
            inside = True
            continue
        if inside and (NUMBERED_RE.match(line) or ANY_HEADING_RE.match(line)):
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


def repo_part(cwd, trees):
    if not trees:
        if toplevel(cwd) is None:
            return ["Repo state now: %s is not a git repo." % cwd]
        return ["Repo state now: git did not answer for %s." % cwd]
    lines = ["Repo state now:"]
    for w in trees:
        status = git(w["path"], "status", "--porcelain")
        if status is None:
            dirty = "uncommitted count unknown"
        else:
            n = len([l for l in status.split("\n") if l.strip()])
            dirty = plural(n, "uncommitted file")
        lines.append("- %s on %s at %s, %s" % (
            w["path"], w["branch"] or "?", (w["sha"] or "?")[:7], dirty))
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
        out = git(cwd, "rev-list", "--count", "--since=@%d" % int(mtime),
                  "HEAD")
        if out and out.strip().isdigit():
            since = ", %s since" % plural(int(out.strip()), "commit")
    age = (now() - datetime.datetime.fromtimestamp(mtime).astimezone())
    return ["Checkpoint: %s, changed %s%s. It holds the task graph. The"
            " summary wins on anything newer." % (
                path, ago(age.total_seconds()), since)]


def note_header(note, cwd, top):
    written = note["written"].strftime("%Y-%m-%d %H:%M %z")
    head = "Note of %s" % written
    trees = note["trees"]
    if not trees:
        return head
    tree = trees[0]
    for t in trees:
        if top and t[0] == top:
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


def notes_entries(notes, cwd, top, limit):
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
            for line in body:
                key = " ".join(line.split()).lower()
                if none_line(line) or key in seen:
                    continue
                seen.add(key)
                if header is None:
                    header = note_header(note, cwd, top)
                prefix = []
                if first:
                    prefix.append(("top", "Lasting parts of earlier notes,"
                                          " newest first:"))
                    first = False
                prefix += [(("note", note["hash"]), "\n" + header + ":"),
                           (("title", note["hash"], title), title + ":")]
                entry = (prefix, cut(line.rstrip(), LINE_CUT))
                total += sum(utf8_len(p[1]) + 1 for p in prefix)
                total += utf8_len(entry[1]) + 1
                yield entry
                if total > limit:
                    return


def message_entries(messages, limit):
    total = 0
    prefix = [("top", "Messages the user typed before the compaction prior"
                      " to this one, newest first, word for word. The summary"
                      " above covers the ones since:")]
    for text in reversed(messages):
        line = "- " + text.replace("\n", "\n  ")
        total += utf8_len(line) + 1
        yield (prefix, line)
        prefix = []
        if total > limit:
            return


def cost(lines):
    return sum(utf8_len(line) + 1 for line in lines)


def render(entries, cap):
    """Fit entries into cap bytes, oldest entries first.

    Each entry is (prefix, line), where prefix is a list of (key, text) the
    line needs above it. A prefix is printed once, the first time an entry
    that needs it fits.
    """
    out, used, printed = [], 0, set()
    for prefix, line in entries:
        new = [p for p in prefix if p[0] not in printed]
        texts = [p[1] for p in new] + [line]
        if used + cost(texts) > cap:
            break
        out += texts
        printed.update(p[0] for p in new)
        used += cost(texts)
    return out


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

    summaries, messages = [], []
    try:
        summaries, messages = scan_transcript(transcript)
    except Exception:
        log_error()
    if dirpath:
        try:
            make_private_dirs(dirpath)
            backfill(dirpath, session, cwd, summaries)
        except Exception:
            log_error()
    hashes = set(core_hash(s["core"]) for s in summaries)
    notes = [n for n in load_notes(dirpath) if not is_current(n, hashes)] \
        if dirpath else []
    notes.sort(key=lambda n: n["written"], reverse=True)

    top = toplevel(cwd)
    trees = worktrees(cwd)
    head = ["Belay handoff after a compaction. The summary above is the"
            " newest note. Below are the repo as it is now and the lasting"
            " parts of earlier notes."]
    repo = capped(repo_part(cwd, trees), 1500)
    check = []
    try:
        check = capped(checkpoint_part(cwd, top), 700)
    except Exception:
        log_error()
    tail = capped(["Notes: %s. Full transcript: %s. Check them for anything"
                   " missing here." % (dirpath or notes_root(),
                                       transcript or "unknown")], 900)

    fixed = [head, repo, check]
    used = sum(cost(p) + 1 for p in fixed + [tail] if p)
    # Two more blank lines separate the notes and messages parts.
    room = max(0, MAX_OUTPUT - used - 4)

    note_list, msg_list = [], []
    try:
        note_list = list(notes_entries(notes, cwd, top, room))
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
        text = raw[:MAX_OUTPUT].decode("utf-8", "ignore")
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
        trees = [(w["path"], w["branch"], w["sha"]) for w in worktrees(cwd)]
        write_note(dirpath, session, core, now(), "postcompact",
                   data.get("trigger"), cwd, "live", trees)
    summaries, _ = scan_transcript(data.get("transcript_path"))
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
