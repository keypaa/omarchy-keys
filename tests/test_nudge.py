"""A locked keyring: who gets asked to unlock it, and how often."""

import os
import unittest
from unittest import mock

import helpers
from helpers import NOTIFIED, run
from test_store_errors import ITEM, FakeKeyring

from keyslib import nudge, remind
from keyslib.store import KeyringStore


def marker(name):
    return os.path.join(os.environ["XDG_RUNTIME_DIR"], name)


class NudgeTest(unittest.TestCase):
    def setUp(self):
        NOTIFIED.clear()
        for name in ("keys-asked", "keys-unlocked"):
            if os.path.exists(marker(name)):
                os.unlink(marker(name))

    def locked(self, *argv, prompt=False):
        r = run(FakeKeyring([ITEM], locked=True, prompt=prompt), *argv)
        self.assertEqual(r.code, 1)
        self.assertIn("the keyring is locked", r.err)
        return r

    def test_every_command_an_agent_uses_asks(self):
        for argv in (["run", "--key", "openrouter", "--", "true"], ["env", "--key", "openrouter"], ["list"],
                     ["list", "--json"], ["vars"], ["projects"], ["check"]):
            self.setUp()
            r = self.locked(*argv)
            self.assertIn("wait for them, then try again", r.err, argv)
            (title, body, options), = NOTIFIED
            self.assertIn("`keys %s`" % argv[0], body)
            self.assertEqual([len(line) <= 45 for line in body.split("\n")], [True, True], body)
            self.assertEqual(options["command"][1:], ["unlock"])
            self.assertTrue(options["command"][0].endswith("/bin/keys"))
            self.assertNotIn("openrouter", title + body)

    def test_once_in_a_while_however_often_it_retries(self):
        for _ in range(3):
            self.assertIn("a notification asks the user", self.locked("list").err)
        self.assertEqual(len(NOTIFIED), 1)
        old = os.stat(marker("keys-asked")).st_mtime - nudge.TIMES_OUT - 1
        os.utime(marker("keys-asked"), (old, old))
        self.locked("list")
        self.assertEqual(len(NOTIFIED), 2)

    def test_asks_again_after_an_unlock(self):
        self.locked("list")
        nudge.unlocked()
        self.assertTrue(os.path.exists(marker("keys-unlocked")))
        self.locked("list")
        self.assertEqual(len(NOTIFIED), 2)

    def test_not_for_the_panel_the_user_or_the_timer(self):
        with mock.patch.dict(os.environ, {nudge.PANEL: "1"}):
            self.assertNotIn("notification", self.locked("list", "--json").err)
        self.locked("list", prompt=True)  # a terminal: they saw the window
        self.locked("copy", "openrouter")
        run(FakeKeyring([ITEM], locked=True), "remind", "now")
        self.assertEqual(NOTIFIED, [])

    def test_no_way_to_notify(self):
        with mock.patch.object(nudge.ask, "__defaults__", (lambda *a, **k: False,)):
            self.assertNotIn("notification", self.locked("list").err)
        self.assertFalse(os.path.exists(marker("keys-asked")))
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/nonexistent"}):
            self.assertNotIn("notification", self.locked("list").err)
            nudge.unlocked()
        with mock.patch.dict(os.environ):
            del os.environ["XDG_RUNTIME_DIR"]
            self.locked("list")
            nudge.unlocked()
        self.assertEqual(NOTIFIED, [])

    def test_typing_the_password_tells_the_panel(self):
        store = FakeKeyring([ITEM], locked=True, prompt=True, answer=True)
        store.on_unlock = nudge.unlocked
        self.assertEqual(run(store, "list").code, 0)
        self.assertTrue(os.path.exists(marker("keys-unlocked")))

    def test_an_agent_in_a_pseudo_terminal_opens_no_window(self):
        tty = mock.Mock(isatty=lambda: True)
        try:
            import gi  # noqa: F401
        except ImportError:
            self.skipTest("needs PyGObject")
        with mock.patch("sys.stdin", tty), mock.patch("sys.stderr", tty):
            self.assertTrue(KeyringStore().prompt)
            for name in nudge.AGENTS:
                with mock.patch.dict(os.environ, {name: "1"}):
                    self.assertFalse(KeyringStore().prompt, name)

    def test_the_notification(self):
        sent = []
        with mock.patch("shutil.which", return_value="/usr/bin/x"):
            remind.notify("t", "b", run=lambda argv, **k: sent.append(argv) or mock.Mock(returncode=0),
                          glyph="G", sticky=True, command=["/k", "unlock"])
        self.assertEqual(sent, [["omarchy-notification-send", "-g", "G", "--sticky", "t", "b",
                                 "--exec", "/k", "unlock"]])

    def test_tests_never_reach_the_real_desktop(self):
        self.assertIs(nudge.ask.__defaults__[0], helpers._notified)
        self.assertIn("keys-tests-", os.environ["XDG_RUNTIME_DIR"])


if __name__ == "__main__":
    unittest.main()
