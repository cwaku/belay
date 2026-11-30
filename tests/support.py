"""Helpers shared by the hook and installer tests.

Everything runs the real entry points as subprocesses, with HOME,
CLAUDE_CONFIG_DIR and BELAY_HANDOFF_DIR pointed at temp dirs, so no test
can touch a real ~/.claude.
"""

import json
import re
import os
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOKS = os.path.join(REPO, "plugin", "hooks")
WRAPPER = os.path.join(HOOKS, "run-hook.sh")
BASH = shutil.which("bash") or "/bin/bash"

# Trimmed from a real probe session on Claude Code 2.1.332, paths made generic.
PREAMBLE = (
    "This session is being continued from a previous conversation that ran out"
    " of context. The summary below covers the earlier portion of the"
    " conversation.\n\n<system-reminder>\n<tools-used-before-summary>"
    "</tools-used-before-summary>\n</system-reminder>\nSummary:\n"
)
TAIL = (
    "\n\nIf you need specific details from before compaction (like exact code"
    " snippets, error messages, or content you generated), read the full"
    " transcript at: /home/user/.claude/projects/-work-repo/s1.jsonl\n"
    "Continue the conversation from where it left off without asking the user"
    " any further questions."
)

DEFAULT_SUMMARY = """1. Primary Request and Intent:
   The user is working in a small repo. They set a session code word and gave a standing file restriction.

2. Key Technical Concepts:
   - KEYCONCEPT-ONLY: the repo has no Makefile.

3. Files and Code Sections:
   - FILES-ONLY: no files were read.

4. Errors and fixes:
   - `make test` fails with no Makefile in the repo. Fix: use `sh run.sh`.

5. Problem Solving:
   - PROBLEM-ONLY: resolved by using `sh run.sh`.

6. All user messages:
   - "Standing instruction: never touch a.txt."

7. Pending Tasks:
   - None.

8. Current Work:
   - Nothing is in progress.

9. Optional Next Step:
   - None."""


def handoff_summary(tag, traps="none", decisions="none", failed="none",
                    standing="none", goal=None, nxt=None):
    """A summary in the shape compact-instructions.md asks for."""
    return (
        "1. Primary Request and Intent:\n   Work on {tag}.\n\n"
        "2. Key Technical Concepts:\n   - KEYCONCEPT-{tag}\n\n"
        "4. Errors and fixes:\n   - ERRORS-{tag}\n\n"
        "Handoff note\n"
        "### Goal\n{goal}\n"
        "### Active files\nsrc/app.py: entry point\n"
        "### Current state\nhalf done\n"
        "### Changes made\nnone\n"
        "### Failed attempts\n{failed}\n"
        "### Traps\n{traps}\n"
        "### Decisions\n{decisions}\n"
        "### Standing instructions\n{standing}\n"
        "### How to verify\npython3 -m unittest: ok\n"
        "### Still running or waiting\nnone\n"
        "### Next\n{nxt}\n"
    ).format(tag=tag, goal=goal or "GOAL-" + tag, failed=failed, traps=traps,
             decisions=decisions, standing=standing, nxt=nxt or "NEXT-" + tag)


def postcompact_text(core):
    return ("<analysis>\nI reviewed the chat.\n</analysis>\n\n<summary>\n"
            + core + "\n</summary>")


class Transcript(object):
    """Builds a transcript file shaped like the ones Claude Code writes."""

    def __init__(self, session="s1"):
        self.session = session
        self.lines = []
        self.n = 0

    def _ts(self, ts):
        if ts:
            return ts
        self.n += 1
        return "2026-11-30T09:%02d:%02d.000Z" % (self.n // 60, self.n % 60)

    def add(self, obj):
        self.lines.append(json.dumps(obj, separators=(",", ":")))

    def raw(self, text):
        self.lines.append(text)

    def user(self, content, ts=None, **extra):
        obj = {"parentUuid": None, "isSidechain": False, "type": "user",
               "message": {"role": "user", "content": content},
               "timestamp": self._ts(ts), "sessionId": self.session}
        obj.update(extra)
        self.add(obj)

    def tool_result(self, text):
        self.user([{"type": "tool_result", "tool_use_id": "t1",
                    "content": text}])

    def assistant(self, text):
        self.add({"type": "assistant", "timestamp": self._ts(None),
                  "message": {"role": "assistant",
                              "content": [{"type": "text", "text": text}]}})

    def boundary(self, trigger="auto", ts=None):
        self.add({"parentUuid": None, "type": "system",
                  "subtype": "compact_boundary",
                  "content": "Conversation compacted", "isMeta": False,
                  "timestamp": self._ts(ts),
                  "compactMetadata": {"trigger": trigger, "preTokens": 20147}})

    def summary(self, core, ts=None, trigger="auto"):
        ts = self._ts(ts)
        self.boundary(trigger=trigger, ts=ts)
        self.user(PREAMBLE + core + TAIL, ts=ts, isVisibleInTranscriptOnly=True,
                  isCompactSummary=True)
        # Claude Code also logs the request it sends after a compaction,
        # which repeats the summary text. It must not count as a summary.
        self.add({"type": "api-request-blob",
                  "message": {"content": PREAMBLE + core + TAIL}})

    def write(self, path):
        with open(path, "w") as f:
            for line in self.lines:
                f.write(line + "\n")
        return path


def git(cwd, *args, **kw):
    env = dict(os.environ)
    env.update({"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com",
                "GIT_COMMITTER_NAME": "t",
                "GIT_COMMITTER_EMAIL": "t@example.com"})
    date = kw.get("date")
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    out = subprocess.run(["git", "-C", cwd] + list(args), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         universal_newlines=True, check=True)
    return out.stdout.strip()


def commit(cwd, msg, date=None):
    with open(os.path.join(cwd, "log.txt"), "a") as f:
        f.write(msg + "\n")
    git(cwd, "add", "log.txt")
    git(cwd, "commit", "-q", "-m", msg, date=date)
    return git(cwd, "rev-parse", "HEAD")


def make_repo(path, branch="main", date="2026-01-01T00:00:00+00:00"):
    os.makedirs(path)
    git(path, "init", "-q")
    git(path, "symbolic-ref", "HEAD", "refs/heads/" + branch)
    return commit(path, "init", date=date)


class HookTestCase(unittest.TestCase):
    """Gives each test a temp HOME, a notes dir and a project folder."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="belay-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        self.notes = os.path.join(self.tmp, "notes")
        self.project = os.path.join(self.tmp, "project")
        self.transcript = os.path.join(self.tmp, "s1.jsonl")

    def env(self, **extra):
        env = dict(os.environ)
        for key in ("CLAUDE_CONFIG_DIR", "BELAY_HANDOFF_DIR",
                    "CLAUDE_PLUGIN_ROOT"):
            env.pop(key, None)
        env["HOME"] = self.home
        env["BELAY_HANDOFF_DIR"] = self.notes
        for key, value in extra.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        return env

    def run_hook(self, mode, payload, env=None, timeout=30):
        if not isinstance(payload, str):
            payload = json.dumps(payload)
        return subprocess.run([BASH, WRAPPER, mode], input=payload,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              universal_newlines=True,
                              env=env or self.env(), timeout=timeout)

    def payload(self, event, **fields):
        data = {"session_id": "s1", "transcript_path": self.transcript,
                "cwd": self.project, "hook_event_name": event}
        data.update(fields)
        return data

    def save(self, core=None, trigger="manual", **kw):
        fields = {"trigger": trigger}
        if core is not None:
            fields["compact_summary"] = postcompact_text(core)
        return self.run_hook("save", self.payload("PostCompact", **fields),
                             **kw)

    def restore(self, source="compact", **kw):
        return self.run_hook(
            "restore", self.payload("SessionStart", source=source), **kw)

    def session_dir(self, cwd=None, session="s1"):
        key = re.sub(r"[^A-Za-z0-9]", "-", cwd or self.project)
        return os.path.join(self.notes, key, session)

    def note_files(self, cwd=None):
        d = self.session_dir(cwd)
        if not os.path.isdir(d):
            return []
        return sorted(os.path.join(d, n) for n in os.listdir(d)
                      if n.endswith(".md"))

    def read_note(self, path):
        with open(path) as f:
            text = f.read()
        lines = text.split("\n")
        assert lines[0] == "---", text[:200]
        end = lines.index("---", 1)
        meta = {}
        worktrees = []
        for line in lines[1:end]:
            key, _, value = line.partition(": ")
            if key == "worktree":
                worktrees.append(value)
            else:
                meta[key] = value
        meta["worktrees"] = worktrees
        return meta, "\n".join(lines[end + 1:])
