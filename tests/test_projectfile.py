""".keys project files: parsing, discovery, keys init, and run/env without a project."""

import os
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import SECRET, FakeStore, add, run

from keyslib import projectfile
from keyslib.model import KeysError

HF = "hf_abcdefghijklmnopqrstuv9k2c"


class ParseTest(unittest.TestCase):
    def test_parse(self):
        text = "# comment\n\nOPENROUTER_API_KEY=openrouter\n  HF_TOKEN = hf-main  \nLLM=openrouter\n"
        self.assertEqual(projectfile.parse(text),
                         [("OPENROUTER_API_KEY", "openrouter"), ("HF_TOKEN", "hf-main"), ("LLM", "openrouter")])

    def test_all_problems_at_once(self):
        text = "nonsense\nA=ok\nA=again\nB=not a name\n"
        with self.assertRaises(KeysError) as cm:
            projectfile.parse(text)
        message = str(cm.exception)
        self.assertIn(".keys:1: expected VAR=key-name", message)
        self.assertIn(".keys:3: A is already set on line 2", message)
        self.assertIn(".keys:4:", message)

    def test_a_pasted_secret_is_caught_and_not_echoed(self):
        with self.assertRaises(KeysError) as cm:
            projectfile.parse("OPENROUTER_API_KEY=" + SECRET + "\n")
        self.assertIn("looks like a secret", str(cm.exception))
        self.assertNotIn(SECRET, str(cm.exception))

    def test_ordinary_names_are_not_secrets(self):
        for name in ["openrouter", "hf-main", "openai-inkling-2026", "anthropic.work.v2"]:
            self.assertFalse(projectfile.looks_like_secret(name), name)

    def test_empty(self):
        with self.assertRaises(KeysError):
            projectfile.parse("# nothing here\n")


class ProjectTest(unittest.TestCase):
    """A repo with a .keys at its root, used from a subfolder."""

    def setUp(self):
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter", "--project", "inkling")
        add(self.store, "hf-main", "HuggingFace", "--project", "inkling", secret=HF)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.sub = os.path.join(self.root, "src", "train")
        os.makedirs(self.sub)
        subprocess.run(["git", "init", "-q", self.root], check=True)  # "A repo", as it says
        self.cwd = os.getcwd()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def init(self):
        os.chdir(self.root)
        r = run(self.store, "init", "inkling")
        self.assertEqual(r.code, 0, r.err)
        return r

    def test_init_writes_names_only(self):
        r = self.init()
        with open(os.path.join(self.root, ".keys")) as f:
            text = f.read()
        self.assertIn("HF_TOKEN=hf-main\nOPENROUTER_API_KEY=openrouter\n", text)
        self.assertNotIn(SECRET, text)
        self.assertIn("commit it", r.out)
        self.assertEqual(self.store.secret_reads, [])
        again = run(self.store, "init", "inkling")  # exists: nothing new to add
        self.assertEqual(again.code, 0)
        self.assertIn("already has", again.out)
        self.assertEqual(run(self.store, "init", "inkling", "--force").code, 0)

    def test_find_searches_upward(self):
        self.init()
        expected = os.path.join(self.root, ".keys")
        self.assertEqual(projectfile.find(self.sub), expected)
        self.assertEqual(projectfile.find(self.root), expected)
        os.remove(expected)
        self.assertNotEqual(projectfile.find(self.sub), expected)

    def test_run_from_a_subfolder(self):
        self.init()
        os.chdir(self.sub)
        with mock.patch("os.execvpe") as execvpe:
            r = run(self.store, "run", "--", "python", "train.py")
        self.assertEqual(r.code, 0, r.err)
        env = execvpe.call_args[0][2]
        self.assertEqual(env["OPENROUTER_API_KEY"], SECRET)
        self.assertEqual(env["HF_TOKEN"], HF)

    def test_custom_variable_names_from_the_file(self):
        with open(os.path.join(self.root, ".keys"), "w") as f:
            f.write("LLM_API_KEY=openrouter\nJUDGE_API_KEY=openrouter\n")
        os.chdir(self.sub)
        with mock.patch("os.execvpe") as execvpe:
            run(self.store, "run", "--", "true")
        env = execvpe.call_args[0][2]
        self.assertEqual(env["LLM_API_KEY"], SECRET)
        self.assertEqual(env["JUDGE_API_KEY"], SECRET)

    def test_dry_run_names_the_file(self):
        self.init()
        os.chdir(self.sub)
        r = run(self.store, "run", "--dry-run", "--", "true")
        self.assertIn("From ../../.keys:", r.out)

    def test_env_goes_beside_the_keys_file(self):
        self.init()
        os.chdir(self.sub)
        r = run(self.store, "env", "--add-gitignore")  # a repo: the git guard applies
        self.assertEqual(r.code, 0, r.err)
        with open(os.path.join(self.root, ".env")) as f:
            text = f.read()
        self.assertIn("# Added by keys (../../.keys)", text)
        self.assertIn("HF_TOKEN=" + HF, text)
        self.assertFalse(os.path.exists(os.path.join(self.sub, ".env")))

    def test_missing_keys_reported_together(self):
        with open(os.path.join(self.root, ".keys"), "w") as f:
            f.write("A=openrouter\nB=gone-1\nC=gone-2\n")
        os.chdir(self.root)
        r = run(self.store, "run", "--", "true")
        self.assertEqual(r.code, 1)
        self.assertIn("B needs key gone-1: keys add -c gone-1", r.err)
        self.assertIn("C needs key gone-2", r.err)
        self.assertEqual(self.store.secret_reads, [])

    def test_named_project_wins_over_the_file(self):
        with open(os.path.join(self.root, ".keys"), "w") as f:
            f.write("ONLY=openrouter\n")
        os.chdir(self.root)
        with mock.patch("os.execvpe") as execvpe:
            run(self.store, "run", "inkling", "--", "true")
        env = execvpe.call_args[0][2]
        self.assertIn("HF_TOKEN", env)
        self.assertNotIn("ONLY", env)

    def test_no_project_and_no_file(self):
        os.chdir(self.sub)
        with mock.patch.object(projectfile, "find", return_value=None):
            r = run(self.store, "run", "--", "true")
        self.assertEqual(r.code, 1)
        self.assertIn("keys run --key NAME", r.err)


if __name__ == "__main__":
    unittest.main()
