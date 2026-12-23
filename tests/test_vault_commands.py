"""keys with a vault: the key in the kernel, every command, and the move out
of a real GNOME Keyring. Fake keys, folders of the tests' own."""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from helpers import SECRET, run

import test_keyring_integration as integration
from test_vault import SODIUM

from keyslib import cli, cmd_vault, model, newpassword, nudge, session, vault, vaultstore, window
from keyslib.vaultstore import VaultStore

FAKE, FAKE_2, PASSWORD = integration.FAKE, integration.FAKE_2, integration.PASSWORD
CODE = "0" * 26


def kernel():
    try:
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmp}):
            path = os.path.join(tmp, "vault")
            session.save(path, bytes(32))
            session.forget(path)
        return True
    except model.KeysError:
        if os.environ.get("KEYS_INTEGRATION") == "1":
            raise
        return False


READY = SODIUM and kernel()


@unittest.skipUnless(READY, "needs libsodium and the kernel's keyrings")
class VaultStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="keys-vs-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = {"XDG_RUNTIME_DIR": os.path.join(self.tmp, "run"), "XDG_DATA_HOME": self.tmp,
               "XDG_CONFIG_HOME": self.tmp, "XDG_STATE_HOME": self.tmp}
        os.mkdir(env["XDG_RUNTIME_DIR"])
        for patch in (mock.patch.dict(os.environ, env), mock.patch.object(session, "TIMEOUT", 120),
                      mock.patch.object(window, "ask", self.window)):
            patch.start()
            self.addCleanup(patch.stop)
        self.path = vault.default_path()
        self.answers, self.asked = [], []
        self.key = vault.create(self.path, PASSWORD, CODE, ops=1, mem=8192)
        session.save(self.path, self.key)
        self.addCleanup(session.forget, self.path)
        self.store = VaultStore(prompt=False)

    def window(self, mode):
        self.asked.append(mode)
        return self.answers.pop(0)() if self.answers else False

    def test_the_two_halves(self):
        self.assertEqual(session.load(self.path), self.key)
        name, file = session._names(self.path)
        with open(file, "rb") as f:
            half = f.read()
        self.assertEqual(os.stat(file).st_mode & 0o777, 0o600)
        self.assertNotEqual(half, self.key)
        self.assertIsNone(session.load(self.path + "-another"))
        os.unlink(file)  # what logging out does
        self.assertIsNone(session.load(self.path))
        session.save(self.path, self.key)
        os.truncate(file, 5)
        self.assertIsNone(session.load(self.path))
        session.save(self.path, self.key)
        session.forget(self.path)
        session.forget(self.path)
        with open(file, "wb") as f:  # the kernel's half is gone too
            f.write(half)
        self.assertIsNone(session.load(self.path))
        os.unlink(file)
        with mock.patch.dict(os.environ):
            del os.environ["XDG_RUNTIME_DIR"]
            self.assertIsNone(session.load(self.path))
            with self.assertRaisesRegex(model.KeysError, "desktop session"):
                session.save(self.path, self.key)

    def ok(self, *argv, stdin=""):
        r = run(self.store, *argv, stdin=stdin)
        self.assertEqual(r.code, 0, r.err)
        self.assertNotIn(SECRET[9:-4], r.out + r.err)
        return r

    def test_every_command(self):
        self.assertIn("No keys yet", self.ok("list").out)
        self.ok("add", "main", "--provider", "OpenRouter", "--project", "demo", stdin=SECRET + "\n")
        self.ok("edit", "main", "--rename", "first", "--expires", "2099-01-01", "--add-project", "x")
        self.ok("add", "first", "--force", stdin=SECRET + "9\n")
        self.assertEqual(self.store.secret("first"), SECRET + "9")
        listed, = json.loads(self.ok("list", "--json").out)
        self.assertEqual((listed["name"], listed["projects"], listed["expires"]), ("first", ["demo", "x"], ""))
        with mock.patch("os.execvpe") as became:
            self.ok("run", "demo", "--", "true")
        self.assertEqual(became.call_args[0][2]["OPENROUTER_API_KEY"], SECRET + "9")
        self.assertIn("OPENROUTER_API_KEY", self.ok("vars").out)
        self.assertIn("demo", self.ok("projects").out)
        self.ok("rm", "first", "--yes")
        self.assertFalse(self.store.remove("first"))
        self.assertEqual(self.store.list(), [])

    def test_locked(self):
        self.ok("add", "main", "--provider", "OpenRouter", stdin=SECRET + "\n")
        self.ok("lock")
        self.assertTrue(self.store.locked())
        for argv in (["list"], ["copy", "main"], ["rm", "main", "--yes"], ["edit", "main", "--rename", "x"]):
            r = run(self.store, *argv)
            self.assertEqual(r.code, 1)
            self.assertRegex(r.err, r"(?m)^keys: the keyring is locked\b")  # what the panel looks for
        self.assertEqual(self.asked, [])
        self.answers = [lambda: False]
        self.assertEqual(run(self.store, "unlock").code, 1)
        self.answers = [lambda: self.store.open_with(PASSWORD)]
        self.assertIn("1 key", self.ok("unlock").out)
        self.assertEqual(self.asked, ["unlock", "unlock"])

    def test_the_password_is_checked_even_when_open(self):
        self.assertFalse(self.store.open_with("wrong"))
        self.assertFalse(self.store.locked())
        self.assertTrue(self.store.open_with(PASSWORD))

    def test_a_password_changed_elsewhere(self):
        self.ok("add", "main", "--provider", "OpenRouter", stdin=SECRET + "\n")
        elsewhere = vault.Vault(self.path, self.key)
        elsewhere.set_password("new", "1" * 26, ops=1, mem=8192)
        self.assertIn("the keyring is locked", run(self.store, "list").err)
        self.assertTrue(self.store.open_with("new"))
        self.assertEqual(self.store.secret("main"), SECRET)

    def test_a_missing_vault_isnt_an_empty_one(self):
        self.ok("add", "main", "--provider", "OpenRouter", stdin=SECRET + "\n")
        os.unlink(self.path)
        r = run(self.store, "list")
        self.assertEqual((r.code, "keys repair" in r.err), (1, True), r.err)
        self.lock_and_ask_nothing()

    def lock_and_ask_nothing(self):
        self.store.lock()
        self.store.prompt = True
        self.assertIn("keys repair", run(self.store, "list").err)
        self.assertEqual(self.asked, [])

    def test_the_kernel_forgets_it(self):
        session.save(self.path, self.key, 1)
        self.assertEqual(session.load(self.path), self.key)
        self.assertEqual(session.locks_in(self.path, 1), 1)
        time.sleep(2.2)
        self.assertIsNone(session.load(self.path))
        self.assertIsNone(session.locks_in(self.path, 1))
        session.used(self.path, 60)  # too late
        self.assertIn("the keyring is locked", run(self.store, "list").err)
        self.assertTrue(self.store.open_with(PASSWORD))  # over what's left of it
        self.assertEqual(session.load(self.path), self.key)

    def expires(self):
        """What the kernel itself says, in /proc/keys."""
        name = session._names(self.path)[0].decode()
        with open("/proc/keys") as f:
            return next(line.split()[3] for line in f if name in line and line.split()[3] != "expd")

    def test_using_a_key_starts_the_time_again(self):
        self.ok("lock", "--after", "2d")
        file = session._names(self.path)[1]

        def age():
            os.utime(file, (time.time() - 3600,) * 2)
        self.ok("add", "main", "--provider", "OpenRouter", stdin=SECRET + "\n")
        age()
        self.ok("list")  # what the panel does by itself: not a use
        self.ok("vars")
        self.ok("doctor")
        self.assertLess(session.locks_in(self.path, 7200), 3601)
        for argv, typed in ((["edit", "main", "--add-project", "x"], ""), (["add", "main", "--force"], SECRET + "\n"),
                            (["run", "x", "--", "true"], "")):
            age()
            with mock.patch("os.execvpe"):
                self.ok(*argv, stdin=typed)
            self.assertGreater(session.locks_in(self.path, 7200), 7190, argv)

    def test_after_a_time_you_choose(self):
        self.assertIn("4 hours", self.ok("lock", "--after", "4h").out)
        self.assertRegex(self.expires(), "^(3h|4h)$")
        self.assertIn("1 minute.", self.ok("lock", "--after", "1m").out)
        self.assertRegex(self.expires(), "^(1m|[0-9]+s)$")
        self.assertFalse(self.store.locked())
        self.ok("lock", "--after", "never")
        self.assertEqual(self.expires(), "perm")
        self.assertIsNone(session.locks_in(self.path, 0))
        with mock.patch("sys.stdout", io.StringIO()) as out:
            cli.main(["_installed"])
        self.assertIsNone(json.loads(out.getvalue())["locksIn"])
        for bad in ("0m", "5", "-1h", "31d", "9999h", "4 h", "", "٣h"):
            if bad:
                self.assertIn("--after takes", run(self.store, "lock", "--after=" + bad).err, bad)
        self.ok("lock", "--after", "30m", "--with-screen", "off")
        with mock.patch("sys.stdout", io.StringIO()) as out:
            cli.main(["_installed"])
        self.assertTrue(1700 < json.loads(out.getvalue())["locksIn"] <= 1800)
        with mock.patch.object(cmd_vault, "uses_vault", return_value=False):
            self.assertIn("can't lock by itself", run(self.store, "lock", "--after", "1h").err)

    def test_a_shorter_time_than_the_kernel_was_told(self):
        """The setting changed by hand, or a key kept by an older keys."""
        session.save(self.path, self.key, 0)
        os.utime(session._names(self.path)[1], (time.time() - 3600,) * 2)
        self.assertIsNone(session.locks_in(self.path, 1800))
        self.assertIsNone(session.load(self.path))

    def test_a_setting_that_makes_no_sense(self):
        for value in ("4h", True, -1, 1.5, 10 ** 9, None):
            with mock.patch.object(vaultstore.remind, "_load", return_value={"lockAfter": value}):
                self.assertEqual(vaultstore.lock_after(), session.TIMEOUT)

    def test_with_the_screen(self):
        self.ok("_screen")
        self.assertFalse(self.store.locked())
        self.ok("lock", "--with-screen", "on")
        self.assertFalse(self.store.locked())
        self.ok("_screen")
        self.assertTrue(self.store.locked())
        self.store.open_with(PASSWORD)
        self.ok("lock", "--with-screen", "off")
        self.ok("_screen")
        self.assertFalse(self.store.locked())

    def test_with_the_screen_only_if_it_can(self):
        store = mock.Mock(has_encrypted=lambda: False)
        self.assertIn("keys encrypt", run(store, "lock", "--with-screen", "on").err)
        self.assertFalse(cmd_vault.lock_with_screen())
        with mock.patch.object(cmd_vault.omarchy, "request", return_value=None):
            self.assertIn("isn't answering", self.ok("lock", "--with-screen", "on").err)
        with mock.patch.object(cmd_vault.omarchy, "request", return_value=""):
            self.assertEqual(self.ok("lock", "--with-screen", "on").err, "")

    def test_two_adds_at_once(self):
        """Both saw the name free; the second mustn't win silently."""
        first = VaultStore(prompt=False)
        with mock.patch.object(self.store, "list", return_value=[]):
            first.store({"name": "x"}, "one")
            r = run(self.store, "add", "x", "--provider", "OpenRouter", stdin=SECRET + "\n")
        self.assertEqual((r.code, "already a key" in r.err), (1, True), r.err)
        self.assertEqual(first.secret("x"), "one")

    def test_unlocks_at_once(self):
        """Four processes saving, two locking: never half of one and half of another."""
        code = ("import os, sys; sys.path.insert(0, %r)\nfrom keyslib import session\nsession.TIMEOUT = 60\n"
                "for i in range(150):\n if sys.argv[1] == 'lock': session.forget(%r)\n"
                " else: session.save(%r, sys.argv[1].encode() * 32)\n"
                " assert session.load(%r) in (None, b'a' * 32, b'b' * 32)"
                % (str(integration.ROOT), self.path, self.path, self.path))
        running = [subprocess.Popen([sys.executable, "-c", code, who], stderr=subprocess.PIPE, text=True)
                   for who in ("a", "b", "a", "b", "lock", "lock")]
        for p in running:
            self.assertEqual((p.communicate(timeout=60)[1], p.returncode), ("", 0))

    def test_not_made_if_it_couldnt_be_opened(self):
        session.check(self.path)
        with mock.patch.object(session, "_save", side_effect=model.KeysError("no keyutils")), \
                self.assertRaises(model.KeysError):
            session.check(self.path)
        self.assertEqual(session.load(self.path), self.key)  # the one in use isn't touched

    def test_the_code_is_only_for_a_person(self):
        for argv in (["password"], ["password", "--forgot"], ["repair"]):
            r = run(self.store, *argv)
            self.assertEqual((r.code, "yourself, in a terminal" in r.err), (1, True), r.err)
        tty = mock.Mock(isatty=lambda: True)
        with mock.patch("sys.stdin", tty), mock.patch("sys.stdout", tty):
            cmd_vault._need_person()
            for name in nudge.AGENTS:
                with mock.patch.dict(os.environ, {name: "1"}), self.assertRaises(model.KeysError):
                    cmd_vault._need_person()

    def test_the_password_handed_over(self):
        with self.assertRaisesRegex(model.KeysError, "is gone"):
            newpassword.deliver("x")

        def window():
            with self.assertRaisesRegex(model.KeysError, "finish that one"):
                newpassword.ask()
            t = threading.Thread(target=newpassword.deliver, args=("pässword of mine",))
            t.start()
            t.join()
            return True
        self.answers = [window]
        self.assertEqual(newpassword.ask(), "pässword of mine")
        self.answers = [lambda: False]
        self.assertIsNone(newpassword.ask())
        self.assertFalse(os.path.exists(newpassword._path()))


class MoveTest(integration.Sandbox):
    """keys encrypt --vault with a real daemon, in a real terminal."""

    def setUp(self):
        if not READY:
            self.skipTest("needs libsodium and the kernel's keyrings")
        super().setUp()
        self.vault = os.path.join(self.home, ".local", "share", "keys", "vault")

    @staticmethod
    def first_five(shown):
        return re.findall(r"    (\w{5})-", shown)[-1]

    def choose(self, password=PASSWORD):
        return (("first five characters: ", self.first_five), ("New password", password), ("Again", password))

    def move(self, *argv):
        self.addCleanup(self.keys, "lock")
        shown = self.talk(["encrypt", "--vault", *argv], ("Go ahead?", "y"), *self.choose())
        self.assertNotIn(PASSWORD, shown)
        # Shown on the alternate screen, and wiped before leaving it.
        self.assertRegex(shown, r"(?s)\x1b\[\?1049h.*%s.*\x1b\[2J\x1b\[\?1049l" % self.first_five(shown))
        return re.search(r"((\w{5}-){5}\w)", shown)[1]

    def assert_in_vault(self):
        self.assertEqual(sorted(json.loads(self.keys("list", "--json").stdout), key=lambda k: k["name"]),
                         sorted(self.before, key=lambda k: k["name"]))
        self.sees("main", FAKE)
        self.keys("run", "--key", "judge", "--", "sh", "-c", 'test "$JUDGE_API_KEY" = "%s"' % FAKE_2)
        with open(self.vault, "rb") as f:
            data = f.read()
        for text in (FAKE, FAKE_2, "judge", "demo"):
            self.assertNotIn(text.encode(), data)

    def test_from_the_default_keyring(self):
        self.two_keys()
        dry = self.keys("encrypt", "--vault", "--dry-run").stdout
        self.assertIn("2 keys to move", dry)
        self.assertIn("yourself, in a terminal", self.keys("encrypt", "--vault", "--yes", code=1).stderr)
        self.assert_untouched()
        cancelled = self.talk(["encrypt", "--vault"], ("Go ahead?", "y"), self.choose()[0], ("New password", ""), code=1)
        self.assertIn("Cancelled", cancelled)
        self.assertFalse(os.path.exists(self.vault))
        self.assert_untouched()

        code = self.move()
        self.assert_in_vault()
        disk = self.on_disk()
        self.assertNotIn(FAKE.encode(), disk)
        self.assertIn(b"other-app-password", disk)
        self.assertIn("already in the vault", self.keys("encrypt").stdout)
        self.assertIn("2 keys", self.keys("doctor", code=self.doctor_code()).stdout)
        flags = json.loads(self.keys("_installed").stdout)
        self.assertEqual((flags["plaintext"], flags["lockable"], flags["vault"]), (False, True, True))

        # From here on GNOME Keyring isn't needed at all.
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + os.path.join(self.tmp, "nothing")
        self.keys("lock")
        self.assertIn("the keyring is locked", self.keys("list", code=1).stderr)
        self.talk(["unlock"], ("Password", "wrong"), ("Password", PASSWORD))
        self.assert_in_vault()
        self.talk(["password"], ("Current password", PASSWORD), *self.choose("a second one, longer"))
        self.keys("lock")
        self.assertEqual(self.keys("_unlock", stdin=PASSWORD, code=2).stdout, "")
        self.assertIn("wrong recovery code", self.talk(["password", "--forgot"], ("Recovery code", code), code=1))
        self.keys("_unlock", stdin="a second one, longer")
        self.assert_in_vault()

    def test_the_recovery_code(self):
        self.two_keys()
        code = self.move()
        self.keys("lock")
        self.talk(["password", "--forgot"], ("Recovery code", code.lower()), *self.choose("remembered at last"))
        self.keys("lock")
        self.keys("_unlock", stdin="remembered at last")
        self.assert_in_vault()

    def test_kept_then_finished(self):
        self.two_keys()
        self.move("--keep")
        self.assertIn(FAKE.encode(), self.on_disk())
        self.assert_in_vault()
        # Meanwhile: one replaced, one removed.
        self.keys("add", "main", "--force", stdin=FAKE_2 + "\n")
        self.keys("rm", "judge", "--yes")
        shown = self.keys("encrypt", "--vault", "--yes", code=1)
        self.assertIn("still holds: main", shown.stderr)
        self.assertIn(FAKE.encode(), self.on_disk())
        self.sees("main", FAKE_2)
        self.keys("run", "--key", "judge", "--", "sh", "-c", 'test "$JUDGE_API_KEY" = "%s"' % FAKE_2)
        self.talk(["encrypt"], ("Go ahead?", "y"), ("Also remove", "y"))
        self.assertNotIn(b"dev.keypaa.keys", self.on_disk())
        self.sees("main", FAKE_2)

    def test_changed_during_the_move(self):
        """While the user writes the code down, other programs go on."""
        self.two_keys()
        self.addCleanup(self.keys, "lock")

        def meanwhile(shown):
            self.keys("add", "late", "--provider", "OpenRouter", stdin=FAKE + "\n")
            self.keys("edit", "main", "--expires", "2098-02-02")
            return self.first_five(shown)
        self.talk(["encrypt", "--vault"], ("Go ahead?", "y"), ("first five characters: ", meanwhile),
                  *self.choose()[1:])
        listed = {k["name"]: k["expires"] for k in json.loads(self.keys("list", "--json").stdout)}
        self.assertEqual(listed, {"main": "2098-02-02", "judge": "", "late": ""})
        self.assertNotIn(b"dev.keypaa.keys", self.on_disk())

    def test_a_command_that_started_before_the_move(self):
        self.two_keys()
        self.move("--keep")
        before = self.on_disk()
        self.python("s = KeyringStore(prompt=False)\nfrom keyslib.model import KeysError\n"
                    "for use in (lambda: s.store({'name': 'x'}, 'x'), lambda: s.remove('main'),\n"
                    "            lambda: s.update('main', {'name': 'y'}), lambda: s.replace('main', {'name': 'main'}, 'x')):\n"
                    "    try: use()\n    except KeysError as e: assert 'moved to a vault' in str(e), e\n"
                    "    else: raise SystemExit('it went through')")
        self.assertEqual(self.on_disk(), before)

    def test_added_to_the_vault_while_finishing(self):
        self.two_keys()
        self.move("--keep")
        self.keys("rm", "judge", "--yes")

        def meanwhile(shown):
            self.keys("add", "judge", "--provider", "OpenRouter", "--var", "JUDGE_API_KEY", stdin=FAKE + "\n")
            return "y"
        shown = self.talk(["encrypt", "--vault"], ("Go ahead?", meanwhile), code=1)
        self.assertIn("still holds: judge", shown)
        self.keys("run", "--key", "judge", "--", "sh", "-c", 'test "$JUDGE_API_KEY" = "%s"' % FAKE)
        self.assertIn(FAKE_2.encode(), self.on_disk())  # and the older one isn't lost either

    def test_repair_takes_lost_values_from_the_backup(self):
        self.two_keys()
        self.move()
        self.assertTrue(os.path.exists(self.vault + ".bak"))  # there's one from the start
        self.keys("add", "new", "--provider", "OpenRouter", stdin=FAKE + "\n")
        with open(self.vault) as f:
            doc = json.load(f)
        with open(self.vault + ".bak") as f:
            old = [k for k in json.load(f)["secrets"]]
        for k in old:
            doc["secrets"].pop(k)  # both of the first keys
        with open(self.vault, "w") as f:
            json.dump(doc, f)
        shown = self.talk(["repair"], ("Password", PASSWORD), ("Go back", "n"),
                          ("Mend it?", "y"), *self.choose("mended with new thread"))
        self.assertIn("doesn't have: new", shown)
        self.assertIn("From the last version", shown)
        self.before.append(next(k for k in json.loads(self.keys("list", "--json").stdout) if k["name"] == "new"))
        self.assert_in_vault()

    def test_from_the_encrypted_keyring(self):
        self.two_keys()
        with self.password_window(PASSWORD):
            self.keys("encrypt", "--yes")
        self.move()
        self.assert_in_vault()
        self.keys("lock")
        self.keys("_unlock", stdin=PASSWORD)
        self.assert_in_vault()

    def test_repair(self):
        self.two_keys()
        self.move()
        self.keys("add", "third", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.assertIn("Nothing is wrong", self.talk(["repair"], ("Password", PASSWORD)))
        with open(self.vault, "r+b") as f:
            f.truncate(300)
        self.assertIn("keys repair", self.keys("list", code=1).stderr)
        self.assertIn("damaged", self.keys("doctor", code=1).stdout)
        self.assertIn("2 keys", self.talk(["repair"], ("Password", PASSWORD), ("Go back", "y")))
        self.assert_in_vault()
        self.assertTrue(os.path.exists(self.vault + ".damaged-1"))
        # One value lost, and no backup: mended without it.
        with open(self.vault) as f:
            doc = json.load(f)
        doc["secrets"].popitem()
        with open(self.vault, "w") as f:
            json.dump(doc, f)
        os.unlink(self.vault + ".bak")
        self.assertIn("lost", self.keys("doctor", code=1).stdout)
        shown = self.talk(["repair"], ("Password", PASSWORD), ("Mend it?", "y"), *self.choose("mended with new thread"))
        self.assertIn("damaged-1", shown)
        self.assertEqual(len(json.loads(self.keys("list", "--json").stdout)), 1)
        self.keys("add", "again", "--provider", "OpenRouter", stdin=FAKE + "\n")

    def test_locking_gnomes_keyring(self):
        self.two_keys()
        self.assertIn("keys encrypt", self.keys("lock", code=1).stderr)
        with self.password_window(PASSWORD):
            self.keys("encrypt", "--yes")
        self.keys("lock")
        self.assertIn("the keyring is locked", self.keys("list", code=1).stderr)
        self.assertIn("Seahorse", self.keys("password", code=1).stderr)
        self.keys("_unlock", stdin=PASSWORD)
        self.assert_moved()


if __name__ == "__main__":
    unittest.main()
