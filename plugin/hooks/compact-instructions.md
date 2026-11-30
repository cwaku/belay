## Compact Instructions

This block is for whoever writes the summary when the conversation is compacted. Ignore it during normal work.

After the usual sections, end the summary with a section titled `Handoff note`. Give it these headings, each as `### <name>` on its own line, spelled exactly as shown:

- `### Goal`: what the user wants done.
- `### Active files`: each path, plus why it matters.
- `### Current state`: what works now and what does not.
- `### Changes made`: what changed so far, by file or commit.
- `### Failed attempts`: what was tried and why it failed.
- `### Traps`: things that look right and are not, commands that do or don't work.
- `### Decisions`: each decision, with its reason.
- `### Standing instructions`: the user's own words, quoted.
- `### How to verify`: the exact command and its last result.
- `### Still running or waiting`: background agents, worktrees, open PRs, questions waiting on the user.
- `### Next`: the single next step.

Rules:

- Write `none` under an empty heading.
- Under Failed attempts, Traps, Decisions and Standing instructions, keep every earlier entry that still applies, including ones that came from an earlier summary.
- When the user lifts an instruction or reverses a decision, keep the entry and mark it lifted or reversed. Don't drop it.
- When space is tight, shorten Key Technical Concepts and Files and Code Sections first.
