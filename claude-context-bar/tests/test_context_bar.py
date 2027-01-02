"""Run: python3 -m unittest discover -s claude-context-bar/tests"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "context_bar.py")


def run(args=(), stdin="", **env):
    r = subprocess.run([sys.executable, SCRIPT, *args], input=stdin, capture_output=True,
                       text=True, encoding="utf-8", env={**os.environ, **env})
    return r.returncode, r.stdout, r.stderr


def show(data, columns="80", **env):
    code, out, err = run(stdin=json.dumps(data), COLUMNS=columns, **env)
    assert code == 0 and not err, err
    return out, re.sub(r"\033\[[0-9;]*m", "", out).splitlines()


def session(pct, project="/work/app", current="/work/app", used=84_000):
    return {"workspace": {"project_dir": project, "current_dir": current},
            "context_window": {"used_percentage": pct, "total_input_tokens": used}}


class Render(unittest.TestCase):
    def test_bar_and_folder(self):
        _, lines = show(session(42))
        self.assertEqual(lines, ["Context " + "█" * 8 + "░" * 12 + " 42% used (84k tokens)",
                                 "📁 /work/app"])

    def test_colour_changes_as_it_fills(self):
        for pct, code in ((59, 34), (60, 166), (79, 166), (80, 160), (100, 160)):
            self.assertIn(f"\033[38;5;{code}m█", show(session(pct))[0], pct)

    def test_before_first_reply(self):
        _, lines = show(session(None, used=0))
        self.assertIn("starts after the first reply", lines[0])

    def test_small_use_still_shows_one_block(self):
        self.assertEqual(show(session(1))[1][0].count("█"), 1)

    def test_shows_current_folder_only_when_it_moved(self):
        _, lines = show(session(5, current="/work/app/docs"))
        self.assertEqual(lines[1:], ["📁 /work/app", "📁 now in /work/app/docs"])

    def test_home_is_shortened(self):
        home = os.path.expanduser("~")
        self.assertEqual(show(session(5, project=home + "/x", current=home + "/x"))[1][1], "📁 ~/x")

    def test_long_path_fits_and_keeps_the_end(self):
        path = "/a" + "/folder" * 30 + "/last"
        _, lines = show(session(5, project=path, current=path), columns="60")
        self.assertLessEqual(len(lines[1]) + 1, 56)  # the icon is 2 columns wide
        self.assertTrue(lines[1].endswith("/last"))

    def test_control_characters_are_dropped(self):
        out, _ = show(session(5, project="/a\033[2Jb\nc", current="/a\033[2Jb\nc"))
        self.assertNotIn("\033[2J", out)
        self.assertEqual(len(out.splitlines()), 2)

    def test_missing_fields_and_bad_input(self):
        self.assertEqual(len(show({})[1]), 1)
        code, out, err = run(stdin="not json")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("could not read", out)


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = os.path.join(self.tmp.name, "with space")
        os.makedirs(self.dir)
        self.settings = os.path.join(self.dir, "settings.json")

    def write(self, data):
        with open(self.settings, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def read(self):
        with open(self.settings, encoding="utf-8") as f:
            return json.load(f)

    def backups(self):
        return [n for n in os.listdir(self.dir) if ".bak-context-bar-" in n]

    def test_install_keeps_other_settings_then_uninstall_restores(self):
        before = {"model": "x", "hooks": {"Stop": []}}
        self.write(before)
        self.assertEqual(run(["--install"], CLAUDE_CONFIG_DIR=self.dir)[0], 0)
        after = self.read()
        command = after.pop("statusLine")["command"]
        self.assertEqual(after, before)
        self.assertEqual(len(self.backups()), 1)
        r = subprocess.run(command, shell=True, input=json.dumps(session(42)),
                           capture_output=True, text=True, encoding="utf-8")
        self.assertIn("42% used", r.stdout)
        run(["--install"], CLAUDE_CONFIG_DIR=self.dir)  # second time changes nothing
        self.assertEqual(len(self.backups()), 1)
        run(["--uninstall"], CLAUDE_CONFIG_DIR=self.dir)
        self.assertEqual(self.read(), before)

    def test_does_not_replace_someone_elses_status_line(self):
        mine = {"statusLine": {"type": "command", "command": "other.sh"}}
        self.write(mine)
        self.assertEqual(run(["--install"], CLAUDE_CONFIG_DIR=self.dir)[0], 1)
        self.assertEqual(self.read(), mine)
        run(["--uninstall"], CLAUDE_CONFIG_DIR=self.dir)
        self.assertEqual(self.read(), mine)
        self.assertEqual(run(["--install", "--force"], CLAUDE_CONFIG_DIR=self.dir)[0], 0)
        self.assertIn("context_bar.py", self.read()["statusLine"]["command"])


if __name__ == "__main__":
    unittest.main()
