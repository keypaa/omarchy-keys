"""A key is never lost, or replaced by another, without a word."""

import os
import tempfile
import unittest
from unittest import mock

import helpers
from keyslib import cmd_import, dotenv, projectfile
from keyslib.model import KeysError, mask

ONE = "sk-or-v1-" + "a1b2c3d4e5f60718" * 4
TWO = "sk-or-v1-" + "9f8e7d6c5b4a3928" * 4


class InAFolder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        self.store = helpers.FakeStore()

    def env(self, text=None, name=".env"):
        if text is None:
            with open(name, encoding="utf-8", newline="") as f:
                return f.read()
        with open(name, "w", encoding="utf-8", newline="") as f:
            f.write(text)

    def keys(self, *args, code=0, **kw):
        r = helpers.run(self.store, *args, **kw)
        self.assertEqual(r.code, code, r.out + r.err)
        for secret in (ONE, TWO):
            self.assertNotIn(secret[-20:], r.out + r.err)
        return r


class Import(InAFolder):
    def test_a_key_repair_brought_back_can_be_checked(self):
        from keyslib import check
        self.store.store({"name": "recovered-1", "provider": "OpenRouter"}, ONE)
        with mock.patch.object(check, "check", return_value={"status": check.OK, "detail": ""}):
            self.assertNotIn("meanwhile", self.keys("check").out)

    def test_a_variable_set_twice(self):
        for second in ('"%s$x"' % TWO, TWO, ""):
            text = "OPENROUTER_API_KEY=%s\nOPENROUTER_API_KEY=%s\n" % (ONE, second)
            self.env(text)
            self.assertIn("more than once", self.keys("import", "--yes", "--move", code=1).err)
            self.assertEqual(self.env(), text)
            self.assertFalse(os.path.exists(".keys"))
        self.env("OPENROUTER_API_KEY=%s\nOPENROUTER_API_KEY=%s\nA=b\n" % (ONE, ONE))  # the same: no doubt
        self.keys("import", "--yes", "--move")
        self.assertEqual(self.env(), "A=b\n")

    def test_the_file_changed_while_it_asked(self):
        self.env("OPENROUTER_API_KEY=%s\n" % ONE)
        real = cmd_import.name_new

        def later(*args):
            with open(".env", "a") as f:
                f.write("NEW=1\n")
            return real(*args)
        with mock.patch.object(cmd_import, "name_new", later):
            self.assertIn("changed meanwhile", self.keys("import", "--yes", "--move", code=1).err)
        self.assertEqual(self.env(), "OPENROUTER_API_KEY=%s\nNEW=1\n" % ONE)
        self.assertFalse(os.path.exists(".keys"))

    def test_what_it_writes_in_dot_keys_is_read_back(self):
        self.env("XAI_API_KEY=xai-%s\nOTHER_API_KEY=xai-%s\n" % ("A1b2" * 20, "C3d4" * 20))
        self.keys("import", "--yes", "--move")
        self.assertEqual([n for _, n in projectfile.load(os.path.abspath(".keys"))], ["xai", "xai-2"])
        self.keys("run", "--dry-run", "--", "true")
        # A name keys would refuse to read: nothing is touched.
        self.env("OPENROUTER_API_KEY=%s\n" % ONE)
        os.unlink(".keys")
        with mock.patch("keyslib.detect.suggest_name", return_value="sk-or-v1-0123456789"):
            self.assertIn("looks like a secret", self.keys("import", "--yes", "--move", code=1).err)
        self.assertTrue(os.path.exists(".env"))
        self.assertFalse(os.path.exists(".keys"))

    def test_multi_line_values_are_left_whole(self):
        text = 'CERT="-----BEGIN KEY-----\nq83vEjRWeJASNFZ4q83vEjRWeJASNFZ4=\nOPENROUTER_API_KEY=inside\n-----END KEY-----"\n'
        self.env(text + "GROQ_API_KEY=gsk_%s\n" % ("a1B2" * 12))
        r = self.keys("import", "--yes", "--move")
        self.assertNotIn("q83v", r.out + r.err)
        self.assertEqual(self.env(), text)

    def test_a_mark_at_the_start(self):
        self.env("\ufeffOPENROUTER_API_KEY=%s\n" % ONE)
        self.assertIn("Saved openrouter", self.keys("import", "--yes").out)


class Env(InAFolder):
    def setUp(self):
        super().setUp()
        helpers.add(self.store, "main", secret=ONE)
        self.args = ("env", "--key", "main")

    def test_a_key_that_isnt_saved(self):
        text = "OPENROUTER_API_KEY=%s\n" % TWO
        self.env(text)
        for extra in ((), ("--remove",)):
            r = self.keys(*self.args, *extra, code=1)
            self.assertIn(mask(TWO), r.err)
            self.assertIn("keys import", r.err)
            self.assertEqual(self.env(), text)
        self.keys(*self.args, "--replace")
        self.assertIn(ONE, self.env())
        self.keys(*self.args, "--remove")  # saved: no question

    def test_a_rotated_key_is_asked_about(self):
        self.keys(*self.args)
        self.keys("add", "main", "--force", stdin=TWO + "\n")
        # It can't tell the old one from a key pasted over it, so it asks.
        self.assertIn("isn't a key you've saved", self.keys(*self.args, code=1).err)
        self.keys(*self.args, "--replace")
        self.assertIn(TWO, self.env())
        self.assertNotIn(ONE, self.env())

    def test_placeholders_are_just_replaced(self):
        self.env("OPENROUTER_API_KEY=your-key\nB=1\n")
        self.keys(*self.args)
        self.assertEqual(self.env(), "OPENROUTER_API_KEY=%s\nB=1\n" % ONE)

    def test_a_link(self):
        self.env("OPENROUTER_API_KEY=%s\n" % ONE, "shared")
        os.symlink("shared", ".env")
        for extra in ((), ("--remove",)):
            self.assertIn("-o shared", self.keys(*self.args, *extra, code=1).err)
        self.assertTrue(os.path.islink(".env"))

    def test_values_over_several_lines(self):
        for text in ('OPENROUTER_API_KEY="one\ntwo"\n', 'A="x\nOPENROUTER_API_KEY=y\nz"\n', "OPENROUTER_API_KEY='open\n"):
            self.env(text)
            for extra in ((), ("--remove",), ("--replace",)):
                self.assertIn("several lines", self.keys(*self.args, *extra, code=1).err)
                self.assertEqual(self.env(), text)
        self.env('A="x\ny\u2028z\x0c"\n')
        self.keys(*self.args)
        self.assertTrue(self.env().startswith('A="x\ny\u2028z\x0c"\n'))

    def test_errors_are_said(self):
        with open(".env", "wb") as f:
            f.write(b"A=\xff\n")
        self.assertIn("isn't a text file", self.keys(*self.args, code=1).err)
        os.mkdir("shut", 0o500)
        self.assertIn("can't write in", self.keys(*self.args, "-o", "shut/.env", code=1).err)


class Rest(InAFolder):
    def test_more_than_one_line(self):
        self.assertIn("more than one line", self.keys("add", "x", "--provider", "Y", stdin="a" * 76 + "\n" + "b" * 40, code=1).err)
        self.assertEqual(self.store.list(), [])

    def test_replaced_while_the_provider_answers(self):
        from keyslib import check
        helpers.add(self.store, "main", secret=ONE)

        def answer(*args, **kw):
            attrs = self.store.get("main")
            self.store.replace("main", dict(attrs, hint=mask(TWO)), TWO)
            return {"status": check.INVALID, "detail": "refused", "expires": "2001-01-01"}
        with mock.patch.object(check, "check", answer):
            self.assertIn("changed meanwhile", self.keys("check").out)
        self.assertNotIn("main", check.load_results())
        self.assertFalse(self.store.get("main").get("expires"))

    def test_edited_meanwhile(self):
        helpers.add(self.store, "main", secret=ONE)
        real = self.store.list

        def listed():
            out = real()
            self.store.items["main"] = (dict(out[0], hint=mask(TWO)), TWO)
            return out
        with mock.patch.object(self.store, "list", listed):
            self.assertIn("changed meanwhile", self.keys("edit", "main", "--rename", "b", code=1).err)

    def test_names_that_start_like_a_key(self):
        for name in ("xai-2", "hf_main", "fc-work", "pa-1"):
            self.assertFalse(projectfile.looks_like_secret(name), name)
        for value in (ONE, "hf_abcdefghijklmnopqrstuvwxyz", "gsk_a1b2c3d4e5f6"):
            self.assertTrue(projectfile.looks_like_secret(value), value)

    def test_line_ends_stay_the_readers(self):
        self.assertEqual(dotenv.split("a\r\nb\n\nc"), ["a", "b", "", "c"])
        self.assertEqual(dotenv.split(""), [])
        with self.assertRaises(KeysError):
            dotenv.merge('A="x', {"A": "1"}, "#")


if __name__ == "__main__":
    unittest.main()
