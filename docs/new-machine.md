# Moving to a new machine

Belay installs its own four skills and its hooks. The rest of your environment (plugins, personal skills, your own hooks, your global `CLAUDE.md`) lives in `~/.claude/` and doesn't move by itself. Two scripts handle that: `export-setup.sh` bundles your setup on the old machine, and `import-setup.sh` restores it on the new one.

The scripts live in this repo, not in the marketplace plugin. To export or import, you need a clone of this repo on that machine.

## Export

On the old machine, from a belay clone:

```bash
./scripts/export-setup.sh          # writes my-setup/ (plugin names, skills, hooks, CLAUDE.md)
```

Commit `my-setup/` to a dotfiles repo and push it.

## Import

On the new machine, with belay installed and your dotfiles cloned:

```bash
git clone https://github.com/cwaku/belay.git
cd belay
./scripts/import-setup.sh --from ~/your-dotfiles
```

`--from` reads the setup from your dotfiles repo instead of a local `my-setup/`. Two flags skip the picker:

```bash
./scripts/import-setup.sh --from ~/your-dotfiles --recommended   # the plugins that pair with Belay
./scripts/import-setup.sh --from ~/your-dotfiles --all           # everything you exported
```

The importer installs `jq` through your system package manager if it's missing, backs up `~/.claude/settings.json` before merging, and won't overwrite an existing skill, hook script or global `CLAUDE.md`, so it's safe to run again if a step fails.

It walks through each plugin and skill and asks what you want. Two plugins pair with Belay and default to yes: `superpowers` for plan execution and `code-review` for the internal pass the gate review runs beside. Everything else defaults to no.

Hooks are the scripts in `~/.claude/hooks/` and the `settings.json` entries that run them. The exporter copies both, and leaves out entries that run anything else. A hook runs by itself on every event it matches, so the importer installs them only with `--all` or a yes at the prompt, which lists the scripts and commands first. `--recommended` skips them. The importer registers only commands that run a script in `~/.claude/hooks/`, and stops before changing anything if `hooks.json` holds any other. That check can't vouch for the scripts themselves, so import only a setup you trust. A hook that depends on a skill, a plugin or a tool like `jq` needs that on the new machine too.

## Publishing your export

An export holds plugin names, marketplace repos, your personal skills, your hook scripts and your global `CLAUDE.md`. The last three can hold private text, so read them before you publish, and scan the folder:

```bash
grep -rniE "api[_-]?key|secret|token|password" my-setup/
```

The export folder is gitignored in this repo. The author's [claude-dotfiles](https://github.com/cwaku/claude-dotfiles) shows the layout that `--from` reads.

Before you publish:

1. Exported skills are often someone else's work. Keep their attribution and check the upstream license, or leave them out: `EXPORT_SKIP="omarchy" ./scripts/export-setup.sh`.
2. Plugin data stays put. A memory plugin's database doesn't travel, only its installation.
3. Marketplaces you added interactively can't be read from settings. The importer detects those and prints the `/plugin` commands that finish the job.
