"""keys with a vault: the key in the kernel, every command, and the move out
of a real GNOME Keyring. Fake keys, folders of the tests' own."""

import datetime as dt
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

from keyslib import cli, cmd_backup, cmd_vault, doctor, model, newpassword, nudge, remind, session, vault, vaultstore, window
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

    def put_back(self, data):
        with open(self.path, "wb") as f:
            f.write(data)

    def test_an_older_vault_put_back(self):
        with open(self.path, "rb") as f:
            oldest = f.read()
        self.store.store({"name": "main"}, SECRET)
        with open(self.path, "rb") as f:
            old = f.read()
        self.store.replace("main", {"name": "main"}, "a new value")
        for data in (oldest, old):
            self.put_back(data)
            for argv in (["list"], ["rm", "-y", "main"], ["run", "--key", "main", "--", "true"]):
                r = run(self.store, *argv)
                self.assertEqual((r.code, "older copy" in r.err, "keys repair" in r.err), (1, True, True), r.err)
            with self.assertRaises(vault.Older):  # nor typing its password
                self.store.open_with(PASSWORD)
            with open(self.path, "rb") as f:
                self.assertEqual(f.read(), data)
        v = vault.Vault(self.path, self.key)
        self.assertEqual(v.missing(), 1)
        v.accept()
        self.assertEqual((v.missing(), self.store.secret("main")), (0, SECRET))
        self.store.store({"name": "more"}, SECRET)

    def test_its_backup_is_newer(self):
        with open(self.path, "rb") as f:
            oldest = f.read()
        self.store.store({"name": "main"}, SECRET)
        self.store.store({"name": "more"}, SECRET)  # vault.bak has main
        self.put_back(oldest)
        kept = vault.restore(self.path, self.key)
        self.assertTrue(kept.endswith(".damaged-1"))
        self.assertEqual([k["name"] for k in self.store.list()], ["main"])
        with self.assertRaisesRegex(model.KeysError, "isn't damaged"):
            vault.restore(self.path, self.key)

    def test_a_vault_from_before_a_password_change(self):
        with open(self.path, "rb") as f:
            old = f.read()
        vault.Vault(self.path, self.key).set_password("the current password", vault.new_code(), ops=1, mem=8192)
        with self.assertRaises(vault.WrongPassword):
            vault.unlock(self.path, "a typo")
        self.put_back(old)
        with self.assertRaisesRegex(model.KeysError, "Don't try an older password"):
            vault.unlock(self.path, "the current password")
        with self.assertRaises(vault.Older):  # it was tried anyway
            self.store.open_with(PASSWORD)
        # A new vault counts on from there.
        vault.give_up(self.path)
        vault.create(self.path, PASSWORD, CODE, ops=1, mem=8192)
        self.assertTrue(self.store.open_with(PASSWORD))
        self.put_back(old)
        with self.assertRaises(vault.Older):
            self.store.open_with(PASSWORD)

    def test_a_newer_one_from_another_computer(self):
        with open(self.path, "rb") as f:
            here = f.read()
        self.store.store({"name": "main"}, SECRET)
        with open(self.path, "rb") as f:
            newer = f.read()
        os.unlink(vault._note_file())
        self.put_back(here)
        self.store.list()
        self.put_back(newer)
        self.assertEqual(len(self.store.list()), 1)
        self.put_back(here)
        self.assertEqual(run(self.store, "list").code, 1)
        # The note is no secret, and nonsense in it stops nothing.
        with open(vault._note_file()) as f:
            self.assertNotIn("main", f.read())
        for nonsense in ("", "[]", '{"%s": 3}' % self.path, '{"%s": {"saves": "x"}}' % self.path):
            with open(vault._note_file(), "w") as f:
                f.write(nonsense)
            self.assertEqual(run(self.store, "list").code, 0)
        with mock.patch.object(vault.files, "save", side_effect=PermissionError):
            self.store.store({"name": "x"}, SECRET)

    def test_read_while_another_saves(self):
        """A save between the note and the vault never makes a good one look old."""
        code = ("import sys; sys.path.insert(0, %r)\nfrom keyslib import vault\nv = vault.Vault(%r, %r)\n"
                "for i in range(40): v.put({'name': 'k'}, str(i))" % (str(integration.ROOT), self.path, self.key))
        saving = subprocess.Popen([sys.executable, "-c", code])
        while saving.poll() is None:
            self.store.list()
        self.assertEqual((saving.returncode, self.store.secret("k")), (0, "39"))

    def test_backup(self):
        stick = os.path.join(self.tmp, "stick")
        self.store.store({"name": "main"}, SECRET)

        def keys(*argv, code=0):
            r = run(self.store, *argv)
            self.assertEqual(r.code, code, r.err)
            for piece in (SECRET[12:20], PASSWORD, CODE[:11]):
                self.assertNotIn(piece, r.out + r.err)
            return r.out + r.err

        def advice():
            return " ".join(f.message for f in doctor.check_backup())
        self.assertIn("no backup", advice())
        self.assertIn("say where", keys("backup", code=1))
        self.assertIn("connected", keys("backup", stick, code=1))
        self.assertFalse(os.path.exists(stick))  # not made on this disk
        self.assertIn("is a file", keys("backup", self.path, code=1))
        os.mkdir(stick)
        out = keys("backup", stick)
        self.assertIn("1 key,", out)
        self.assertIn("same disk", out)
        self.assertIn("backed up on", advice())
        first, = os.listdir(stick)
        copy = os.path.join(stick, first)
        self.assertEqual(os.stat(copy).st_mode & 0o777, 0o600)
        with open(copy, "rb") as f:
            self.assertNotIn(SECRET.encode(), f.read())
        self.assertEqual(vault.Vault(copy, vault.unlock(copy, PASSWORD)).secret("main"), SECRET)

        # The same day, in the same place: over it, as nothing in it is newer.
        self.store.store({"name": "more"}, SECRET)
        self.assertIn("2 keys", keys("backup"))
        self.assertEqual(os.listdir(stick), [first])
        # Never over another vault, a file that isn't one, or a link.
        vault.Vault(self.path, self.key).set_password("a new thread", vault.new_code(), ops=1, mem=8192)
        self.assertTrue(self.store.open_with("a new thread"))
        out = keys("backup")
        self.assertIn("a copy is there with another password", out)
        self.assertEqual(len(os.listdir(stick)), 2)
        self.assertEqual(len(vault.Vault(copy, vault.unlock(copy, PASSWORD)).list()), 2)

        # Nothing that's damaged or older, and what was there stays.
        with open(self.path, "rb") as f:
            good = f.read()
        before = sorted(os.listdir(stick))
        doc = json.loads(good)
        doc["secrets"].popitem()
        self.put_back(json.dumps(doc).encode())
        self.assertIn("damaged", keys("backup", code=1))
        self.put_back(good)
        with mock.patch("os.fsync", side_effect=OSError(28, "No space left on device")):
            self.assertIn("No space left", keys("backup", code=1))
        self.assertEqual(sorted(os.listdir(stick)), before)
        self.store.lock()
        keys("backup", code=1)

    def test_when_the_backup_is_old(self):
        self.store.store({"name": "main"}, SECRET)
        self.assertEqual(run(self.store, "backup", self.tmp).code, 0)
        sent, day = [], lambda n: dt.date.today() + dt.timedelta(days=n)

        def reminds(n, ok=True):
            return cmd_backup.remind(lambda *text: sent.append(text) or ok, day(n))
        self.assertFalse(reminds(90))  # nothing changed since
        self.store.store({"name": "more"}, SECRET)
        self.store.lock()  # it doesn't need the password
        self.assertFalse(reminds(29))
        self.assertFalse(reminds(30, ok=False))  # not sent: again tomorrow
        self.assertTrue(reminds(31))
        self.assertFalse(reminds(32))
        self.assertTrue(reminds(61))
        self.assertEqual(len(sent), 3)
        self.assertNotIn("main", str(sent))
        with mock.patch.object(cmd_backup, "OLD", 0), mock.patch.object(remind, "notify", return_value=True) as notify:
            self.assertIn("changed since", " ".join(f.message for f in doctor.check_backup()))
            r = run(self.store, "remind", "now")
            self.assertEqual(r.code, 0, r.err)  # locked: that part still ran
            self.assertIn("back up the vault", r.out)
            remind.set_setting(False)
            run(self.store, "remind", "now")
            self.assertEqual(notify.call_count, 1)

    def test_damage_is_told_while_the_rest_works(self):
        self.store.store({"name": "main"}, SECRET)
        self.store.store({"name": "more"}, SECRET)
        with open(self.path) as f:
            doc = json.load(f)
        doc["secrets"].popitem()
        self.put_back(json.dumps(doc).encode())
        r = run(self.store, "list", "--json")
        self.assertEqual((r.code, len(json.loads(r.out)), r.err.count("vault is damaged")), (0, 2, 1), r.err)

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

    def test_from_a_service_without_the_users_keyring(self):
        code = ("import sys; sys.path.insert(0, %r)\nfrom keyslib import session\n"
                "assert session._keyutils().keyctl_join_session_keyring(None) > 0\n"
                "session.save(%r, b'k' * 32)" % (str(integration.ROOT), self.path))
        subprocess.run([sys.executable, "-c", code], check=True)
        self.assertEqual(session.load(self.path), b"k" * 32)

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
        run(self.store, "doctor")  # it may find something wrong here, such as no wl-clipboard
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
            with mock.patch.object(vaultstore.files, "setting", return_value=value):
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

    def test_an_old_vault_put_back_after_a_password_change(self):
        """What README says to do when the password suddenly fails."""
        self.two_keys()
        self.move()
        with open(self.vault, "rb") as f:
            old = f.read()
        self.talk(["password"], ("Current password", PASSWORD), *self.choose("another new thread"))
        self.keys("lock")
        with open(self.vault, "wb") as f:
            f.write(old)
        self.keys("_unlock", stdin="another new thread", code=1)  # and it says why
        shown = self.talk(["repair"], ("Password", "another new thread"), ("Go back", "y"))
        self.assertIn("doesn't open", shown)
        self.keys("lock")
        self.keys("_unlock", stdin="another new thread")
        self.assert_in_vault()

        # The backup put back too: nothing opens, and nothing is changed.
        for name in (self.vault, self.vault + ".bak"):
            with open(name, "wb") as f:
                f.write(old)
        self.assertIn("opens neither", self.talk(["repair"], ("Password", "another new thread"), code=1))
        with open(self.vault, "rb") as f:
            self.assertEqual(f.read(), old)

    def test_repair_an_older_copy(self):
        self.two_keys()
        self.move()
        with open(self.vault, "rb") as f:
            old = f.read()
        for name in ("one", "two"):
            self.keys("add", name, "--provider", "OpenRouter", stdin=FAKE + name + "\n")
        with open(self.vault, "wb") as f:
            f.write(old)
        self.assertIn("older copy", self.keys("list", code=1).stderr)
        self.assertIn("older copy", self.keys("doctor", code=1).stdout)
        shown = self.talk(["repair"], ("Password", PASSWORD), ("Go back", "n"), ("Use this older", "n"), code=1)
        self.assertIn("without the last 2 changes", shown)
        self.assertIn("still has: one", shown)
        self.keys("list", code=1)
        self.talk(["repair"], ("Password", PASSWORD), ("Go back", "n"), ("Use this older", "y"))
        self.assert_in_vault()
        self.assertIn("Nothing is wrong", self.talk(["repair"], ("Password", PASSWORD)))

    def test_backup_then_a_new_computer(self):
        self.two_keys()
        code = self.move()
        stick = os.path.join(self.home, "stick")
        os.mkdir(stick)
        self.keys("backup", stick)
        copy = os.path.join(stick, os.listdir(stick)[0])
        shown = self.talk(["password"], ("Current password", PASSWORD), *self.choose("another new thread"))
        self.assertIn("backups still open", shown)
        self.keys("lock")
        for folder in (".local/share/keys", ".local/state/keys"):  # nothing is left here
            shutil.rmtree(os.path.join(self.home, folder))
        self.assertEqual(self.keys("list", "--json").stdout.strip(), "[]")
        self.talk(["encrypt", "--vault"], ("Go ahead?", "y"), *self.choose("a third new thread"))
        self.talk(["import", copy], ("password or recovery code", code), ("Add 2 keys?", "y"))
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

    def back(self, *answers, code=0):
        return self.talk(["encrypt", "--gnome"], *answers, code=code)

    def test_and_back_to_a_new_keyring(self):
        self.two_keys()
        self.assertIn("no vault to come back from", self.keys("encrypt", "--gnome").stdout)
        self.move()
        self.keys("edit", "judge", "--expires", "2097-01-01")
        self.before = json.loads(self.keys("list", "--json").stdout)
        self.assertIn("2 keys to bring back", self.keys("encrypt", "--gnome", "--dry-run").stdout)
        self.assertIn("not a terminal", self.keys("encrypt", "--gnome", code=1).stderr)
        self.env["CLAUDECODE"] = "1"
        self.assertIn("yourself", self.keys("encrypt", "--gnome", "--yes", code=1).stderr)
        del self.env["CLAUDECODE"]
        self.back(("Go ahead?", "n"))
        with self.password_window("-"):
            self.assertIn("Cancelled", self.back(("Go ahead?", "y"), code=1))
        self.assert_in_vault()
        self.assertNotIn(b"dev.keypaa.keys", self.on_disk())
        with self.password_window(PASSWORD):
            shown = self.back(("Go ahead?", "y"))
        self.assertIn("Brought back and checked 2 keys", shown)
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.vault))), ["vault.lock", "vault.old-1", "vault.old-1.bak"])
        now = json.loads(self.keys("list", "--json").stdout)
        self.assertEqual(sorted(now, key=lambda k: k["name"]), sorted(self.before, key=lambda k: k["name"]))
        self.before = now  # each store lists in an order of its own
        self.assert_moved()
        self.assertEqual(json.loads(self.keys("_installed").stdout)["vault"], False)
        self.keys("lock")
        self.keys("_unlock", stdin=PASSWORD)
        self.assert_moved()
        # And there again: the one set aside isn't in the way.
        self.move()
        self.assert_in_vault()

    def test_and_back_over_what_was_kept(self):
        """From the default keyring with --keep: one replaced since, one removed, one added."""
        self.two_keys()
        self.move("--keep")
        self.keys("add", "main", "--force", stdin=FAKE_2 + "\n")
        self.keys("rm", "judge", "--yes")
        self.keys("add", "third", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.assertIn("without --yes", self.keys("encrypt", "--gnome", "--yes", code=1).stderr)
        with self.password_window(PASSWORD):
            shown = self.back(("Go ahead?", "y"))
        self.assertIn("another value, from before, for main", shown)
        self.assertIn("be back too: judge", shown)
        self.assertIn("without a password", shown)  # judge still is
        self.assertNotIn(FAKE.encode(), self.on_disk())
        self.sees("main", FAKE_2)
        self.sees("third", FAKE)
        self.assertEqual({k["name"] for k in json.loads(self.keys("list", "--json").stdout)}, {"main", "judge", "third"})
        self.assertIn("1 key", self.keys("encrypt", "--yes").stdout)
        self.assertIn(b"other-app-password", self.on_disk())

    def test_and_back_to_the_encrypted_one_kept(self):
        self.two_keys()
        with self.password_window(PASSWORD):
            self.keys("encrypt", "--yes")
        self.move("--keep")
        self.keys("edit", "main", "--rename", "first")
        self.keys("encrypt", "--gnome", "--yes")
        self.sees("first", FAKE)
        self.sees("main", FAKE)  # the original by its old name: said, and never removed unasked
        self.keys("rm", "main", "--yes")
        self.assertEqual(len(json.loads(self.keys("list", "--json").stdout)), 2)

    def test_and_back_while_the_vault_changes(self):
        self.two_keys()
        self.move()
        with self.password_window(PASSWORD):
            self.python("from keyslib import cmd_vault, vault\nfrom unittest import mock\n"
                        "from keyslib.model import KeysError\nreal = vault.set_aside\n"
                        "def late(path, key, copied, there):\n    vault.Vault(path, key).put({'name': 'late'}, 'x')\n"
                        "    return real(path, key, copied, there)\nvault.set_aside = late\n"
                        "try: cmd_vault.cmd_to_gnome(mock.Mock(yes=True, dry_run=False))\n"
                        "except KeysError as e: assert 'changed meanwhile' in str(e), e\n"
                        "else: raise SystemExit('it went through')")
        self.assertEqual(len(json.loads(self.keys("list", "--json").stdout)), 3)  # the vault's still in use
        self.assertIn("checked 3 keys", self.keys("encrypt", "--gnome", "--yes").stdout)
        self.assertEqual(len(json.loads(self.keys("list", "--json").stdout)), 3)

    def test_and_back_from_a_damaged_vault(self):
        self.two_keys()
        self.move()
        with open(self.vault) as f:
            doc = json.load(f)
        doc["secrets"].popitem()
        with open(self.vault, "w") as f:
            json.dump(doc, f)
        self.assertIn("keys repair", self.keys("encrypt", "--gnome", "--yes", code=1).stderr)
        self.assertTrue(os.path.exists(self.vault))
        self.assertNotIn(b"dev.keypaa.keys", self.on_disk())

    def test_and_back_one_move_at_a_time(self):
        """The other way round at the same moment would remove what this one copied."""
        self.two_keys()
        with self.password_window(PASSWORD):
            self.keys("encrypt", "--yes")
        self.move("--keep")

        def meanwhile(shown):
            for way in ("--vault", "--gnome"):
                self.assertIn("another keys encrypt", self.keys("encrypt", way, "--yes", code=1).stderr)
            return "y"
        self.back(("Go ahead?", meanwhile))
        self.assert_moved()

    def test_and_back_if_the_copies_go(self):
        self.two_keys()
        self.move()
        self.keys("_create", stdin=PASSWORD)
        self.python("from keyslib import cmd_vault, vault\nfrom unittest import mock\nfrom keyslib.model import KeysError\n"
                    "real = KeyringStore.has_all\n"
                    "def gone(s, copied):\n    s.delete(s.items('main')[0])\n    return real(s, copied)\n"
                    "KeyringStore.has_all = gone\n"
                    "try: cmd_vault.cmd_to_gnome(mock.Mock(yes=True, dry_run=False))\n"
                    "except KeysError as e: assert 'copies changed' in str(e), e\nelse: raise SystemExit('went through')")
        self.assert_in_vault()

    def test_and_back_stopped_halfway(self):
        self.two_keys()
        self.move()
        self.keys("_create", stdin=PASSWORD)
        for stop in ("s._store(a, x, ENCRYPTED)", "pass"):  # right after writing one, then before the second
            self.python("import os\nfrom keyslib import cmd_vault\nfrom keyslib.store import ENCRYPTED\nfrom unittest import mock\n"
                        "real, n = KeyringStore.take_back, []\n"
                        "def half(s, a, x):\n    n.append(1)\n    if len(n) == 2:\n        %s\n        os._exit(0)\n"
                        "    real(s, a, x)\nKeyringStore.take_back = half\n"
                        "cmd_vault.cmd_to_gnome(mock.Mock(yes=True, dry_run=False))\nraise SystemExit('not stopped')" % stop)
            self.assert_in_vault()
        self.keys("encrypt", "--gnome", "--yes")
        self.before = sorted(self.before, key=lambda k: k["name"])
        self.assertEqual(sorted(json.loads(self.keys("list", "--json").stdout), key=lambda k: k["name"]), self.before)
        self.sees("main", FAKE)

    def test_and_back_from_a_linked_vault(self):
        self.two_keys()
        self.move()
        self.keys("_create", stdin=PASSWORD)
        self.keys("lock")
        real = os.path.join(self.home, "elsewhere")
        os.mkdir(real)
        real = os.path.join(real, "vault")
        os.rename(self.vault, real)
        os.symlink(real, self.vault)  # its vault.bak stays by the link
        self.keys("_unlock", stdin=PASSWORD)
        self.python("import os\nfrom keyslib import vault, session\np = vault.default_path()\nv = vault.Vault(p, session.load(p))\n"
                    "real = os.rename\n"
                    "def full(a, b):\n    if a.endswith('vault'): raise OSError(28, 'No space left on device')\n    real(a, b)\n"
                    "os.rename = full\n"
                    "try: vault.set_aside(p, v.key, v.everything(), lambda: True)\n"
                    "except vault.VaultError as e: assert 'No space' in str(e), e\nelse: raise SystemExit('went through')")
        self.assert_in_vault()  # the link is back, and
        self.assertTrue(os.path.exists(self.vault + ".bak"))
        self.keys("encrypt", "--gnome", "--yes")
        self.assertEqual(len(json.loads(self.keys("list", "--json").stdout)), 2)
        self.sees("main", FAKE)
        self.assertTrue(os.path.exists(real + ".old-1"))
        self.assertEqual([n for n in os.listdir(self.runtime) if n.startswith("keys-vault-") and not n.endswith(".lock")], [])

    def test_and_back_but_gnomes_password_isnt_given(self):
        self.two_keys()
        with self.password_window(PASSWORD):
            self.keys("encrypt", "--yes")
        self.move("--keep")
        self.start("API_5fkeys")
        with self.password_window("-"):
            shown = self.back(code=1)
        self.assertIn("To try again: keys encrypt --gnome", shown)
        self.assertNotIn("keys unlock", shown)
        self.assert_in_vault()

    def test_and_back_with_the_default_keyring_locked(self):
        self.start("login", "login password")
        self.keys("add", "main", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.keys("_create", stdin=PASSWORD)
        self.python("from keyslib import vault, session\np = vault.default_path()\n"
                    "session.save(p, vault.create(p, %r, %r, [({'name': 'main', 'provider': 'OpenRouter'}, %r)], 1, 8192))"
                    % (PASSWORD, CODE, FAKE_2))
        self.addCleanup(self.keys, "lock")
        self.start("API_5fkeys")
        self.keys("_unlock", "gnome", stdin=PASSWORD)
        r = self.keys("encrypt", "--gnome", "--yes", code=1)
        self.assertIn("default keyring is locked", r.stderr)
        self.assertTrue(os.path.exists(self.vault))
        self.assertIn("default keyring is locked", self.back(("Go ahead?", "y")))
        self.sees("main", FAKE_2)

    def test_moving_needs_a_place_for_its_lock(self):
        self.two_keys()
        self.keys("encrypt", "--dry-run")
        os.mkdir(os.path.join(self.runtime, "keys-moving"))
        self.assertIn("can't write in", self.keys("encrypt", "--yes", code=1).stderr)
        self.keys("encrypt", "--dry-run")
        self.assert_untouched()

    def test_nobody_can_open_the_vault(self):
        self.two_keys()
        self.move()
        self._cleanups.pop()  # no vault to lock at the end
        self.assertIn("nothing is lost", self.talk(["password", "--start-over"], code=1))  # still open
        self.keys("lock")
        self.assertIn("yourself", self.keys("password", "--start-over", code=1).stderr)
        self.talk(["password", "--start-over"], ("type: start over", "yes"), code=1)
        self.assertTrue(os.path.exists(self.vault))
        self.assertIn("keys import", self.talk(["password", "--start-over"], ("type: start over", "start over")))
        self.assertIn("No keys yet", self.keys("list").stdout)
        # Found the password after all.
        self.keys("add", "main", "--provider", "OpenRouter", stdin=FAKE_2 + "\n")
        old = self.vault + ".old-1"
        self.assertIn("yourself", self.keys("import", old, code=1).stderr)
        self.talk(["import", old], ("hidden): ", "wrong one"), code=1)
        self.assertIn("another main", self.talk(["import", old, "--yes"], ("hidden): ", PASSWORD), ("anyway?", "y")))
        self.sees("main", FAKE_2)
        self.sees("main-2", FAKE)

    def test_nobody_can_open_gnomes(self):
        self.two_keys()
        self.keys("_create", stdin=PASSWORD)
        self.keys("encrypt", "--yes")
        self.assertIn("nothing is lost", self.talk(["password", "--start-over"], code=1))
        self.start("API_5fkeys")
        self.talk(["password", "--start-over"], ("type: start over", "start over"))
        self.assertIn("No keys yet", self.keys("list").stdout)
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(self.vault), "forgotten-1.keyring")))
        self.keys("_create", stdin="another password entirely")
        self.keys("add", "main", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.sees("main", FAKE)

    def test_the_emptied_keyring_goes(self):
        self.two_keys()
        self.keys("_create", stdin=PASSWORD)
        self.keys("encrypt", "--yes")
        self.move()
        self.python("assert not KeyringStore(prompt=False).has_encrypted()")

    def test_a_copy_put_back_after_the_password_changed(self):
        self.two_keys()
        self.move()
        shutil.copy(self.vault, self.home + "/copy")
        self.python("from keyslib import vault, session\np = vault.default_path()\nv = vault.Vault(p, session.load(p))\n"
                    "v.set_password('a new one, much longer', '1' * 26, ops=1, mem=8192)\nsession.save(p, v.key)")
        shutil.copy(self.home + "/copy", self.vault)
        self.assertIn("Done", self.talk(["repair"], ("hidden): ", "a new one, much longer"), ("Go back to it?", "y")))
        self.assertEqual(len(json.loads(self.keys("list", "--json").stdout)), 2)

    def test_two_by_one_name(self):
        """An add --force that was cut short: the newest counts, and the next one tidies up."""
        self.two_keys()
        time.sleep(1.1)
        self.python("KeyringStore()._store({'name': 'main', 'provider': 'OpenRouter', 'hint': 'new'}, %r)" % FAKE_2)
        self.sees("main", FAKE_2)
        self.keys("add", "main", "--force", stdin=FAKE + "\n")
        self.sees("main", FAKE)
        self.python("assert len(KeyringStore().items('main')) == 1")

    def test_agents_dont_unlock_or_move(self):
        self.two_keys()
        self.keys("_create", stdin=PASSWORD)
        self.keys("encrypt", "--yes")
        self.start("API_5fkeys")
        self.env["CLAUDECODE"] = "1"
        self.assertIn("locked", self.talk(["unlock"], code=1))
        self.assertIn("yourself", self.talk(["encrypt", "--vault"], code=1))

    def test_gnomes_password_while_there_is_a_vault(self):
        """The window's `_unlock gnome` isn't about the vault."""
        other = "for gnome's own keyring"
        self.two_keys()
        self.assertEqual(self.keys("_create", stdin=other).stderr, "")
        self.keys("encrypt", "--yes")
        self.move("--keep")
        self.start("API_5fkeys")
        self.keys("_unlock", "gnome", stdin=PASSWORD, code=2)
        self.keys("_unlock", stdin=other, code=2)
        self.keys("_unlock", "gnome", stdin=other)
        self.assertIn("Brought back", self.keys("encrypt", "--gnome", "--yes").stdout)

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
