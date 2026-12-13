"""keys import: a .env's keys into the keyring, masked, asked, never printed."""

import os
import stat
import subprocess
import tempfile
import unittest

from helpers import FakeStore, add, run

from keyslib import dotenv
from keyslib.cmd_import import provider_for_var

OR = "sk-or-v1-" + "a" * 24 + "1234"
OR2 = "sk-or-v1-" + "b" * 24 + "5678"
HF = "hf_" + "c" * 30 + "9k2c"
STRIPE = "sk_live_" + "d" * 22 + "9999"

ENV = """# app
DEBUG=true
PORT=3000
DATABASE_URL=postgres://u:p@h/db
OPENROUTER_API_KEY=%s
export HF_TOKEN='%s'  # main token
STRIPE_SECRET_KEY="%s"
JUDGE_KEY=%s
GIT_TOKEN=ghp_%s
TEMPLATE="${OPENROUTER_API_KEY}"
""" % (OR, HF, STRIPE, OR, "e" * 36)


class ParseTest(unittest.TestCase):
    def test_values(self):
        got = dotenv.values("A=1\nexport B='x y'  # c\nC=\"q\"\nD=\"a$b\"\nE='open\nF=v # note\nG=$H\nH=a\\\\b\n")
        self.assertEqual(got, [(1, "A", "1"), (2, "B", "x y"), (3, "C", "q"), (4, "D", None), (5, "E", None),
                               (6, "F", "v"), (7, "G", None), (8, "H", None)])

    def test_provider_for_var(self):
        self.assertEqual(provider_for_var("TAVILY_API_KEY"), "Tavily")
        self.assertEqual(provider_for_var("HF_TOKEN"), "HuggingFace")
        self.assertEqual(provider_for_var("STRIPE_SECRET_KEY"), "Stripe")
        self.assertEqual(provider_for_var("MY_SERVICE_TOKEN"), "My Service")
        self.assertEqual(provider_for_var("DEBUG"), "")


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(os.chdir, self.cwd)
        with open(".env", "w") as f:
            f.write(ENV)
        self.store = FakeStore()

    def secrets(self):
        return {name: secret for name, (_, secret) in self.store.items.items()}

    def assert_no_values(self, r):
        for secret in (OR, HF, STRIPE):
            self.assertNotIn(secret[8:-4], r.out + r.err)

    def test_plan_then_save(self):
        r = run(self.store, "import", "--yes", "--project", "inkling")
        self.assertEqual(r.code, 0, r.err)
        self.assert_no_values(r)
        self.assertIn("left alone (not a key): DEBUG, PORT, DATABASE_URL", r.out)
        self.assertIn("left alone (keys never sets this variable): GIT_TOKEN", r.out)
        self.assertIn("TEMPLATE", r.out)
        self.assertEqual(self.secrets(), {"openrouter": OR, "huggingface": HF, "stripe": STRIPE})
        attrs = {n: a for n, (a, _) in self.store.items.items()}
        self.assertNotIn("var", attrs["openrouter"])                 # the provider's own variable
        self.assertEqual(attrs["stripe"]["var"], "STRIPE_SECRET_KEY")  # kept as the file had it
        self.assertEqual(attrs["stripe"]["project"], "inkling")
        self.assertIn("the same key as above, openrouter", r.out)    # JUDGE_KEY: one key, two variables
        with open(".env") as f:
            self.assertEqual(f.read(), ENV)                          # untouched without --move
        self.assertIn("keys import --move .env", r.out)

    def test_asks_and_refuses_without_a_terminal(self):
        r = run(self.store, "import")
        self.assertEqual(r.code, 1)
        self.assertIn("--yes", r.err)
        self.assertEqual(self.store.items, {})

    def test_dry_run_changes_nothing(self):
        r = run(self.store, "import", "--dry-run", "--move")
        self.assertEqual(r.code, 0, r.err)
        self.assertEqual(self.store.items, {})
        self.assertFalse(os.path.exists(".keys"))
        with open(".env") as f:
            self.assertEqual(f.read(), ENV)

    def test_already_saved_is_matched_not_duplicated(self):
        add(self.store, "or-main", "OpenRouter", secret=OR)
        add(self.store, "decoy", "OpenRouter", secret=OR2)
        self.store.secret_reads.clear()
        r = run(self.store, "import", "--yes")
        self.assertIn("already saved as or-main", r.out)
        self.assertEqual(sorted(self.secrets()), ["decoy", "huggingface", "or-main", "stripe"])
        # Only the key with the same masked hint was decrypted to compare.
        self.assertEqual(set(self.store.secret_reads), {"or-main"})

    def test_move(self):
        r = run(self.store, "import", "--yes", "--move")
        self.assertEqual(r.code, 0, r.err)
        with open(".env") as f:
            left = f.read()
        self.assertEqual(left, "# app\nDEBUG=true\nPORT=3000\nDATABASE_URL=postgres://u:p@h/db\n"
                               "GIT_TOKEN=ghp_%s\nTEMPLATE=\"${OPENROUTER_API_KEY}\"\n" % ("e" * 36))
        self.assertEqual(stat.S_IMODE(os.stat(".env").st_mode), 0o600)
        with open(".keys") as f:
            keys_file = f.read()
        for line in ("OPENROUTER_API_KEY=openrouter", "HF_TOKEN=huggingface", "STRIPE_SECRET_KEY=stripe",
                     "JUDGE_KEY=openrouter"):
            self.assertIn(line + "\n", keys_file)
        # keys run now gives the same environment.
        r = run(self.store, "run", "--dry-run", "--", "true")
        self.assertEqual(r.code, 0, r.err)

    def test_move_removes_a_file_left_empty(self):
        with open(".env", "w") as f:
            f.write("OPENROUTER_API_KEY=%s\n" % OR)
        r = run(self.store, "import", "--yes", "--move")
        self.assertEqual(r.code, 0, r.err)
        self.assertFalse(os.path.exists(".env"))

    def test_move_keeps_the_env_when_keys_clashes(self):
        with open(".keys", "w") as f:
            f.write("OPENROUTER_API_KEY=other\n")
        r = run(self.store, "import", "--yes", "--move")
        self.assertEqual(r.code, 1)
        self.assertIn("already binds OPENROUTER_API_KEY to other", r.err)
        with open(".env") as f:
            self.assertEqual(f.read(), ENV)  # .keys first: the values stay where they were

    def test_symlinked_env_is_read_but_not_rewritten(self):
        os.rename(".env", "real.env")
        os.symlink("real.env", ".env")
        r = run(self.store, "import", "--yes", "--move")
        self.assertEqual(r.code, 1)
        self.assertIn("symlink", r.err)
        self.assertTrue(os.path.islink(".env"))
        with open("real.env") as f:
            self.assertEqual(f.read(), ENV)

    def test_warns_when_git_tracks_the_file(self):
        subprocess.run(["git", "init", "-q"], check=True)
        subprocess.run(["git", "add", ".env"], check=True)
        r = run(self.store, "import", "--yes")
        self.assertIn("git tracks .env", r.err)
        self.assertIn("Rotate", r.err)

    def test_nothing_to_import(self):
        with open(".env", "w") as f:
            f.write("DEBUG=1\n")
        r = run(self.store, "import")
        self.assertEqual(r.code, 0)
        self.assertIn("No keys in .env", r.out)

    def test_missing_file(self):
        r = run(self.store, "import", "nope.env")
        self.assertEqual(r.code, 1)
        self.assertIn("no nope.env", r.err)


if __name__ == "__main__":
    unittest.main()
