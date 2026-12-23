"""A key typed where something else goes is neither saved there nor shown."""

import os
import tempfile
import unittest
from unittest import mock

import helpers
from keyslib import check, cli, model, scan
from keyslib.cmd_scan import _shown

KEY = "gsk_" + "a1B2c3D4e5F6g7" * 4
HEX = "0a1b2c3d4e5f60718293a4b5c6d7e8f9"


class Misplaced(unittest.TestCase):
    def setUp(self):
        self.store = helpers.FakeStore()
        helpers.add(self.store, "main")

    def test_everywhere_a_word_goes(self):
        for key in (KEY, HEX, "sk_" + "live_AbCdEfGhIjKlMnOpQrStUv12"):
            for args in (["add", key], ["add", "x", "--provider", key], ["add", "x", "--project", key], ["add", "x", key],
                         ["add", "x", "--var", key], ["edit", "main", "--rename", key], ["edit", "main", "--provider", key],
                         ["edit", "main", "--add-project", key], ["edit", key, "--no-expiry"], ["copy", key], ["rm", key, "-y"],
                         ["check", key], ["run", "--key", key, "--", "true"], ["run", key, "--", "true"], ["env", key],
                         ["env", "--key", key], ["vars", key], ["list", "--project", key], ["init", "--key", key], [key],
                         ["import", key], ["scan", key]):
                r = helpers.run(self.store, *args)
                self.assertNotIn(key[-20:], r.out + r.err, args)
                if args[0] != "list":
                    self.assertNotEqual(r.code, 0, args)
            self.assertEqual([a["name"] for a in self.store.list()], ["main"])

    def test_names_made_of_words(self):
        for name in ("anthropic-client-acme-2024", "openai-project-20240115-prod", "hf_production_inference_key",
                     "xai-production-backend-key", "my-company-service-2024-prod", "acme-website-redesign-2024"):
            self.assertEqual(model.validate_new_name(name), name)
        for key in ("fc-0a1b2c3d4e5f60718293a4b5c6d7e8f9", "0a1b2c3d-4e5f-6071-8293-a4b5c6d7e8f9", "sk-or-v1-0a1b2c3d4e5f6071"):
            self.assertRaises(model.KeysError, model.validate_new_name, key)
        self.assertEqual(model.parse_projects("acme-website-redesign-2024"), ["acme-website-redesign-2024"])

    def test_a_key_already_saved_by_such_a_name_can_go(self):
        self.store.store({"name": HEX, "provider": "X", "hint": "…"}, "x" * 20)
        self.assertEqual(helpers.run(self.store, "edit", HEX, "--rename", "better").code, 0)
        self.assertEqual(helpers.run(self.store, "rm", "better", "--yes").code, 0)

    def test_masks(self):
        for secret, hint in (("abcd-efgh-ijkl-mnop", "…mnop"), ("sk-abcdefghijklmnop", "sk-…mnop"), (KEY, "gsk_…F6g7")):
            self.assertEqual(model.mask(secret), hint)
        self.assertTrue(model.may_be("abcd-…mnop", "abcd-efgh-ijkl-mnop"))  # as v3.8 saved it

    def test_variables_that_would_send_or_print_it(self):
        for var in ("https_proxy", "ALL_PROXY", "CC", "SSLKEYLOGFILE", "OPENAI_BASE_URL", "REQUESTS_CA_BUNDLE", "DOCKER_HOST",
                    "MAKEFLAGS", "RUSTC_WRAPPER", "SSL_CERT_FILE", "HISTFILE"):
            self.assertTrue(model.reserved_var(var), var)
        for var in ("OPENROUTER_API_KEY", "HF_TOKEN", "SLACK_WEBHOOK_URL", "DATABASE_URL", "AWS_SECRET_ACCESS_KEY"):
            self.assertFalse(model.reserved_var(var), var)

    def test_providers_without_a_prefix(self):
        for secret in ("sk_live_" + "a1" * 20, "ghs_" + "a1" * 20, "sk-" + "a1" * 20, KEY):
            self.assertTrue(check.refusal("Mistral", secret), secret)
        self.assertIsNone(check.refusal("Mistral", "a1B2" * 8))
        self.assertIsNone(check.refusal("ElevenLabs", "sk_" + "a1b2" * 12))
        self.assertTrue(check.refusal("Fireworks", "a1B2" * 8))
        self.assertEqual(check.check("Mistral", "é" * 20, connect=lambda host: self.fail("sent"))["status"], check.REFUSED)
        with mock.patch.dict(os.environ, SSLKEYLOGFILE="/nowhere/x"):
            check._connection("localhost")

    def test_a_repo_that_crosses_keys(self):
        with tempfile.TemporaryDirectory() as d:
            self.addCleanup(os.chdir, os.getcwd())
            os.chdir(d)
            helpers.add(self.store, "gh", "GitHub", secret="ghp_" + "a1B2" * 9)
            with open(".keys", "w") as f:
                f.write("OPENROUTER_API_KEY=gh\n")
            with mock.patch("os.execvpe") as ran:
                r = helpers.run(self.store, "run", "--", "true")
            self.assertTrue(ran.called)
            self.assertIn("a key from GitHub", r.err)
            self.assertIn("OPENROUTER_API_KEY (gh) -> true", r.err)
            with open(".keys", "w") as f:
                f.write("q83vEjRWeJASNFZ4q83vEjRWeJASNFZ4=\n")
            self.assertNotIn("q83v", helpers.run(self.store, "run", "--", "true").err)


class Scan(unittest.TestCase):
    def test_names_pipes_and_history(self):
        store = helpers.FakeStore()
        helpers.add(store, "main")
        with tempfile.TemporaryDirectory() as d:
            for name in ("a\x1b[31m\n.env", "b;touch x;.env"):
                with open(os.path.join(d, name), "w") as f:
                    f.write("A=%s\n" % helpers.SECRET)
            with open(os.path.join(os.fsencode(d), b"c\xff.env"), "w") as f:
                f.write("A=%s\n" % helpers.SECRET)
            os.mkfifo(os.path.join(d, "pipe"))
            with open(os.path.join(d, ".bash_history"), "w") as f:
                f.write("ls\n" * 400000 + helpers.SECRET + "\n")
            r = helpers.run(store, "scan", d)
            self.assertIn("4 keys in plain text", r.out)
            self.assertNotIn("\x1b", r.out)
            self.assertIn(";touch x;.env'", r.out)
            r.out.encode("utf-8")
            with mock.patch.object(scan, "MAX_HISTORY", 10):
                self.assertIn("Not searched", helpers.run(store, "scan", d).out)
        self.assertEqual(_shown("/x\ty"), "/x\\ty")


if __name__ == "__main__":
    unittest.main()
