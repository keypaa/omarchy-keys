"""keys skill: the SKILL.md itself, user-wide links, repo copies."""

import os
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import ROOT, FakeStore, run

from keyslib import skill
from keyslib.model import VERSION

SKILL_MD = ROOT / "skill" / "keys" / "SKILL.md"


class SkillFileTest(unittest.TestCase):
    """Agent Skills spec: front matter with a name matching the folder and a
    description of at most 1024 characters."""

    def front_matter(self):
        text = SKILL_MD.read_text()
        self.assertTrue(text.startswith("---\n"))
        return text[4:text.index("\n---\n", 4)]

    def test_name(self):
        self.assertRegex(self.front_matter(), r"(?m)^name: keys$")

    def test_description_length(self):
        fm = self.front_matter()
        description = " ".join(line.strip() for line in fm.split("description:", 1)[1].splitlines()
                               if line.strip() and line.strip() != ">")
        self.assertGreater(len(description), 200)
        self.assertLessEqual(len(description), 1024)

    def test_every_command_it_mentions_exists(self):
        text = SKILL_MD.read_text()
        commands = set(re.findall(r"`keys (\w+)", text)) | set(re.findall(r"^keys (\w+)", text, re.M))
        r = run(FakeStore(), "--help")
        for command in commands:
            self.assertIn(command, r.out, command)

    def test_it_never_shows_how_to_print_a_secret(self):
        for paragraph in SKILL_MD.read_text().split("\n\n"):
            if "echo $" in paragraph or "printenv" in paragraph:
                # Only as a counter-example in the rules.
                self.assertIn("Don't run", paragraph)


class Home(unittest.TestCase):
    """A fake HOME with Claude Code and Pi in use, a fresh git repo as cwd."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        for d in (".claude", ".pi"):
            os.makedirs(os.path.join(self.home, d))
        self.repo = os.path.join(self.tmp.name, "inkling")
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.env = mock.patch.dict(os.environ, {"HOME": self.home})
        self.env.start()
        self.cwd = os.getcwd()
        os.chdir(self.repo)

    def tearDown(self):
        os.chdir(self.cwd)
        self.env.stop()
        self.tmp.cleanup()

    def path(self, *parts):
        return os.path.join(self.home, *parts)


class UserTest(Home):
    def test_links_into_harnesses_in_use(self):
        r = run(FakeStore(), "skill", "install")
        self.assertEqual(r.code, 0, r.err)
        for link in (".agents/skills/keys", ".claude/skills/keys", ".pi/agent/skills/keys"):
            self.assertTrue(os.path.islink(self.path(link)), link)
            self.assertTrue(os.path.isfile(self.path(link, "SKILL.md")))
        self.assertFalse(os.path.lexists(self.path(".codex/skills/keys")))  # not in use
        self.assertIn("already linked", run(FakeStore(), "skill", "install").out)

    def test_users_own_skill_wins(self):
        os.makedirs(self.path(".claude/skills/keys"))
        r = run(FakeStore(), "skill", "install")
        self.assertIn("the user's own; left alone", r.out)
        self.assertFalse(os.path.islink(self.path(".claude/skills/keys")))

    def test_only_some_harnesses(self):
        run(FakeStore(), "skill", "install", "--harness", "pi")
        self.assertTrue(os.path.islink(self.path(".pi/agent/skills/keys")))
        self.assertFalse(os.path.lexists(self.path(".claude/skills/keys")))

    def test_uninstall_removes_only_our_links(self):
        run(FakeStore(), "skill", "install")
        os.unlink(self.path(".pi/agent/skills/keys"))
        os.makedirs(self.path(".pi/agent/skills/keys"))  # the user's own now
        run(FakeStore(), "skill", "uninstall")
        self.assertFalse(os.path.lexists(self.path(".claude/skills/keys")))
        self.assertTrue(os.path.isdir(self.path(".pi/agent/skills/keys")))

    def test_status(self):
        run(FakeStore(), "skill", "install", "--harness", "claude")
        out = run(FakeStore(), "skill", "status").out
        self.assertRegex(out, r"user\s+claude\s+linked")
        self.assertRegex(out, r"user\s+codex\s+harness not in use")


class ProjectTest(Home):
    def test_copy_and_relative_link(self):
        os.makedirs("src")
        os.chdir("src")  # installs at the repo root from anywhere inside
        r = run(FakeStore(), "skill", "install", "--project")
        self.assertEqual(r.code, 0, r.err)
        shared = os.path.join(self.repo, ".agents/skills/keys")
        claude = os.path.join(self.repo, ".claude/skills/keys")
        self.assertFalse(os.path.islink(shared))
        self.assertEqual(os.readlink(claude), "../../.agents/skills/keys")
        with open(os.path.join(claude, "SKILL.md")) as f:
            text = f.read()
        self.assertTrue(text.startswith("---\nname: keys\n"))
        self.assertIn("Installed by keys %s" % VERSION, text)
        self.assertEqual(skill.installed_version(shared), VERSION)

    def test_update_reports_the_old_version(self):
        run(FakeStore(), "skill", "install", "--project")
        md = os.path.join(self.repo, ".agents/skills/keys/SKILL.md")
        with open(md) as f:
            old = f.read().replace("keys %s" % VERSION, "keys 0.9.0")
        with open(md, "w") as f:
            f.write(old)
        self.assertIn("update: keys skill install --project", run(FakeStore(), "skill", "status").out)
        self.assertIn("updated from 0.9.0", run(FakeStore(), "skill", "install", "--project").out)

    def test_refuses_to_overwrite_a_foreign_skill(self):
        os.makedirs(".agents/skills/keys")
        with open(".agents/skills/keys/SKILL.md", "w") as f:
            f.write("---\nname: keys\ndescription: someone else's\n---\n")
        r = run(FakeStore(), "skill", "install", "--project")
        self.assertEqual(r.code, 1)
        self.assertIn("wasn't installed by keys", r.err)

    def test_uninstall_leaves_no_empty_folders(self):
        run(FakeStore(), "skill", "install", "--project")
        run(FakeStore(), "skill", "uninstall", "--project")
        self.assertFalse(os.path.exists(".agents"))
        self.assertFalse(os.path.exists(".claude"))


if __name__ == "__main__":
    unittest.main()
