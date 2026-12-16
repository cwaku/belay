# Compaction

Claude Code replaces a long conversation with one summary when you run `/compact`, when the context fills up, and when the conversation sits idle. In Claude Code 2.1.332, idle compaction fired about 55 minutes after the last reply once a conversation was past 200k tokens. Other versions may differ.

The next compaction summarizes that summary, so detail fades each round. Belay's hooks keep the parts that matter out of that chain.

1. Before a summary is written, they ask for a handoff note at the end of it. The note covers the goal, active files, current state, changes made, failed attempts, traps, decisions, your standing instructions in your own words, how to verify, what's still running, and the next step.
2. They save every summary to disk, word for word, with the branch and commit the session was on.
3. Right after a compaction, they print a block into the session with what earlier notes recorded and what the repo looks like now.

After the first compaction, the newest summary already holds the note, so the block shows only the repo and the checkpoint. The earlier notes start to appear from the second one.

## What the block holds

- The branch, commit and number of uncommitted files in up to 8 git worktrees, starting with the session's own.
- Where your checkpoint file is and how long ago it changed.
- The failed attempts, traps, decisions and standing instructions from this session's earlier notes, newest first, with repeats dropped. Each note shows how many commits have landed since.
- The messages you typed before the previous compaction, newest first, dated and quoted. Long ones are cut.

The block is at most about 8KB. When it doesn't all fit, the notes and the messages share the space and the oldest entries drop off. Git gets about 5 seconds in total, and whatever needs it is left out after that.

Old text shouldn't be mistaken for a new request, so:

- The block says the notes are older than the summary, and that the summary and you win where they differ.
- Messages under 60 characters are left out. A bare "push" or "go ahead" is never replayed.
- It ends by saying nothing in it is a new request.

The [demo transcript](demo.md#the-block-after-the-second-compaction) shows a real one.

## Where notes live

Notes are plain text files in `~/.claude/belay/handoff/<project>/<session>/`, or under `$CLAUDE_CONFIG_DIR` if you set it. `BELAY_HANDOFF_DIR` overrides both. Only your user account can read them, and you can delete them at any time. Errors go to `errors.log` in the `handoff` folder and never into your session.

## How well it holds up

On the author's machine, between 30 November and 15 December 2026, Claude Code compacted 15 sessions automatically, 96 times in all. The conversations were between 203k and 969k tokens. All 96 summaries had a note with every heading.

That count shows the format is followed. It doesn't measure how good the notes are.

## Limits

- A hook can't tell an instruction you lifted from one a summary lost. An old entry still prints, under the line saying the summary wins. The summarizer is asked to mark a lifted instruction as lifted.
- The checkpoint line counts commits by commit date, so a rebase raises the count.
- The restore runs from the `SessionStart` hook, which Claude Code fires after a compaction. `PreCompact` and `PostCompact` add a second copy of the request and save each summary as it's written. Whether those two fire on idle compactions hasn't been checked. Nothing depends on them, because a summary they miss is saved at the next compaction.
- Without python3, nothing is saved or restored. The request for a handoff note still goes out.

To stop Claude Code from compacting idle conversations at all, set `"idleCompaction": false` in your `settings.json`.
