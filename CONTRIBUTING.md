# Contributing to Belay

Bug reports, fixes and small improvements are welcome. Belay is small on purpose, so read "What fits" before you build anything large.

## What fits

Belay is four skills and a set of hooks that run on Claude Code's own primitives. A change fits when it makes one of those work better or fixes something that's wrong.

These are left out by design. A pull request that adds one will likely be declined, unless it makes a strong case for why Belay needs it:

- routing that learns from data. The fixed table and rules in `task-router` are all there is
- agent federation or background workers
- queues, daemons or external state stores
- skills that belong to one project (those live in that project's own `.claude/skills/`)

If you're not sure, open an issue and ask before you write the code.

## Reporting a bug

Open an issue with:

- what you expected and what happened
- the exact steps, and your Claude Code version (`claude --version`)
- your OS, and `bash --version` and `python3 --version` if it involves the hooks or `install.sh`
- the real error text. For the hooks, that's in `~/.claude/belay/handoff/errors.log`

Saved handoff notes and session transcripts hold your conversations. Don't paste them into an issue. Cut the problem down to a few made-up lines that still show it.

For a security problem, don't open an issue. See [SECURITY.md](SECURITY.md).

## Setting up

There's nothing to install. The tests use only the Python standard library.

```bash
git clone https://github.com/cwaku/belay.git
cd belay
python3 -m unittest discover -s tests
```

To try your change in a real session without installing it, load the plugin from your clone:

```bash
claude --plugin-dir ./plugin
```

Don't test against your real `~/.claude`. The tests point `HOME` and `BELAY_HANDOFF_DIR` at temp folders, and yours should too. To keep handoff notes out of your real folder during a manual test, set `BELAY_HANDOFF_DIR` to a scratch folder first.

## Rules for the code

Hooks (`plugin/hooks/`):

- A hook never exits non-zero. A `PreCompact` hook that exits 2 blocks the user's compaction. `run-hook.sh` is what guarantees this: it exits 0 whatever the Python under it does.
- A hook never prints an error to stdout. `SessionStart` output goes straight into the model's context, so errors go to the log file.
- Python is standard library only and runs on Python 3.8.
- Shell scripts run on bash 3.2, which is what macOS ships. That means no associative arrays, no `mapfile` and no `${var,,}`.
- Output from one hook command stays under 8,000 bytes. Claude Code replaces larger output with a short preview.
- Anything that calls git has a timeout and fails quietly.

Skills (`plugin/skills/`):

- Name models by family (`sonnet`, `opus`, `fable`), never by version.
- A skill says what to do and why in as few words as it can. Every line is read by a model on every use.

`install.sh` and the scripts in `scripts/`:

- Back up `settings.json` before changing it, and never overwrite a `CLAUDE.md` that already exists.
- `install.sh` changes nothing on a second run. The other scripts are safe to run again.

Tests:

- Write the test first and watch it fail for the reason you expect. A test that passes with the fix taken out is not a test of the fix.
- Run the real entry points (the wrapper script, `install.sh`) and check what they print and write.
- Fixtures are made up. Never copy text from a real transcript into the repo.

## Writing

Docs, comments and commit messages use short, plain words.

Write a comment when it tells a maintainer something the code can't: a constraint, an edge case, the reason for an odd choice. Don't write one that restates the next line.

Docs only claim what a test or a real run has shown. If you didn't check something, say so in the pull request.

The README is the short version. Details go in `docs/`: `routing.md`, `compaction.md`, `model-check.md` and `new-machine.md`. If you change a rule in a skill or a limit in a hook, check the page that describes it.

The animation in the README is `docs/demo/demo.html`, and its words come from the session in `docs/demo.md`. Open the page in a browser to watch it. After a change, run `docs/demo/render.sh` to rebuild `docs/demo.gif`. It needs Chromium, Node 22 or newer, and ffmpeg.

## Pull requests

1. Branch from `main`. One change per pull request.
2. Add or update tests, and run `python3 -m unittest discover -s tests`.
3. If the change alters what the plugin does, bump the version in both `plugin/.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`. Use a minor bump for a new behavior and a patch bump for a fix. Docs and tests alone need no bump.
4. Update the README, the pages in `docs/` or the skill text if what they say is no longer true.
5. In the description, say what changed and why, how you tested it, and what you didn't test.

CI runs the tests on Linux (Python 3.8 and current) and on macOS with its stock bash 3.2. It has to pass before a merge. Pull requests are squashed into one commit, so the title becomes the commit subject: lower case, plain, and about the change, like `close stdin and add a timeout on the codex review calls`.

## License

Belay is under the [MIT license](LICENSE). By sending a pull request you agree that your contribution is released under it.
