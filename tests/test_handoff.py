import datetime
import json
import os
import re
import shutil
import stat
import time

from support import (DEFAULT_SUMMARY, HOOKS, HookTestCase, Transcript, commit,
                     git, handoff_summary, make_repo)

LASTING = ("Failed attempts", "Traps", "Decisions", "Standing instructions")
CLOSING = ("Nothing in this block is a new request from the user. Work"
           " continues from the summary's next step.")


def backdate(path, seconds):
    """Rewrite a note's written time to `seconds` ago."""
    with open(path) as f:
        text = f.read()
    when = time.strftime("%Y-%m-%dT%H:%M:%S",
                         time.localtime(time.time() - seconds))
    offset = time.strftime("%z")
    text = re.sub(r"written: .*", "written: %s%s:%s" % (
        when, offset[:3], offset[3:]), text, count=1)
    with open(path, "w") as f:
        f.write(text)


def utf8_len(text):
    return len(text.encode("utf-8"))


class InstructionsTest(HookTestCase):

    def test_prints_the_instruction_file(self):
        out = self.run_hook("instructions", "")
        self.assertEqual(out.returncode, 0)
        with open(os.path.join(HOOKS, "compact-instructions.md")) as f:
            text = f.read()
        self.assertEqual(out.stdout, text)
        self.assertTrue(text.startswith("## Compact Instructions\n"))
        self.assertLess(utf8_len(text), 2000)
        self.assertIn("Handoff note", text)
        for name in ("Goal", "Active files", "Current state", "Changes made",
                     "Failed attempts", "Traps", "Decisions",
                     "Standing instructions", "How to verify",
                     "Still running or waiting", "Next"):
            self.assertIn("`### %s`" % name, text)
        self.assertIn("lifted", text)
        self.assertIn("reversed", text)

    def test_unknown_mode_is_silent(self):
        out = self.run_hook("bogus", "{}")
        self.assertEqual((out.returncode, out.stdout), (0, ""))


class SaveTest(HookTestCase):

    def setUp(self):
        super(SaveTest, self).setUp()
        self.head = make_repo(self.project)

    def test_postcompact_summary_is_saved_word_for_word(self):
        core = handoff_summary("A", traps="- `npm test` hangs, use `npm run t`")
        out = self.save(core)
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        files = self.note_files()
        self.assertEqual(len(files), 1)
        meta, body = self.read_note(files[0])
        self.assertEqual(body.strip(), core.strip())
        self.assertEqual(meta["session"], "s1")
        self.assertEqual(meta["source"], "postcompact")
        self.assertEqual(meta["stamp"], "live")
        self.assertEqual(meta["trigger"], "manual")
        self.assertEqual(meta["cwd"], self.project)
        self.assertRegex(meta["written"],
                         r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertEqual(meta["worktrees"],
                         ["%s | main | %s" % (self.project, self.head)])
        self.assertEqual(stat.S_IMODE(os.stat(files[0]).st_mode), 0o600)
        self.assertEqual(
            stat.S_IMODE(os.stat(self.session_dir()).st_mode), 0o700)

    def test_lists_every_worktree(self):
        side = os.path.join(self.tmp, "side")
        git(self.project, "worktree", "add", "-q", "-b", "feature", side)
        self.save(handoff_summary("A"))
        meta, _ = self.read_note(self.note_files()[0])
        self.assertEqual(meta["worktrees"], [
            "%s | main | %s" % (self.project, self.head),
            "%s | feature | %s" % (side, self.head)])

    def test_same_summary_from_postcompact_and_transcript_is_one_note(self):
        core = handoff_summary("A")
        self.save(core)
        t = Transcript()
        t.user("hello")
        t.summary(core)
        t.write(self.transcript)
        self.save(handoff_summary("B"))
        self.restore()
        files = self.note_files()
        self.assertEqual(len(files), 2)
        sources = sorted(self.read_note(f)[0]["source"] for f in files)
        self.assertEqual(sources, ["postcompact", "postcompact"])

    def test_same_summary_saved_twice_is_one_note(self):
        core = handoff_summary("A")
        self.save(core)
        self.save(core + "\n\n")
        self.assertEqual(len(self.note_files()), 1)

    def test_backfill_stores_transcript_summaries_with_approx_stamp(self):
        old = commit(self.project, "second", date="2026-03-01T00:00:00+00:00")
        commit(self.project, "third", date="2026-09-01T00:00:00+00:00")
        t = Transcript()
        t.user("first message")
        t.summary(handoff_summary("A"), ts="2026-04-01T12:00:00.000Z",
                  trigger="auto")
        t.user("second message")
        t.summary(DEFAULT_SUMMARY, ts="2026-10-01T12:00:00.000Z",
                  trigger="manual")
        t.write(self.transcript)
        self.save(handoff_summary("NEW"))
        notes = [self.read_note(f) for f in self.note_files()]
        self.assertEqual(len(notes), 3)
        by_source = {}
        for meta, body in notes:
            by_source.setdefault(meta["source"], []).append((meta, body))
        self.assertEqual(len(by_source["transcript"]), 2)
        backfilled = sorted(by_source["transcript"],
                            key=lambda n: n[0]["written"])
        meta, body = backfilled[0]
        self.assertEqual(meta["stamp"], "approx")
        self.assertEqual(meta["trigger"], "auto")
        self.assertEqual(body.strip(), handoff_summary("A").strip())
        self.assertEqual(meta["worktrees"],
                         ["%s | main | %s" % (self.project, old)])
        written = meta["written"]
        self.assertRegex(written, r"[+-]\d\d:\d\d$")
        self.assertEqual(backfilled[1][0]["trigger"], "manual")
        self.assertEqual(backfilled[1][1].strip(), DEFAULT_SUMMARY.strip())

    def test_notes_dir_follows_claude_config_dir(self):
        config = os.path.join(self.tmp, "config")
        env = self.env(BELAY_HANDOFF_DIR=None, CLAUDE_CONFIG_DIR=config)
        self.save(handoff_summary("A"), env=env)
        key = re.sub(r"[^A-Za-z0-9]", "-", self.project)
        d = os.path.join(config, "belay", "handoff", key, "s1")
        self.assertEqual(len([n for n in os.listdir(d) if n.endswith(".md")]),
                         1)
        self.assertFalse(os.path.exists(self.notes))

    def test_notes_dir_defaults_to_home(self):
        env = self.env(BELAY_HANDOFF_DIR=None)
        self.save(handoff_summary("A"), env=env)
        root = os.path.join(self.home, ".claude", "belay", "handoff")
        self.assertTrue(os.path.isdir(root))


class RestoreTest(HookTestCase):

    def setUp(self):
        super(RestoreTest, self).setUp()
        self.head = make_repo(self.project)

    def test_silent_unless_source_is_compact(self):
        t = Transcript()
        t.summary(handoff_summary("A", traps="TRAP-A"))
        t.write(self.transcript)
        for source in ("startup", "resume", "clear", "fork", None):
            out = self.restore(source=source)
            self.assertEqual((out.returncode, out.stdout), (0, ""), source)

    def test_prints_header_repo_state_and_paths_with_no_notes(self):
        with open(os.path.join(self.project, "dirty.txt"), "w") as f:
            f.write("x")
        out = self.restore()
        self.assertEqual(out.returncode, 0)
        lines = out.stdout.splitlines()
        self.assertIn("belay", lines[0].lower())
        self.assertIn("summary above", lines[0])
        self.assertIn(self.project, out.stdout)
        self.assertIn("main", out.stdout)
        self.assertIn(self.head[:7], out.stdout)
        self.assertIn("1 uncommitted", out.stdout)
        self.assertIn(self.session_dir(), lines[-2])
        self.assertIn(self.transcript, lines[-2])
        self.assertEqual(lines[-1], CLOSING)

    def test_extracts_lasting_sections_from_handoff_notes(self):
        t = Transcript()
        t.summary(handoff_summary(
            "A", failed="FAILED-A tried pip", traps="TRAP-A pytest -x lies",
            decisions="DECISION-A use sqlite because tests",
            standing='STANDING-A "never push"'))
        t.write(self.transcript)
        out = self.restore().stdout
        for word in ("FAILED-A", "TRAP-A", "DECISION-A", "STANDING-A"):
            self.assertIn(word, out)
        for name in LASTING:
            self.assertIn(name, out)
        for word in ("GOAL-A", "NEXT-A", "KEYCONCEPT-A", "ERRORS-A",
                     "src/app.py"):
            self.assertNotIn(word, out)
        caution = out.index("older than the summary")
        self.assertLess(caution, out.index("FAILED-A"))
        self.assertIn("lifted", out[caution:caution + 300])
        self.assertIn("the summary and the user win", out)

    def test_numbered_items_stay_inside_their_section(self):
        t = Transcript()
        t.summary(handoff_summary(
            "A", decisions="1. DECISION-ONE because x\n2. DECISION-TWO"))
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("1. DECISION-ONE", out)
        self.assertIn("2. DECISION-TWO", out)

    def test_comment_inside_code_fence_does_not_end_a_section(self):
        t = Transcript()
        t.summary(handoff_summary("A", traps=(
            "- TRAP-ONE: run the tests like this\n"
            "```bash\n"
            "# Next\n"
            "FENCED-COMMAND --slow\n"
            "```\n"
            "- TRAP-TWO: the cache lies")))
        t.write(self.transcript)
        out = self.restore().stdout
        for word in ("TRAP-ONE", "FENCED-COMMAND", "TRAP-TWO"):
            self.assertIn(word, out)

    def test_unclosed_fence_before_the_title_does_not_hide_the_note(self):
        truncated = ("3. Files and Code Sections:\n"
                     "   - src/app.py, cut off mid block:\n"
                     "```python\n"
                     "def main():\n\n")
        core = handoff_summary("A", traps="TRAP-AFTER-OPEN-FENCE").replace(
            "4. Errors and fixes:", truncated + "4. Errors and fixes:")
        t = Transcript()
        t.summary(core)
        t.write(self.transcript)
        self.assertIn("TRAP-AFTER-OPEN-FENCE", self.restore().stdout)

    def test_code_inside_fences_is_never_deduplicated(self):
        code = ("- TRAP-CODE: the guard needs both blocks\n"
                "```bash\n"
                "if a; then\n"
                "  run-a\n"
                "fi\n"
                "\n"
                "if b; then\n"
                "  run-b\n"
                "fi\n"
                "```")
        t = Transcript()
        t.summary(handoff_summary("A", traps="fi"))
        t.summary(handoff_summary("B", traps=code))
        t.write(self.transcript)
        out = self.restore().stdout
        block = out[out.index("```bash"):]
        block = block[:block.index("```", 3) + 3]
        self.assertEqual(block, "```bash\nif a; then\n  run-a\nfi\n\n"
                                "if b; then\n  run-b\nfi\n```")

    def test_cut_inside_a_fence_closes_it(self):
        body = "\n".join("line %03d %s" % (i, "y" * 60) for i in range(200))
        t = Transcript()
        t.user("HISTORY message long enough to be kept, about the release"
               " plan for next week")
        t.summary(handoff_summary("A", traps="TRAP-BIG\n```text\n" + body
                                  + "\n```"))
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertLess(utf8_len(out), 8000)
        self.assertIn("line 000", out)
        self.assertNotIn("line 199", out)
        fences = [l for l in out.splitlines() if l.startswith("```")]
        self.assertEqual(len(fences) % 2, 0, fences)
        self.assertLess(out.rindex("```"), out.index("History, not requests"))

    def test_quoted_headings_before_the_handoff_title_are_ignored(self):
        quoted = ("3. Files and Code Sections:\n"
                  "   - docs/adr.md quoted in full:\n"
                  "### Decisions\n"
                  "QUOTED-DECISION from the file\n\n")
        core = handoff_summary("A", decisions="REAL-DECISION").replace(
            "4. Errors and fixes:", quoted + "4. Errors and fixes:")
        t = Transcript()
        t.summary(core)
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("REAL-DECISION", out)
        self.assertNotIn("QUOTED-DECISION", out)

    def test_quoted_headings_without_a_handoff_note_fall_back(self):
        core = DEFAULT_SUMMARY.replace(
            "   - FILES-ONLY: no files were read.",
            "   - docs/adr.md:\n"
            "     ```markdown\n"
            "     ## Decisions\n"
            "     QUOTED-FENCED\n"
            "     ```\n"
            "   ## Decisions\n"
            "   QUOTED-INDENTED")
        t = Transcript()
        t.summary(core)
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("Errors and fixes", out)
        self.assertIn("`make test` fails with no Makefile", out)
        self.assertNotIn("QUOTED", out)

    def test_falls_back_to_errors_and_fixes_for_default_summaries(self):
        t = Transcript()
        t.summary(DEFAULT_SUMMARY)
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("Errors and fixes", out)
        self.assertIn("`make test` fails with no Makefile", out)
        for word in ("KEYCONCEPT-ONLY", "FILES-ONLY", "PROBLEM-ONLY"):
            self.assertNotIn(word, out)

    def test_newest_note_first_and_duplicates_dropped(self):
        t = Transcript()
        t.summary(handoff_summary("A", traps="TRAP-OLD\nShared   TRAP line",
                                  decisions="none"),
                  ts="2026-11-30T08:00:00.000Z")
        t.summary(handoff_summary("B", traps="TRAP-NEW\nshared trap LINE",
                                  decisions="DECISION-B"),
                  ts="2026-11-30T09:00:00.000Z")
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertLess(out.index("TRAP-NEW"), out.index("TRAP-OLD"))
        self.assertEqual(out.lower().count("shared"), 1)
        # Note A's Decisions is just "none", so only note B has the heading.
        self.assertEqual(out.count("Decisions"), 1)
        self.assertIn("DECISION-B", out)

    def test_counts_commits_since_each_note(self):
        t = Transcript()
        t.summary(handoff_summary("A", traps="TRAP-A"),
                  ts="2026-06-01T00:00:00.000Z")
        t.write(self.transcript)
        self.save(handoff_summary("LIVE", traps="TRAP-LIVE"))
        for i in range(3):
            commit(self.project, "c%d" % i)
        # Make the live note look like an earlier one: it is in the
        # transcript now, as it would be after the next compaction.
        t.summary(handoff_summary("LIVE", traps="TRAP-LIVE"))
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("TRAP-LIVE", out)
        self.assertRegex(out, r"main at %s.*3 commits since" % self.head[:7])

    def test_note_off_this_branch_says_so(self):
        git(self.project, "checkout", "-q", "-b", "gone")
        commit(self.project, "on gone")
        gone = git(self.project, "rev-parse", "HEAD")
        core = handoff_summary("B", traps="TRAP-B")
        self.save(core)
        git(self.project, "checkout", "-q", "main")
        git(self.project, "branch", "-q", "-D", "gone")
        t = Transcript()
        t.summary(core)
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("TRAP-B", out)
        self.assertIn("gone at %s. That commit is no longer in this branch's"
                      " history" % gone[:7], out)

    def test_output_stays_under_8000_bytes(self):
        t = Transcript()
        big = "word " * 120
        for i in range(30):
            t.user("MSG-%d %s" % (i, big))
            t.summary(handoff_summary(
                "N%d" % i,
                failed="\n".join("FAILED-%d-%d %s" % (i, j, big)
                                 for j in range(5)),
                traps="\n".join("TRAP-%d-%d %s" % (i, j, big)
                                for j in range(5)),
                decisions="DECISION-%d %s" % (i, big),
                standing="STANDING-%d %s" % (i, big)))
        t.write(self.transcript)
        with open(os.path.join(self.project, "PROGRESS.md"), "w") as f:
            f.write("# progress\n")
        out = self.restore().stdout
        self.assertLess(utf8_len(out), 8000)
        self.assertIn("summary above", out)
        self.assertIn(self.head[:7], out)
        self.assertIn("PROGRESS.md", out)
        self.assertIn("TRAP-29-0", out)
        self.assertIn("MSG-29", out)
        self.assertIn(self.transcript, out.splitlines()[-2])
        self.assertEqual(out.splitlines()[-1], CLOSING)

    def test_user_messages_before_last_boundary_newest_first(self):
        pad = " and this sentence makes it long enough to keep in the block"
        t = Transcript()
        t.user("FIRST plain message" + pad, ts="2026-11-30T09:05:55.414Z")
        t.user([{"type": "text", "text": "SECOND as text blocks" + pad}])
        t.tool_result("TOOLRESULT should not show" + pad)
        t.user("META should not show" + pad, isMeta=True)
        t.user("<command-name>/compact</command-name> COMMAND" + pad)
        t.user("<task-notification>TASK should not show" + pad
               + "</task-notification>")
        t.user("LONG " + "x" * 600)
        t.assistant("ASSISTANT should not show" + pad)
        t.summary(handoff_summary("A"))
        t.user("AFTER the boundary, already in the new summary" + pad)
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("SECOND as text blocks", out)
        self.assertLess(out.index("LONG"), out.index("SECOND"))
        self.assertLess(out.index("SECOND"), out.index("FIRST"))
        for word in ("TOOLRESULT", "META", "COMMAND", "TASK should",
                     "ASSISTANT", "AFTER the boundary"):
            self.assertNotIn(word, out)
        long_line = [l for l in out.splitlines() if "LONG" in l][0]
        self.assertLess(len(long_line), 400)
        self.assertIn("[cut", long_line)
        when = datetime.datetime(2026, 11, 30, 9, 5, 55,
                                 tzinfo=datetime.timezone.utc).astimezone()
        self.assertIn('%s "FIRST plain message' % when.strftime(
            "%Y-%m-%d %H:%M"), out)
        heading = [l for l in out.splitlines() if "typed before" in l][0]
        self.assertIn("history", heading.lower())
        self.assertIn("not requests", heading.lower())

    def test_short_approvals_are_never_replayed(self):
        t = Transcript()
        for text in ("push", "go ahead", "merge and let's proceed", "yes",
                     "ok do it"):
            t.user(text)
        t.user("KEEP this one, it is a long message about what the project"
               " needs next week")
        t.summary(handoff_summary("A"))
        t.write(self.transcript)
        out = self.restore().stdout
        self.assertIn("KEEP this one", out)
        for text in ("push", "go ahead", "proceed", "ok do it"):
            self.assertNotIn(text, out.lower())

    def test_note_saved_by_postcompact_first_is_not_shown_as_earlier(self):
        t = Transcript()
        t.summary(handoff_summary("OLD", traps="TRAP-OLD"))
        t.write(self.transcript)
        # PostCompact won the race: the new summary is on disk but not yet
        # in the transcript.
        self.save(handoff_summary("NEW", traps="TRAP-NEW"))
        out = self.restore().stdout
        self.assertIn("TRAP-OLD", out)
        self.assertNotIn("TRAP-NEW", out)

    def test_new_note_held_back_however_long_ago_it_was_written(self):
        # A slow run must not turn the note PostCompact just wrote into an
        # "earlier" one. With a readable transcript, age plays no part.
        t = Transcript()
        t.summary(handoff_summary("OLD", traps="TRAP-OLD"))
        t.write(self.transcript)
        self.save(handoff_summary("NEW", traps="TRAP-NEW"))
        for path in self.note_files():
            if "TRAP-NEW" in self.read_note(path)[1]:
                backdate(path, 7200)
        out = self.restore().stdout
        self.assertIn("TRAP-OLD", out)
        self.assertNotIn("TRAP-NEW", out)

    def test_without_transcript_only_fresh_notes_are_held_back(self):
        self.save(handoff_summary("OLD", traps="TRAP-OLD"))
        backdate(self.note_files()[0], 3600)
        self.save(handoff_summary("NEW", traps="TRAP-NEW"))
        out = self.restore().stdout
        self.assertIn("TRAP-OLD", out)
        self.assertNotIn("TRAP-NEW", out)

    def test_checkpoint_from_workflow_md(self):
        os.makedirs(os.path.join(self.project, ".claude"))
        os.makedirs(os.path.join(self.project, "docs"))
        with open(os.path.join(self.project, ".claude", "workflow.md"),
                  "w") as f:
            f.write("# Where handoff-checkpoint writes\n"
                    "tier: T2\ncheckpoint-file: docs/state.md\n")
        with open(os.path.join(self.project, "docs", "state.md"), "w") as f:
            f.write("## Checkpoint\n")
        with open(os.path.join(self.project, "PROGRESS.md"), "w") as f:
            f.write("## Checkpoint\n")
        out = self.restore().stdout
        self.assertIn("docs/state.md", out)
        self.assertNotIn("PROGRESS.md", out)
        self.assertIn("task graph", out)
        self.assertIn("0 commits on this branch have a commit date after"
                      " that", out)

    def test_checkpoint_fallbacks(self):
        with open(os.path.join(self.project, "PROGRESS.md"), "w") as f:
            f.write("## Checkpoint\n")
        self.assertIn("PROGRESS.md", self.restore().stdout)
        os.makedirs(os.path.join(self.project, ".superpowers", "sdd"))
        with open(os.path.join(self.project, ".superpowers", "sdd",
                               "progress.md"), "w") as f:
            f.write("## Checkpoint\n")
        self.assertIn(".superpowers/sdd/progress.md", self.restore().stdout)


class WorktreeTest(HookTestCase):

    def setUp(self):
        super(WorktreeTest, self).setUp()
        self.head = make_repo(self.project)

    def add_worktrees(self, count, name="wt%d"):
        paths = []
        for i in range(count):
            path = os.path.join(self.tmp, name % i)
            git(self.project, "worktree", "add", "-q", "-b", "b%d" % i, path)
            paths.append(path)
        return paths

    def test_session_worktree_comes_first_even_past_the_cap(self):
        paths = self.add_worktrees(9)
        here = paths[-1]
        commit(here, "only on b8")
        here_head = git(here, "rev-parse", "HEAD")
        data = self.payload("PostCompact", trigger="auto",
                            compact_summary="<summary>%s</summary>"
                            % handoff_summary("A", traps="TRAP-A"))
        data["cwd"] = here
        self.run_hook("save", data)
        notes = self.note_files(cwd=here)
        meta, _ = self.read_note(notes[0])
        self.assertEqual(len(meta["worktrees"]), 8)
        self.assertEqual(meta["worktrees"][0],
                         "%s | b8 | %s" % (here, here_head))

        commit(here, "another on b8")
        t = Transcript()
        t.summary(handoff_summary("A", traps="TRAP-A"))
        t.write(self.transcript)
        data = self.payload("SessionStart", source="compact")
        data["cwd"] = here
        out = self.run_hook("restore", data).stdout
        repo_lines = out.split("Repo state now:")[1].strip().splitlines()
        self.assertTrue(repo_lines[0].startswith("- %s on b8" % here),
                        repo_lines[0])
        self.assertIn("2 more worktrees not listed", out)
        self.assertIn("b8 at %s, 1 commit since on this branch"
                      % here_head[:7], out)

    def test_long_paths_keep_the_session_worktree(self):
        paths = self.add_worktrees(7, name="wt%d-" + "x" * 180)
        here = paths[-1]
        data = self.payload("SessionStart", source="compact")
        data["cwd"] = here
        out = self.run_hook("restore", data).stdout
        repo_lines = out.split("Repo state now:")[1].strip().splitlines()
        self.assertTrue(repo_lines[0].startswith("- %s on b6" % here))
        self.assertRegex(out, r"\d+ more worktrees? not listed")
        self.assertLess(utf8_len(out), 8000)


class SlowGitTest(HookTestCase):

    def test_slow_git_stays_inside_the_deadline(self):
        # Restore runs first, with every summary still to backfill, so
        # without the deadline it would make one slow call per summary.
        make_repo(self.project)
        t = Transcript()
        for i in range(15):
            t.user("MESSAGE-%d that is long enough to be kept in the block"
                   " of history" % i)
            t.summary(handoff_summary("S%d" % i, traps="TRAP-%d" % i))
        t.write(self.transcript)

        bindir = os.path.join(self.tmp, "slowbin")
        os.makedirs(bindir)
        calls = os.path.join(self.tmp, "git-calls.log")
        with open(os.path.join(bindir, "git"), "w") as f:
            f.write('#!/bin/sh\necho "$*" >> "%s"\nsleep 1.5\nexec "%s" "$@"\n'
                    % (calls, shutil.which("git")))
        os.chmod(os.path.join(bindir, "git"), 0o755)
        env = self.env(PATH=bindir + os.pathsep + os.environ["PATH"])

        start = time.time()
        out = self.restore(env=env, timeout=90)
        took = time.time() - start
        with open(calls) as f:
            count = len(f.read().splitlines())
        self.assertEqual(out.returncode, 0)
        # 5 seconds of git at 1.5 seconds a call is 4 calls, the last one
        # cut short. Without the deadline this run makes 18 calls.
        self.assertLessEqual(count, 5)
        self.assertLess(took, 9)
        self.assertIn("TRAP-14", out.stdout)
        self.assertIn("MESSAGE-14", out.stdout)
        self.assertEqual(out.stdout.splitlines()[-1], CLOSING)
        self.assertEqual(len(self.note_files()), 15)


class NonGitTest(HookTestCase):

    def setUp(self):
        super(NonGitTest, self).setUp()
        os.makedirs(self.project)

    def test_save_and_restore_outside_git(self):
        t = Transcript()
        t.summary(handoff_summary("A", traps="TRAP-A"))
        t.write(self.transcript)
        out = self.save(handoff_summary("B"))
        self.assertEqual((out.returncode, out.stdout, out.stderr), (0, "", ""))
        for path in self.note_files():
            meta, _ = self.read_note(path)
            self.assertEqual(meta["worktrees"], [])
        out = self.restore()
        self.assertEqual(out.returncode, 0)
        self.assertIn("TRAP-A", out.stdout)
        self.assertIn("not a git repo", out.stdout)
        log = os.path.join(self.notes, "errors.log")
        if os.path.exists(log):
            self.assertEqual(os.path.getsize(log), 0)


class BadInputTest(HookTestCase):

    def setUp(self):
        super(BadInputTest, self).setUp()
        make_repo(self.project)

    def test_missing_transcript(self):
        out = self.restore()
        self.assertEqual(out.returncode, 0)
        self.assertIn("summary above", out.stdout)
        self.assertEqual(self.save(handoff_summary("A")).returncode, 0)
        self.assertEqual(len(self.note_files()), 1)

    def test_malformed_transcript(self):
        t = Transcript()
        t.raw("not json at all")
        t.raw('{"type":"user","isCompactSummary":true,')
        t.raw('{"type":"system","subtype":"compact_boundary"}')
        t.raw('{"type":"user","isCompactSummary":true,"message":null}')
        t.raw('{"type":"user","message":{"content":42}}')
        t.raw("[1, 2, 3]")
        t.summary(handoff_summary("A", traps="TRAP-A"))
        t.write(self.transcript)
        with open(self.transcript, "ab") as f:
            f.write(b"\xff\xfe\x00garbage\n")
        out = self.restore()
        self.assertEqual(out.returncode, 0)
        self.assertIn("TRAP-A", out.stdout)

    def test_malformed_stdin(self):
        for payload in ("", "not json", "[]", "null", '{"source": "compact"}',
                        '{"session_id": 5, "source": "compact", "cwd": 7}'):
            for mode in ("save", "restore"):
                out = self.run_hook(mode, payload)
                self.assertEqual(out.returncode, 0, (mode, payload))
                self.assertNotIn("Traceback", out.stdout)
                if mode == "save":
                    self.assertEqual(out.stdout, "")

    def test_session_id_cannot_escape_the_notes_dir(self):
        data = self.payload("PostCompact", trigger="manual",
                            compact_summary="<summary>x</summary>")
        data["session_id"] = "../../escape"
        self.run_hook("save", data)
        written = []
        for root, _, files in os.walk(self.notes):
            written += [n for n in files if n.endswith(".md")]
        self.assertEqual(len(written), 1)
        for root, _, files in os.walk(self.tmp):
            for name in files:
                if name.endswith(".md"):
                    self.assertTrue(root.startswith(self.notes), root)


class WrapperFailureTest(HookTestCase):

    def fake_bin(self, python_body=None):
        """A PATH dir holding the basic tools, plus a fake python3 if given."""
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        for tool in ("cat", "dirname", "mkdir", "chmod", "uname", "env",
                     "git"):
            real = None
            for d in os.environ.get("PATH", "").split(os.pathsep):
                p = os.path.join(d, tool)
                if os.path.isfile(p) and os.access(p, os.X_OK):
                    real = p
                    break
            if real:
                os.symlink(real, os.path.join(bindir, tool))
        if python_body is not None:
            py = os.path.join(bindir, "python3")
            with open(py, "w") as f:
                f.write("#!/bin/sh\n" + python_body)
            os.chmod(py, 0o755)
        return bindir

    def test_no_python_prints_nothing_and_exits_zero(self):
        make_repo(self.project)
        env = self.env(PATH=self.fake_bin())
        for mode in ("save", "restore"):
            out = self.run_hook(mode, self.payload("SessionStart",
                                                   source="compact"), env=env)
            self.assertEqual((out.returncode, out.stdout), (0, ""))
        out = self.run_hook("instructions", "", env=env)
        self.assertEqual(out.returncode, 0)
        self.assertTrue(out.stdout.startswith("## Compact Instructions"))

    def test_python_crash_is_logged_not_printed(self):
        body = ('echo "partial output"\n'
                'echo "Traceback (most recent call last): boom" >&2\n'
                "exit 1\n")
        env = self.env(PATH=self.fake_bin(body))
        for mode in ("save", "restore"):
            out = self.run_hook(mode, self.payload("SessionStart",
                                                   source="compact"), env=env)
            self.assertEqual((out.returncode, out.stdout), (0, ""))
        with open(os.path.join(self.notes, "errors.log")) as f:
            self.assertIn("Traceback", f.read())

    def test_unwritable_notes_dir(self):
        make_repo(self.project)
        blocker = os.path.join(self.tmp, "blocker")
        with open(blocker, "w") as f:
            f.write("a file where the notes dir should be")
        env = self.env(BELAY_HANDOFF_DIR=os.path.join(blocker, "notes"))
        out = self.save(handoff_summary("A"), env=env)
        self.assertEqual((out.returncode, out.stdout), (0, ""))
        out = self.restore(env=env)
        self.assertEqual(out.returncode, 0)
        self.assertNotIn("Traceback", out.stdout)

    def test_unreadable_transcript(self):
        make_repo(self.project)
        t = Transcript()
        t.write(self.transcript)
        os.chmod(self.transcript, 0)
        self.addCleanup(os.chmod, self.transcript, 0o600)
        out = self.restore()
        self.assertEqual(out.returncode, 0)
        self.assertNotIn("Traceback", out.stdout)


class HooksJsonTest(HookTestCase):

    def test_registers_the_six_entries(self):
        with open(os.path.join(HOOKS, "hooks.json")) as f:
            hooks = json.load(f)["hooks"]
        commands = {}
        for event, groups in hooks.items():
            for group in groups:
                for h in group["hooks"]:
                    commands.setdefault(event, []).append(
                        (group.get("matcher"), h["command"]))
        self.assertEqual(sorted(commands),
                         ["PostCompact", "PreCompact", "SessionStart", "Stop",
                          "SubagentStop"])
        start = dict((m, c) for m, c in commands["SessionStart"])
        self.assertTrue(start["startup|clear|compact"].endswith(
            "instructions"))
        self.assertTrue(start["compact"].endswith("restore"))
        self.assertTrue(commands["PreCompact"][0][1].endswith("instructions"))
        self.assertTrue(commands["PostCompact"][0][1].endswith("save"))
        self.assertEqual(commands["SubagentStop"], [(None, commands[
            "SubagentStop"][0][1])])
        self.assertTrue(commands["SubagentStop"][0][1].endswith("model-check"))
        self.assertEqual(len(commands["Stop"]), 1)
        self.assertIsNone(commands["Stop"][0][0])
        self.assertTrue(commands["Stop"][0][1].endswith("model-report"))
        for event in commands:
            for _, cmd in commands[event]:
                self.assertIn("${CLAUDE_PLUGIN_ROOT}/hooks/run-hook.sh", cmd)
        # handoff.py stops git work after about 5 seconds, so each entry
        # needs a timeout with room above that.
        for groups in hooks.values():
            for group in groups:
                for h in group["hooks"]:
                    self.assertGreaterEqual(h.get("timeout", 0), 15)
