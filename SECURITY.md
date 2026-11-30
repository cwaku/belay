# Security

## Reporting a problem

Report it privately through GitHub: open the [Security tab](https://github.com/cwaku/belay/security) of this repo and choose "Report a vulnerability". Please don't open a public issue for it.

Say what the problem is, how to reproduce it, and which version you saw it in (the `version` field in `plugin/.claude-plugin/plugin.json`).

Fixes go into the latest version. Older versions don't get patches.

## What counts

Belay runs on your machine with your permissions, so these parts matter most:

- The hooks in `plugin/hooks/`. They run in every session, read the session transcript, write notes under `~/.claude/belay/handoff/`, and print text into the model's context.
- `install.sh` and the scripts in `scripts/`, which edit `settings.json` and copy files into your Claude Code folder.
- The review skills, which pass plans and diffs to the Codex CLI.

Examples of a real problem: a way to make a hook write outside its notes folder, run text from a transcript as a command, block a compaction, or damage a `settings.json`.

## A known limit

Handoff notes are copies of conversation summaries. If a tool's output contains text that reads like an instruction and a summary repeats it, the restore hook can print it again after a later compaction. The hook labels everything it prints as older than the summary and says none of it is a new request, which lowers the weight that text carries. It doesn't remove it.
