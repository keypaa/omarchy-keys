"""Spotting a keyring stored unencrypted, from its file alone."""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import ROOT, FakeStore, add, run

from keyslib import atrest, doctor

FAKE = "sk-or-v1-" + "CANARYcanary0123456789zyxw"
PLAIN = """[keyring]
display-name=Default keyring
ctime=1
mtime=0
lock-on-idle=false
lock-after=false
"""
ITEM = """
[2]
item-type=0
display-name=API key: a (OpenRouter)
secret=%s

[2:attribute5]
name=xdg:schema
type=string
value=dev.keypaa.keys
""" % FAKE
ENCRYPTED = b"GnomeKeyring\n\r\0\n" + bytes(range(200))


class AtRestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="keys-atrest-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dir = os.path.join(self.tmp, "data", "keyrings")
        os.makedirs(self.dir)
        env = mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.join(self.tmp, "data"),
                                           "XDG_STATE_HOME": os.path.join(self.tmp, "state")})
        env.start()
        self.addCleanup(env.stop)

    def keyring(self, name, content):
        path = os.path.join(self.dir, name + ".keyring")
        with open(path, "wb") as f:
            f.write(content if isinstance(content, bytes) else content.encode())
        return path

    def default(self, name):
        with open(os.path.join(self.dir, "default"), "w") as f:
            f.write(name + "\n")

    def omarchy(self, items=""):
        """What Omarchy's install/user/default-keyring.sh leaves."""
        self.default("Default_keyring")
        return self.keyring("Default_keyring", PLAIN + items)

    # -- detection

    def test_omarchys_default_keyring_is_plain(self):
        path = self.omarchy()
        self.assertEqual(atrest.plain_files(), [(path, 0)])

    def test_counts_keys_in_it(self):
        path = self.omarchy(ITEM + ITEM.replace("[2", "[3"))
        self.assertEqual(atrest.plain_files(), [(path, 2)])

    def test_encrypted_is_fine(self):
        self.default("login")
        self.keyring("login", ENCRYPTED)
        self.assertEqual(atrest.plain_files(), [])
        self.assertEqual(atrest.warning(), "")

    def test_keys_left_in_an_old_plain_keyring_still_count(self):
        self.default("login")
        self.keyring("login", ENCRYPTED)
        old = self.keyring("Default_keyring", PLAIN + ITEM)
        self.keyring("other_app", PLAIN)  # no keys of ours, not the default
        self.assertEqual(atrest.plain_files(), [(old, 1)])

    def test_no_keyring_folder_or_odd_files(self):
        self.keyring("login", b"something else")
        self.assertEqual(atrest.plain_files(), [])
        shutil.rmtree(self.dir)
        self.assertEqual(atrest.plain_files(), [])

    def test_default_falls_back_to_login_and_stays_in_the_folder(self):
        self.assertEqual(atrest.default_file(), os.path.join(self.dir, "login.keyring"))
        self.default("../../etc/passwd")
        self.assertEqual(atrest.default_file(), os.path.join(self.dir, "login.keyring"))

    # -- warnings, none of which show what the file holds

    def test_doctor_warns_without_values(self):
        self.omarchy(ITEM)
        found = list(doctor.check_encryption())
        self.assertEqual([f.status for f in found], [doctor.WARN])
        self.assertIn("1 key now", found[0].message)
        self.assertIn("Don't edit or delete", found[0].fix)
        r = run(FakeStore(), "doctor")
        self.assertIn("stores it unencrypted", r.out)
        self.assertNotIn("CANARY", r.out + r.err)

    def test_doctor_says_encrypted(self):
        self.default("login")
        self.keyring("login", ENCRYPTED)
        self.assertEqual([(f.status, f.message) for f in doctor.check_encryption()],
                         [(doctor.OK, "encrypted on disk with its password")])

    def test_hidden_helpers(self):
        self.omarchy(ITEM)
        self.assertIn("no password", run(FakeStore(), "_atrest").out)
        out = run(FakeStore(), "_installed").out
        self.assertIs(json.loads(out)["plaintext"], True)
        self.default("login")
        self.keyring("login", ENCRYPTED)
        os.unlink(os.path.join(self.dir, "Default_keyring.keyring"))
        self.assertEqual(run(FakeStore(), "_atrest").out, "")
        self.assertIs(json.loads(run(FakeStore(), "_installed").out)["plaintext"], False)

    def test_add_warns_and_saves_when_not_a_terminal(self):
        self.omarchy()
        store = FakeStore()
        r = add(store, "a")
        self.assertIn("no password", r.err)
        self.assertIn("a", store.items)

    def test_add_from_the_panel_leaves_the_warning_to_it(self):
        self.omarchy()
        with mock.patch("keyslib.sysclip.read", return_value=FAKE), \
                mock.patch("keyslib.sysclip.scrub", return_value=(0, None)):
            r = run(FakeStore(), "add", "-c", "--expect-hint", "sk-…zyxw")
        self.assertEqual((r.code, r.err), (0, ""))

    def ask(self, answer):
        with mock.patch("sys.stdin") as stdin, mock.patch("sys.stderr") as stderr, \
                mock.patch("sys.stdout"), mock.patch("builtins.input", side_effect=[answer]) as asked:
            stdin.isatty.return_value = stderr.isatty.return_value = True
            return atrest.warn_before_saving(), asked.call_count

    def test_terminal_is_asked_once(self):
        self.omarchy()
        self.assertEqual(self.ask(""), (False, 1))
        self.assertEqual(self.ask("n"), (False, 1))
        self.assertEqual(self.ask("y"), (True, 1))
        self.assertEqual(self.ask("unused"), (True, 0))

    def test_no_means_the_key_is_never_read(self):
        self.omarchy()
        store = FakeStore()
        with mock.patch.object(atrest, "warn_before_saving", return_value=False), \
                mock.patch("keyslib.cmd_keys.read_secret") as read:
            self.assertEqual(run(store, "add", "a", "--provider", "OpenRouter").code, 1)
        read.assert_not_called()
        self.assertEqual(store.items, {})

    def test_import_warns_too(self):
        self.omarchy()
        env = os.path.join(self.tmp, ".env")
        with open(env, "w") as f:
            f.write("OPENROUTER_API_KEY=%s\n" % FAKE)
        store = FakeStore()
        r = run(store, "import", env, "--yes")
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("no password", r.err)
        self.assertNotIn("CANARY", r.out + r.err)
        self.assertEqual(len(store.items), 1)

    def test_docs_have_the_section_the_warning_links_to(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            self.assertIn("\n## Is your keyring encrypted?\n", f.read())


if __name__ == "__main__":
    unittest.main()
