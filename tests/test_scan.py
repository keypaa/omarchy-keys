"""keys scan: saved and unsaved keys found in plain text, reported masked."""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import FakeStore, add, run

from keyslib import scan

# Built at run time, so `keys scan` over this repo doesn't report its own fixtures.
OR = "sk-or-v1-" + "9f3a7c1e5b8d2f40a6c9e7b31d5f8a2c"
HF = "hf_" + "Qm7ZtR2pLw9KxV4nB8cJ6dHs3Fg"           # saved
TV = "tvly-" + "k3J9qP2wX7mR5tN8vL4zB6yH1c"          # not saved
DOCS = "export OPENROUTER_API_KEY=sk-or-v1-xxxxxxxxxxxxxxxxxxxxxxxx  # or sk-or-v1-your-key-here-please\n"


def write(path, text, mode="w"):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, mode) as f:
        f.write(text)


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.realpath(self.tmp.name)
        self.repo = os.path.join(self.root, "repo")
        os.makedirs(self.repo)
        self.home = os.path.join(self.root, "home")
        os.makedirs(self.home)
        self.cwd = os.getcwd()
        os.chdir(self.repo)
        self.addCleanup(os.chdir, self.cwd)
        patch = mock.patch.dict(os.environ, {"HOME": self.home})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("HISTFILE", None)
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter", secret=OR)
        add(self.store, "hf-main", "HuggingFace", secret=HF)

    def scan_json(self, *args):
        r = run(self.store, "scan", "--json", *args)
        return r.code, json.loads(r.out)

    def test_finds_saved_and_unsaved_keys_masked(self):
        write("src/config.py", "import os\n\nKEY = '%s'\nOTHER = \"%s\"\n" % (OR, TV))
        write("README.md", DOCS)
        r = run(self.store, "scan", "--no-history")
        self.assertEqual(r.code, 1)
        out = r.out + r.err
        self.assertIn("src/config.py", out)
        self.assertIn("line 3  openrouter  sk-…8a2c", out)
        self.assertIn("line 4  an unsaved Tavily key  tvly-…yH1c", out)
        self.assertNotIn("README.md", out)  # placeholders from documentation
        for secret in (OR, HF, TV):
            self.assertNotIn(secret[6:-4], out)
        self.assertIn("2 keys in plain text, in 1 file", out)

    def test_fix_depends_on_the_file(self):
        write(".env", "HF_TOKEN=%s\n" % HF)
        write("api/.env", "# Added by keys env (inkling)\nOPENROUTER_API_KEY=%s\n" % OR)
        code, data = self.scan_json("--no-history")
        self.assertEqual(code, 1)
        kinds = {f["path"]: f["kind"] for f in data["findings"]}
        self.assertEqual(kinds, {os.path.join(self.repo, ".env"): "env",
                                 os.path.join(self.repo, "api", ".env"): "keys-env"})
        out = run(self.store, "scan", "--no-history").out
        self.assertIn("Fix: keys import --move .env", out)
        self.assertIn("keys env --remove", out)

    def test_committed_file_says_rotate(self):
        subprocess.run(["git", "init", "-q"], check=True)
        write("deploy.sh", "curl -H 'Authorization: Bearer %s'\n" % HF)
        subprocess.run(["git", "add", "deploy.sh"], check=True)
        code, data = self.scan_json("--no-history")
        self.assertTrue(data["findings"][0]["tracked"])
        self.assertIn("git tracks this file", run(self.store, "scan", "--no-history").out)

    def test_shell_history_only_by_default(self):
        write(os.path.join(self.home, ".bash_history"), "ls\nexport HF_TOKEN=%s\ncd\n" % HF)
        code, data = self.scan_json()
        self.assertEqual([(os.path.basename(f["path"]), f["line"], f["kind"]) for f in data["findings"]],
                         [(".bash_history", 2, "history")])
        self.assertIn("delete that line", run(self.store, "scan").out)
        self.assertEqual(self.scan_json("--no-history")[1]["findings"], [])
        self.assertEqual(self.scan_json(".")[1]["findings"], [])  # paths given: just those

    def test_skips_what_it_should(self):
        write("node_modules/pkg/index.js", "k='%s'\n" % OR)
        write(".git/config", "token=%s\n" % OR)
        write("blob.bin", b"\0\0" + OR.encode(), "wb")
        write("big.log", "x" * (scan.MAX_FILE + 1) + OR)
        outside = os.path.join(self.root, "outside.txt")
        write(outside, OR + "\n")
        os.symlink(outside, "link.txt")  # points out of the folder scanned
        code, data = self.scan_json("--no-history")
        self.assertEqual((code, data["findings"]), (0, []))
        self.assertIn("No keys in plain text", run(self.store, "scan", "--no-history").out)

    def test_limit(self):
        for i in range(5):
            write("f%d.txt" % i, "nothing\n")
        findings, state = scan.scan(["."], {}, limit=2)
        self.assertTrue(state["stopped"])
        self.assertEqual(state["files"], 2)

    def test_missing_path(self):
        r = run(self.store, "scan", "nope")
        self.assertEqual(r.code, 1)
        self.assertIn("no such file or folder", r.err)

    def test_formats_not_prefixes(self):
        # Seen in the wild: a page token with Voyage's `pa-`, a model named pplx-…
        text = "nonce pa-Hlio-wYnj7S1NOKQZk60g\nmodel pplx-decider-v1-27b-benchmarks\n"
        self.assertEqual(scan.scan_text(text, {}), [])
        self.assertEqual(scan.scan_text("x = %s\n" % TV, {}), [(1, None, "Tavily", "tvly-…yH1c")])

    def test_looks_real(self):
        self.assertTrue(scan.looks_real(OR))
        for fake in ("sk-or-v1-xxxxxxxxxxxxxxxxxxxx", "sk-or-v1-your-key-goes-here-0000",
                     "hf_0123456789abcdefghijklmn", "tvly-aaaaaaaaaaaaaaaaaaaa1"):
            self.assertFalse(scan.looks_real(fake), fake)


if __name__ == "__main__":
    unittest.main()
