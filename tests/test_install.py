import json
import os
import shutil
import stat
import subprocess
import unittest

from support import BASH, HOOKS, REPO, HookTestCase

INSTALL = os.path.join(REPO, "install.sh")
USER_SETTINGS = {
    "model": "opus",
    "permissions": {"allow": ["Bash(git status)"]},
    "hooks": {
        "SessionStart": [{"matcher": "startup", "hooks": [
            {"type": "command", "command": "echo mine"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "echo stop"}]}],
    },
}


class InstallTest(HookTestCase):

    def setUp(self):
        super(InstallTest, self).setUp()
        self.claude = os.path.join(self.home, ".claude")
        self.settings = os.path.join(self.claude, "settings.json")
        self.script = os.path.join(self.claude, "belay", "hooks",
                                   "run-hook.sh")

    def install(self, env=None):
        out = subprocess.run([BASH, INSTALL], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, universal_newlines=True,
                             env=env or self.env(), timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out

    def write_settings(self, data):
        os.makedirs(self.claude, exist_ok=True)
        with open(self.settings, "w") as f:
            if isinstance(data, str):
                f.write(data)
            else:
                json.dump(data, f, indent=2)

    def load_settings(self):
        with open(self.settings) as f:
            return json.load(f)

    def belay_commands(self, settings):
        found = []
        for event, groups in settings.get("hooks", {}).items():
            for group in groups:
                for h in group.get("hooks", []):
                    if self.script in h.get("command", ""):
                        found.append((event, group.get("matcher"),
                                      h["command"].rsplit(" ", 1)[1]))
        return sorted(found, key=lambda x: (x[0], x[1] or "", x[2]))

    def expected(self):
        return [("PostCompact", None, "save"),
                ("PreCompact", None, "instructions"),
                ("SessionStart", "compact", "restore"),
                ("SessionStart", "startup|clear|compact", "instructions"),
                ("Stop", None, "model-report"),
                ("SubagentStop", None, "model-check")]

    def test_creates_settings_and_copies_hooks(self):
        self.install()
        for name in ("run-hook.sh", "handoff.py", "modelcheck.py",
                     "compact-instructions.md"):
            self.assertTrue(os.path.isfile(
                os.path.join(self.claude, "belay", "hooks", name)), name)
        self.assertTrue(os.path.isfile(os.path.join(
            self.claude, "skills", "handoff-checkpoint", "SKILL.md")))
        self.assertEqual(self.belay_commands(self.load_settings()),
                         self.expected())
        for groups in self.load_settings()["hooks"].values():
            for group in groups:
                for h in group["hooks"]:
                    self.assertGreaterEqual(h.get("timeout", 0), 15)

    def test_python_cache_folder_is_not_installed(self):
        cache = os.path.join(HOOKS, "__pycache__")
        made = not os.path.isdir(cache)
        os.makedirs(cache, exist_ok=True)
        stale = os.path.join(cache, "stale-for-test.pyc")
        with open(stale, "w") as f:
            f.write("x")
        try:
            self.install()
        finally:
            os.remove(stale)
            if made:
                os.rmdir(cache)
        installed = os.listdir(os.path.join(self.claude, "belay", "hooks"))
        self.assertNotIn("__pycache__", installed)
        self.assertIn("handoff.py", installed)

    def test_installed_hook_runs(self):
        self.install()
        settings = self.load_settings()
        cmd = [h["command"] for g in settings["hooks"]["PreCompact"]
               for h in g["hooks"]][0]
        out = subprocess.run(cmd, shell=True, stdout=subprocess.PIPE,
                             universal_newlines=True, env=self.env())
        self.assertEqual(out.returncode, 0)
        self.assertTrue(out.stdout.startswith("## Compact Instructions"))

    def test_keeps_other_settings_and_backs_up(self):
        self.write_settings(USER_SETTINGS)
        with open(self.settings) as f:
            original = f.read()
        self.install()
        settings = self.load_settings()
        self.assertEqual(settings["model"], "opus")
        self.assertEqual(settings["permissions"], USER_SETTINGS["permissions"])
        self.assertEqual(settings["hooks"]["Stop"][0],
                         USER_SETTINGS["hooks"]["Stop"][0])
        self.assertEqual(len(settings["hooks"]["Stop"]), 2)
        self.assertEqual(settings["hooks"]["SessionStart"][0],
                         USER_SETTINGS["hooks"]["SessionStart"][0])
        self.assertEqual(self.belay_commands(settings), self.expected())
        backups = [n for n in os.listdir(self.claude)
                   if n.startswith("settings.json.") and "bak" in n]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(self.claude, backups[0])) as f:
            self.assertEqual(f.read(), original)

    def test_second_run_changes_nothing(self):
        self.write_settings(USER_SETTINGS)
        self.install()
        with open(self.settings) as f:
            first = f.read()
        self.install()
        with open(self.settings) as f:
            second = f.read()
        self.assertEqual(first, second)
        self.assertEqual(self.belay_commands(json.loads(second)),
                         self.expected())

    def test_without_python_leaves_settings_alone(self):
        self.write_settings(USER_SETTINGS)
        with open(self.settings) as f:
            original = f.read()
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir)
        for tool in ("cp", "rm", "mkdir", "dirname", "cat", "chmod", "date",
                     "uname"):
            real = shutil.which(tool)
            if real:
                os.symlink(real, os.path.join(bindir, tool))
        out = self.install(env=self.env(PATH=bindir))
        with open(self.settings) as f:
            self.assertEqual(f.read(), original)
        self.assertIn(self.script, out.stdout)
        self.assertIn("PostCompact", out.stdout)
        self.assertIn("SubagentStop", out.stdout)
        self.assertIn("model-check", out.stdout)
        self.assertIn("model-report", out.stdout)
        self.assertTrue(os.path.isfile(self.script))

    def test_broken_settings_left_alone(self):
        self.write_settings("{ not json")
        out = self.install()
        with open(self.settings) as f:
            self.assertEqual(f.read(), "{ not json")
        self.assertIn(self.script, out.stdout)

    def test_group_shared_with_another_tool_keeps_the_other_hook(self):
        os.makedirs(self.claude)
        settings = {"hooks": {"PreCompact": [{"hooks": [
            {"type": "command", "command": "echo other-tool"},
            {"type": "command",
             "command": 'bash "%s" instructions' % self.script}]}]}}
        self.write_settings(settings)
        self.install()
        self.install()
        commands = [h["command"]
                    for g in self.load_settings()["hooks"]["PreCompact"]
                    for h in g["hooks"]]
        self.assertIn("echo other-tool", commands)
        self.assertEqual(len([c for c in commands if self.script in c]), 1)

    def test_symlinked_settings_stay_a_symlink_with_their_mode(self):
        dotfiles = os.path.join(self.tmp, "dotfiles")
        os.makedirs(dotfiles)
        target = os.path.join(dotfiles, "settings.json")
        with open(target, "w") as f:
            json.dump({"env": {"API_KEY": "secret"}}, f)
        os.chmod(target, 0o600)
        os.makedirs(self.claude)
        os.symlink(target, self.settings)
        self.install()
        self.assertTrue(os.path.islink(self.settings))
        self.assertEqual(os.readlink(self.settings), target)
        with open(target) as f:
            data = json.load(f)
        self.assertEqual(data["env"], {"API_KEY": "secret"})
        self.assertEqual(self.belay_commands(data), self.expected())
        self.assertEqual(stat.S_IMODE(os.stat(target).st_mode), 0o600)
        backups = [n for n in os.listdir(self.claude) + os.listdir(dotfiles)
                   if "bak" in n]
        self.assertEqual(len(backups), 1)
        for d in (self.claude, dotfiles):
            path = os.path.join(d, backups[0])
            if os.path.exists(path):
                self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_honors_claude_config_dir(self):
        config = os.path.join(self.tmp, "config")
        out = self.install(env=self.env(CLAUDE_CONFIG_DIR=config))
        script = os.path.join(config, "belay", "hooks", "run-hook.sh")
        self.assertTrue(os.path.isfile(script))
        self.assertTrue(os.path.isfile(os.path.join(
            config, "skills", "task-router", "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(config, "CLAUDE.md")))
        with open(os.path.join(config, "settings.json")) as f:
            settings = json.load(f)
        commands = [h["command"] for groups in settings["hooks"].values()
                    for g in groups for h in g["hooks"]]
        self.assertEqual(len(commands), 6)
        for cmd in commands:
            self.assertIn('"%s"' % script, cmd)
        self.assertFalse(os.path.exists(self.claude))
        self.assertIn(config, out.stdout)

    def assert_cannot_write(self, out):
        self.assertNotIn("Traceback", out.stdout + out.stderr)
        self.assertNotIn("isn't JSON", out.stdout)
        self.assertIn("couldn't write", out.stdout)
        self.assertIn(self.script, out.stdout)

    def test_dangling_symlink(self):
        os.makedirs(self.claude)
        os.symlink(os.path.join(self.tmp, "missing", "settings.json"),
                   self.settings)
        out = self.install()
        self.assert_cannot_write(out)
        self.assertTrue(os.path.islink(self.settings))
        self.assertEqual(sorted(os.listdir(self.claude)),
                         ["CLAUDE.md", "belay", "settings.json", "skills"])

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0,
                     "root can write anywhere")
    def test_unwritable_settings_dir(self):
        locked = os.path.join(self.tmp, "locked")
        os.makedirs(locked)
        target = os.path.join(locked, "settings.json")
        with open(target, "w") as f:
            json.dump({"model": "opus"}, f)
        os.makedirs(self.claude)
        os.symlink(target, self.settings)
        os.chmod(locked, 0o555)
        self.addCleanup(os.chmod, locked, 0o755)
        out = self.install()
        self.assert_cannot_write(out)
        self.assertEqual(os.listdir(locked), ["settings.json"])
        with open(target) as f:
            self.assertEqual(json.load(f), {"model": "opus"})
