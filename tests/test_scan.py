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

    def keyring(self, text, name="Default_keyring"):
        path = os.path.join(self.home, ".local", "share", "keyrings", name + ".keyring")
        write(path, text, "wb" if isinstance(text, bytes) else "w")
        return path

    PLAIN = "[keyring]\ndisplay-name=Default keyring\n\n[2]\nsecret=%s\n\n[3]\nsecret=%s\n" % (OR, TV)

    def test_home_scan_reads_the_keyring_and_never_says_to_edit_it(self):
        path = self.keyring(self.PLAIN)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""}):
            code, data = self.scan_json(self.home)
            text = run(self.store, "scan", self.home).out
        self.assertEqual(code, 1)
        self.assertEqual([(f["path"], f["name"], f["kind"]) for f in data["findings"]],
                         [(path, "openrouter", "keyring"), (path, None, "keyring")])
        self.assertEqual(data["looked"], 1)  # read first, not twice
        self.assertIn("(the keyring itself)", text)
        self.assertIn("Don't edit or delete this file", text)
        self.assertIn("#is-your-keyring-encrypted", text)
        self.assertNotIn("take it out", text)
        self.assertNotIn("take them out", text)
        for secret in (OR, TV):
            self.assertNotIn(secret[6:-4], text + json.dumps(data))

    def test_keyring_is_read_before_the_limit_and_over_the_size_cap(self):
        self.keyring(self.PLAIN + "#" * scan.MAX_FILE)
        for i in range(5):
            write(os.path.join(self.home, "a%d.txt" % i), "x\n")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""}):
            findings, state = scan.scan([self.home], {}, limit=2)
        self.assertTrue(state["stopped"])
        self.assertEqual([f["kind"] for f in findings], ["keyring"])

    def test_copied_keyring_elsewhere_and_encrypted_one(self):
        write("backup/old.keyring", self.PLAIN)
        self.keyring(b"GnomeKeyring\n\r\0\n" + OR.encode())
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""}):
            self.assertEqual(self.scan_json(self.home)[0], 0)
        self.assertEqual({f["kind"] for f in self.scan_json("backup")[1]["findings"]}, {"keyring"})

    def test_project_scan_leaves_the_keyring_alone(self):
        self.keyring(self.PLAIN)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""}):
            self.assertEqual(self.scan_json(self.repo)[0], 0)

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
        for prefix in ("kilo_pat_", "kilo_bot_"):
            key = prefix + "9fA3x7c1E5_" * 4 + "b8D2f"
            self.assertEqual(scan.scan_text("x = %s\n" % key, {}), [(1, None, "Kilo", "kilo_…8D2f")])
            self.assertEqual(scan.scan_text("x = %s\n" % key[:-1], {}), [])  # not a whole one
        hexa = "9f3a7c1e5b8d2f40a6c9e7b31d5f8a2c" * 2
        mixed = "q7Rk2Vt9Xb4Lm6Pz8Wn3Jd5Hc1Gf0Sy" * 3
        for key, provider in (("apify_api_" + mixed[:36], "Apify"), ("dp.pt." + mixed[:43], "Doppler"), ("dp.st.dev." + mixed[:43], "Doppler"),
                              ("npm_" + mixed[:36], "npm"), ("lin_api_" + mixed[:40], "Linear"), ("sntryu_" + hexa, "Sentry"),
                              ("sbp_" + hexa[:40], "Supabase"), ("figd_" + mixed[:40], "Figma"), ("PMAK-%s-%s" % (hexa[:24], hexa[:34]), "Postman"),
                              ("napi_" + hexa, "Neon"), ("nfp_" + mixed[:36], "Netlify"), ("HRKU-AA" + mixed[:58], "Heroku"),
                              ("bkua_" + hexa[:40], "Buildkite"), ("CCIPAT_%s_%s" % (mixed[:22], hexa[:40]), "CircleCI"),
                              ("b10_%s.%s" % (mixed[:8], mixed[:32]), "Baseten"), ("xkeysib-%s-%s" % (hexa, mixed[:16]), "Brevo")):
            found = scan.scan_text("x = '%s'\n" % key, {})
            self.assertEqual([f[2] for f in found], [provider], key[:8])
            self.assertNotIn(key[5:-4], str(found))

    def test_looks_real(self):
        self.assertTrue(scan.looks_real(OR))
        for fake in ("sk-or-v1-xxxxxxxxxxxxxxxxxxxx", "sk-or-v1-your-key-goes-here-0000",
                     "hf_0123456789abcdefghijklmn", "tvly-aaaaaaaaaaaaaaaaaaaa1"):
            self.assertFalse(scan.looks_real(fake), fake)


if __name__ == "__main__":
    unittest.main()
