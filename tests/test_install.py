import json
import os
import shutil
import subprocess

from support import BASH, REPO, HookTestCase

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
                ("SessionStart", "startup|clear|compact", "instructions")]

    def test_creates_settings_and_copies_hooks(self):
        self.install()
        for name in ("run-hook.sh", "handoff.py", "compact-instructions.md"):
            self.assertTrue(os.path.isfile(
                os.path.join(self.claude, "belay", "hooks", name)), name)
        self.assertTrue(os.path.isfile(os.path.join(
            self.claude, "skills", "handoff-checkpoint", "SKILL.md")))
        self.assertEqual(self.belay_commands(self.load_settings()),
                         self.expected())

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
        self.assertEqual(settings["hooks"]["Stop"],
                         USER_SETTINGS["hooks"]["Stop"])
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
        self.assertTrue(os.path.isfile(self.script))

    def test_broken_settings_left_alone(self):
        self.write_settings("{ not json")
        out = self.install()
        with open(self.settings) as f:
            self.assertEqual(f.read(), "{ not json")
        self.assertIn(self.script, out.stdout)
