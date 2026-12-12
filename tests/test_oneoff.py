"""v2.8: one key for one command, without a .keys file."""

import os
import tempfile
import unittest
from unittest import mock

from helpers import SECRET, FakeStore, add, run

from keyslib import detect, model


class OneOffTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.cwd = os.getcwd()
        os.chdir(self.root)
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter")
        add(self.store, "firecrawl", "Firecrawl", secret="fc-0123456789abcdef0123")

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def test_run_with_key_needs_no_keys_file(self):
        with mock.patch("os.execvpe") as execvpe:
            r = run(self.store, "run", "--key", "firecrawl", "--", "true")
        self.assertEqual(r.code, 0, r.err)
        env = execvpe.call_args[0][2]
        self.assertEqual(env["FIRECRAWL_API_KEY"], "fc-0123456789abcdef0123")
        self.assertNotIn("OPENROUTER_API_KEY", env)  # only what was named
        self.assertFalse(os.path.exists(".keys"))

    def test_key_wins_over_a_keys_file(self):
        with open(".keys", "w") as f:
            f.write("OPENROUTER_API_KEY=openrouter\n")
        with mock.patch("os.execvpe") as execvpe:
            run(self.store, "run", "--key", "firecrawl", "--", "true")
        self.assertNotIn("OPENROUTER_API_KEY", execvpe.call_args[0][2])

    def test_another_variable_and_dry_run(self):
        r = run(self.store, "run", "--dry-run", "--key", "openrouter=JUDGE_API_KEY", "--", "true")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("JUDGE_API_KEY", r.out)
        self.assertEqual(self.store.secret_reads, [])

    def test_unknown_and_reserved_keys(self):
        self.assertEqual(run(self.store, "run", "--key", "nope", "--", "true").code, 1)
        r = run(self.store, "run", "--key", "openrouter=LD_PRELOAD", "--", "true")
        self.assertEqual(r.code, 1)
        self.assertEqual(self.store.secret_reads, [])

    def test_two_keys_for_one_variable(self):
        r = run(self.store, "run", "--key", "openrouter=X_KEY", "--key", "firecrawl=X_KEY", "--", "true")
        self.assertEqual(r.code, 1)
        self.assertIn("same variable", r.err)

    def test_env_with_key(self):
        r = run(self.store, "env", "--key", "firecrawl")
        self.assertEqual(r.code, 0, r.err)
        with open(".env") as f:
            text = f.read()
        self.assertIn("FIRECRAWL_API_KEY=fc-0123456789abcdef0123", text)
        self.assertIn("# Added by keys (keys env --key firecrawl)", text)

    def test_the_error_without_keys_file_points_to_key(self):
        with mock.patch("keyslib.projectfile.find", return_value=None):
            r = run(self.store, "run", "--", "true")
        self.assertIn("keys run --key NAME", r.err)


class HomeTest(unittest.TestCase):
    def test_init_refuses_to_write_home_keys(self):
        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            store = FakeStore()
            add(store, "firecrawl", "Firecrawl")
            cwd = os.getcwd()
            os.chdir(home)
            try:
                with mock.patch.dict("os.environ", {"HOME": home}):
                    r = run(store, "init", "--key", "firecrawl")
                    self.assertEqual(r.code, 1)
                    self.assertIn("keys run --key", r.err)
                    self.assertFalse(os.path.exists(os.path.join(home, ".keys")))
                    # Asked for explicitly, it's written, and said not to be a repo's.
                    r = run(store, "init", "--key", "firecrawl", "-o", os.path.join(home, ".keys"))
                    self.assertEqual(r.code, 0, r.err)
                    self.assertNotIn("commit it", r.out)
            finally:
                os.chdir(cwd)


class FirecrawlTest(unittest.TestCase):
    def test_recognised(self):
        self.assertEqual(detect.provider_for("fc-0123456789abcdef0123"), "Firecrawl")
        self.assertEqual(model.entry({"name": "f", "provider": "Firecrawl"})["var"], "FIRECRAWL_API_KEY")


if __name__ == "__main__":
    unittest.main()
