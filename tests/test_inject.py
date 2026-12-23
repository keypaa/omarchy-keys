"""keys run and keys env: resolution, exec, .env merging, permissions, the git guard."""

import os
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import SECRET, FakeStore, add, run

from keyslib import dotenv, gitguard, inject
from keyslib.model import KeysError

HF = "hf_abcdefghijklmnopqrstuv9k2c"


def project_store():
    store = FakeStore()
    add(store, "openrouter", "OpenRouter", "--project", "inkling,detector")
    add(store, "hf-main", "HuggingFace", "--project", "inkling", secret=HF)
    add(store, "openai", "OpenAI", "--project", "other")
    return store


class ResolveTest(unittest.TestCase):
    def test_from_project(self):
        bindings = inject.from_project(project_store(), "inkling")
        self.assertEqual([(b.var, b.name) for b in bindings],
                         [("HF_TOKEN", "hf-main"), ("OPENROUTER_API_KEY", "openrouter")])

    def test_unknown_project_names_the_known_ones(self):
        with self.assertRaises(KeysError) as cm:
            inject.from_project(project_store(), "nope")
        self.assertIn("detector, inkling, other", str(cm.exception))

    def test_conflict_is_an_error(self):
        store = project_store()
        add(store, "openrouter-2", "OpenRouter", "--project", "inkling")
        with self.assertRaises(KeysError) as cm:
            inject.from_project(store, "inkling")
        self.assertIn("OPENROUTER_API_KEY is wanted by openrouter and openrouter-2", str(cm.exception))


class RunTest(unittest.TestCase):
    def setUp(self):
        self.store = project_store()

    def test_exec_with_keys_in_the_environment(self):
        with mock.patch("os.execvpe") as execvpe, mock.patch.dict(os.environ, {"KEEP": "1"}, clear=False):
            r = run(self.store, "run", "inkling", "--", "python", "train.py", "--lr", "3e-4")
        self.assertEqual(r.code, 0, r.err)
        file, argv, env = execvpe.call_args[0]
        self.assertEqual((file, argv), ("python", ["python", "train.py", "--lr", "3e-4"]))
        self.assertEqual(env["OPENROUTER_API_KEY"], SECRET)
        self.assertEqual(env["HF_TOKEN"], HF)
        self.assertEqual(env["KEEP"], "1")
        self.assertIn("HF_TOKEN (hf-main), OPENROUTER_API_KEY (openrouter) -> python", r.err)
        self.assertNotIn(SECRET, r.out + r.err)
        self.assertNotIn(HF, r.out + r.err)

    def test_command_flags_are_not_parsed_by_keys(self):
        with mock.patch("os.execvpe") as execvpe:
            r = run(self.store, "run", "inkling", "--", "ls", "--help", "-q")
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(execvpe.call_args[0][1], ["ls", "--help", "-q"])

    def test_replacing_a_set_variable_is_mentioned(self):
        with mock.patch("os.execvpe"), mock.patch.dict(os.environ, {"HF_TOKEN": "old"}):
            r = run(self.store, "run", "inkling", "--", "true")
        self.assertIn("replacing HF_TOKEN", r.err)

    def test_quiet(self):
        with mock.patch("os.execvpe"):
            r = run(self.store, "run", "inkling", "-q", "--", "true")
        self.assertEqual(r.err, "")

    def test_dry_run_reads_no_secret(self):
        with mock.patch("os.execvpe") as execvpe:
            r = run(self.store, "run", "inkling", "--dry-run", "--", "npm", "run", "dev")
        execvpe.assert_not_called()
        self.assertEqual(self.store.secret_reads, [])
        self.assertIn("HF_TOKEN", r.out)
        self.assertIn("hf-main (hf_…9k2c)", r.out)
        self.assertIn("-> npm run dev", r.out)

    def test_missing_separator_or_command(self):
        self.assertEqual(run(self.store, "run", "inkling", "true").code, 2)
        r = run(self.store, "run", "inkling", "--")
        self.assertEqual(r.code, 1)
        self.assertIn("no command", r.err)

    def test_command_not_found(self):
        r = run(self.store, "run", "inkling", "--", "definitely-not-a-command-xyz")
        self.assertEqual(r.code, 1)
        self.assertIn("command not found", r.err)

    def test_expired_key_warns_but_runs(self):
        run(self.store, "edit", "hf-main", "--expires", "2000-01-01")
        with mock.patch("os.execvpe") as execvpe:
            r = run(self.store, "run", "inkling", "--", "true")
        execvpe.assert_called_once()
        self.assertIn("hf-main (HF_TOKEN) expired on 2000-01-01", r.err)


class MergeTest(unittest.TestCase):
    def test_new_file(self):
        text, updated, added = dotenv.merge("", {"A": "1", "B": "x y"}, "# Added by keys")
        self.assertEqual(text, "# Added by keys\nA=1\nB='x y'\n")
        self.assertEqual((updated, added), ([], ["A", "B"]))

    def test_keeps_other_lines_and_updates_in_place(self):
        before = "# my settings\nDEBUG=1\nexport HF_TOKEN=old\n\nPORT=3000\nHF_TOKEN=dupe"
        text, updated, added = dotenv.merge(before, {"HF_TOKEN": "new", "OPENAI_API_KEY": "k"}, "# Added by keys")
        self.assertEqual(text, "# my settings\nDEBUG=1\nexport HF_TOKEN=new\n\nPORT=3000\n\n"
                               "# Added by keys\nOPENAI_API_KEY=k\n")
        self.assertEqual((updated, added), (["HF_TOKEN"], ["OPENAI_API_KEY"]))

    def test_values(self):
        self.assertEqual(dotenv.format_value("sk-or-v1-abc_DEF.123=="), "sk-or-v1-abc_DEF.123==")
        self.assertEqual(dotenv.format_value("a$b#c"), "'a$b#c'")
        with self.assertRaises(KeysError):
            dotenv.format_value("it's")

    def test_remove(self):
        before = "DEBUG=1\n\n# Added by keys (keys env x)\nA=1\nB=2\n"
        text, removed = dotenv.remove(before, {"A", "B"})
        self.assertEqual(text, "DEBUG=1\n")
        self.assertEqual(removed, ["A", "B"])
        self.assertEqual(dotenv.remove("A=1\n", {"A"}), ("", ["A"]))


class EnvCommandTest(unittest.TestCase):
    def setUp(self):
        self.store = project_store()
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, ".env")

    def tearDown(self):
        self.dir.cleanup()

    def env(self, *extra):
        return run(self.store, "env", "inkling", "-o", self.path, *extra)

    def read(self):
        with open(self.path) as f:
            return f.read()

    def mode(self):
        return stat.S_IMODE(os.stat(self.path).st_mode)

    def test_writes_a_private_file_outside_git(self):
        r = self.env()
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(self.mode(), 0o600)
        self.assertIn("OPENROUTER_API_KEY=" + SECRET, self.read())
        self.assertIn("added HF_TOKEN, OPENROUTER_API_KEY", r.out)
        self.assertNotIn(SECRET, r.out + r.err)
        self.assertEqual([f for f in os.listdir(self.dir.name) if f.endswith(".tmp")], [])

    def test_second_run_updates_and_tightens(self):
        with open(self.path, "w") as f:
            f.write("PORT=3000\nHF_TOKEN=stale\n")
        os.chmod(self.path, 0o644)
        r = self.env()
        self.assertIn("updated HF_TOKEN", r.out)
        self.assertIn("Tightened its permissions from 644 to 600", r.out)
        self.assertEqual(self.mode(), 0o600)
        self.assertTrue(self.read().startswith("PORT=3000\nHF_TOKEN=" + HF + "\n"))

    def test_remove(self):
        with open(self.path, "w") as f:
            f.write("PORT=3000\n")
        self.env()
        r = self.env("--remove")
        self.assertIn("Removed HF_TOKEN, OPENROUTER_API_KEY", r.out)
        self.assertEqual(self.read(), "PORT=3000\n")
        self.assertEqual(self.store.secret_reads[-2:], ["hf-main", "openrouter"])  # only from the write

    def test_dry_run(self):
        r = self.env("--dry-run")
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.store.secret_reads, [])
        self.assertIn("Not in a git repository", r.out)


class GitGuardTest(unittest.TestCase):
    def setUp(self):
        self.store = project_store()
        self.dir = tempfile.TemporaryDirectory()
        self.repo = self.dir.name
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.path = os.path.join(self.repo, ".env")

    def tearDown(self):
        self.dir.cleanup()

    def env(self, *extra):
        return run(self.store, "env", "inkling", "-o", self.path, *extra)

    def test_refuses_when_git_would_commit_it(self):
        r = self.env()
        self.assertEqual(r.code, 1)
        self.assertIn("git would commit", r.err)
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(self.store.secret_reads, [])

    def test_add_gitignore(self):
        r = self.env("--add-gitignore")
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(gitguard.status(self.path), "ignored")
        with open(os.path.join(self.repo, ".gitignore")) as f:
            self.assertIn("/.env", f.read())
        # Idempotent: a second run doesn't add the line again.
        self.env("--add-gitignore")
        with open(os.path.join(self.repo, ".gitignore")) as f:
            self.assertEqual(f.read().count("/.env"), 1)

    def test_already_ignored(self):
        with open(os.path.join(self.repo, ".gitignore"), "w") as f:
            f.write(".env\n")
        self.assertEqual(self.env().code, 0)

    def test_tracked_file_is_refused_even_with_add_gitignore(self):
        with open(self.path, "w") as f:
            f.write("PORT=1\n")
        subprocess.run(["git", "-C", self.repo, "add", ".env"], check=True)
        r = self.env("--add-gitignore")
        self.assertEqual(r.code, 1)
        self.assertIn("git already tracks", r.err)
        self.assertEqual(self.env("--force").code, 0)


if __name__ == "__main__":
    unittest.main()
