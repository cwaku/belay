<p align="center">
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/banner-dark.png">
  <img alt="Belay: a Claude Code plugin for people who hand work to subagents and run long sessions" src="docs/banner-light.png" width="100%">
</picture>
</p>

<p align="center">
  <a href="https://github.com/cwaku/belay/actions/workflows/tests.yml"><img alt="tests" src="https://img.shields.io/github/actions/workflow/status/cwaku/belay/tests.yml?branch=main&label=tests&labelColor=2a312e"></a>
  <a href="https://github.com/cwaku/belay/blob/main/plugin/.claude-plugin/plugin.json"><img alt="version" src="https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2Fcwaku%2Fbelay%2Fmain%2Fplugin%2F.claude-plugin%2Fplugin.json&query=%24.version&label=version&prefix=v&labelColor=2a312e&color=0c7d56"></a>
  <a href="#how-it-works"><img alt="4 skills" src="https://img.shields.io/badge/skills-4-0c7d56?labelColor=2a312e"></a>
  <a href="#design-choices"><img alt="0 daemons" src="https://img.shields.io/badge/daemons-0-0c7d56?labelColor=2a312e"></a>
  <a href="LICENSE"><img alt="MIT license" src="https://img.shields.io/badge/license-MIT-0c7d56?labelColor=2a312e"></a>
</p>

<p align="center">
  <a href="#install"><img alt="Install in Claude Code" src="https://img.shields.io/badge/install_in-Claude_Code-0c7d56?style=for-the-badge&logo=claude&logoColor=white&labelColor=2a312e"></a>
  <a href="#what-it-looks-like"><img alt="See the demo" src="https://img.shields.io/badge/see_the-demo-0c7d56?style=for-the-badge&logoColor=white&labelColor=2a312e"></a>
</p>

<p align="center">
  <b><a href="#how-it-works">How it works</a></b> ·
  <b><a href="#day-to-day">Day to day</a></b> ·
  <b><a href="docs/routing.md">Routing</a></b> ·
  <b><a href="docs/compaction.md">Compaction</a></b> ·
  <b><a href="docs/new-machine.md">New machine</a></b> ·
  <b><a href="#design-choices">Design choices</a></b>
</p>

---

Belay is a Claude Code plugin for people who hand work to subagents and run long sessions. It decides which model does each job and how closely the result gets checked. When a long conversation is compacted, it keeps your instructions from getting lost.

It's four skills and a few hooks on top of plain Claude Code. Nothing runs in the background.

## What it looks like

<p align="center">
  <a href="docs/demo.md"><img alt="Three jobs go to Claude. Belay sends the typo to Sonnet at low effort, the CSV export to Sonnet at medium effort, and holds the refunds for approval. The conversation is compacted from 32,860 to 7,542 tokens, Belay prints the earlier notes back, and Claude still knows the refunds are on hold." src="docs/demo.gif" width="100%"></a>
</p>

This is a real session on a made-up project, with the messages cut to fit. The [transcript](docs/demo.md) has the replies and the block the hooks printed.

## Install

In Claude Code:

```
/plugin marketplace add cwaku/belay
/plugin install belay@belay
```

Then copy the bullets in [`templates/CLAUDE.md`](templates/CLAUDE.md) into your `~/.claude/CLAUDE.md`. Claude picks a skill by its description, which works most of the time. A standing instruction is stronger, because it loads into every session.

You need:

- Claude Code with plugin support, and bash (3.2 is enough, so stock macOS works).
- python3, 3.8 or newer, so the hooks can save and restore notes. Without it they only shape the summary.
- The [Codex CLI](https://github.com/openai/codex), logged in with `codex login`, if you want the two review skills to get their second opinion. Without it they say so and Claude reviews alone.

<details>
<summary>Install without the plugin system</summary>

```bash
git clone https://github.com/cwaku/belay.git
cd belay && ./install.sh
```

This copies the skills and hooks into `~/.claude` (or `$CLAUDE_CONFIG_DIR`), and adds the hook entries to `settings.json` after backing it up. It also installs `templates/CLAUDE.md` if you don't have a global `CLAUDE.md` yet. Running it again changes nothing.

Use one way or the other. With both, every skill and hook is registered twice.

</details>

## How it works

### Each job is routed by risk

A project has a tier, and each task has a level. Together they decide who does the work and who checks it.

| Task level | For example | Worker | Review in a personal project (T2) |
|---|---|---|---|
| **L1** Mechanical | a typo, a rename | `sonnet`, low effort | hooks only |
| **L2** Standard | a feature that follows existing patterns | `sonnet`, medium effort | spot-check |
| **L3** Complex | an unclear spec, concurrency, many modules | `opus`, high effort | one full review |
| **L4** Critical | payments, auth, deleting data | `opus`, high effort | full review, Codex, then your approval |

Production projects (T1) get more review at every level, and throwaway ones (T3) get less. [Routing](docs/routing.md) has the full tables and what happens when a worker fails.

### A different model checks the risky parts

`codex-plan-review` sends a plan to OpenAI's Codex before any work starts. `codex-gate-review` sends it the real diff and the test output before a risky merge. Claude checks each finding against the code before acting on it. A plan gets two passes at most and a gate gets four. If Codex is down, the review goes ahead without it and the record says so.

### Progress is written to a file

`handoff-checkpoint` records what's done, what's running, what you decided and the next step. A new session on any model can read that file and carry on. It checks git first, so finished work isn't done twice.

### Your instructions survive compaction

Claude Code replaces a long conversation with a summary, and later with a summary of that summary. Each round loses detail. Belay's hooks ask for a handoff note in every summary and save it to disk. After a compaction they print the earlier notes back: what failed, what to watch out for, what was decided, and your standing instructions in your own words. [Compaction](docs/compaction.md) covers the format and its limits.

### A subagent on another model gets flagged

Claude Code can serve a subagent from a different model than the one it asked for, after a safety flag or an overload. When a subagent stops, a hook compares the two and warns you if they differ. The main session is told too, and asked not to count the work as done by the model it routed to. [Model check](docs/model-check.md) covers what it can and can't see.

## Day to day

Prompt the way you always have. Belay acts when work is delegated, and small direct jobs like a one-line fix don't involve it.

The first time it routes work in a project, it suggests a tier and asks you to confirm. The answer goes in `.claude/workflow.md` ([template](templates/workflow.md)), and it won't ask there again. That file also names the project's critical surfaces, the parts that always count as L4. For an API, that might be auth and data deletion.

Belay never switches your session's model. If the session runs on a bigger model than the tier calls for, it tells you once.

The skills are instructions, so a session can skip one. Saying "use task-router" brings it back. If you need it enforced, add a `PreToolUse` hook that flags any Agent call with no model set.

## Design choices

- **The reviewer comes from another model family.** A model reviewing its own family's work shares its blind spots.
- **That reviewer is used at plans and gates only.** Running it on every task adds waiting without finding more.
- **Review loops have a limit.** Two reviewers that disagree can go on forever. A plan gets two passes. A gate gets a third or fourth only while the last one found something serious, and fewer problems than the one before. After that, you decide.
- **No model versions are written down.** The skills say `sonnet` or `opus`, and the Codex model is looked up when it runs, so a new release needs no edit.
- **There's no learned routing, queue, daemon or database.** The routing is a table you can read. If a piece of Belay is missing, you still have plain Claude Code.

## More

- [Routing](docs/routing.md): tiers, levels, reviews, retries and the project config file.
- [Compaction](docs/compaction.md): what the hooks save and print, and the limits.
- [Model check](docs/model-check.md): what the subagent model warning catches, and what it misses.
- [Moving to a new machine](docs/new-machine.md): export your plugins, skills, hooks and `CLAUDE.md`, and restore them elsewhere.
- [Demo transcript](docs/demo.md): the session behind the animation.

## Contributing

Bug reports and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) says what fits and how to run the tests. Report security problems privately, as [SECURITY.md](SECURITY.md) describes.

## License

[MIT](LICENSE)

---

<p align="center">
  <b><a href="#install">Install</a></b> ·
  <b><a href="docs/routing.md">Routing</a></b> ·
  <b><a href="docs/compaction.md">Compaction</a></b> ·
  <b><a href="docs/demo.md">Demo transcript</a></b> ·
  <b><a href="CONTRIBUTING.md">Contributing</a></b> ·
  <b><a href="SECURITY.md">Security</a></b>
</p>

<p align="center">
  <a href="https://github.com/cwaku/belay"><img alt="Star Belay on GitHub" src="https://img.shields.io/badge/star-Belay-0c7d56?logo=github&logoColor=white&labelColor=2a312e"></a>
  <a href="https://github.com/cwaku"><img alt="Follow @cwaku on GitHub" src="https://img.shields.io/badge/follow-%40cwaku-0c7d56?logo=github&logoColor=white&labelColor=2a312e"></a>
  <a href="https://www.linkedin.com/in/rickymormor/"><img alt="Connect with Ricky Mormor on LinkedIn" src="https://img.shields.io/badge/connect-LinkedIn-0c7d56?logo=data%3Aimage%2Fsvg%2Bxml%3Bbase64%2CPHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAyNCAyNCI%2BPHBhdGggZmlsbD0iI2ZmZiIgZmlsbC1ydWxlPSJldmVub2RkIiBkPSJNMiAwaDIwYTIgMiAwIDAgMSAyIDJ2MjBhMiAyIDAgMCAxLTIgMkgyYTIgMiAwIDAgMS0yLTJWMmEyIDIgMCAwIDEgMi0yek00IDl2MTFoMy41Vjl6TTUuNzUgMy42YTIgMiAwIDEgMCAwIDQuMSAyIDIgMCAwIDAgMC00LjF6TTkuNSA5djExSDEzdi01LjVjMC0zIDMuNS0zIDMuNSAwVjIwSDIwdi02LjVjMC01LTUtNS41LTctM1Y5eiIvPjwvc3ZnPg%3D%3D&labelColor=2a312e"></a>
</p>

<p align="center">
  <sub>Made by <a href="https://github.com/cwaku">@cwaku</a>, who also makes <a href="https://github.com/cwaku/longhand">Longhand</a>, a Claude Code plugin that makes Claude write like a person.</sub>
</p>

<p align="center">
  <sub>Unofficial. Not affiliated with or endorsed by Anthropic.</sub>
</p>
