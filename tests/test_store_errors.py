"""The keyring missing, unreachable or locked: a short error with a fix, never
a traceback, and never "no keys". libsecret is faked here; the real daemon is
in test_keyring_integration.py."""

import unittest
from unittest import mock

from helpers import run

from keyslib import doctor
from keyslib.model import KeyringError, KeyringLocked, KeysError
from keyslib.store import KeyringStore, explain, keyring_errors


class GError(Exception):
    """What PyGObject raises: domain, code, message."""

    def __init__(self, domain, code, message):
        super().__init__(message)
        self.domain, self.code, self.message = domain, code, message


NO_SERVICE = GError("g-dbus-error-quark", 2, "The name org.freedesktop.secrets was not provided by any .service files")


DEFAULT = "/org/freedesktop/secrets/collection/login"


class FakeKeyring(KeyringStore):
    """KeyringStore over a pretend libsecret: no PyGObject, no D-Bus."""

    def __init__(self, items=(), locked=False, prompt=False, answer=False, error=None, passwordless=False):
        self.Secret, self.GLib = mock.MagicMock(), mock.MagicMock()
        self.schema = None
        self.prompt = prompt
        self.saved, self.is_locked = list(items), locked
        self.Secret.password_lookup_sync.side_effect = error or (lambda *a: None)
        self.Secret.Service.get_sync.side_effect = error
        self.Secret.Service.get_sync.return_value.search_sync.side_effect = self.search
        self.Secret.Collection.for_alias_sync.return_value.get_object_path.return_value = DEFAULT
        self.Secret.Service.get_sync.return_value.call_sync.side_effect = \
            lambda *a: setattr(self, "is_locked", self.is_locked and not passwordless)
        self.unlock = self.Secret.Service.get_sync.return_value.unlock_sync
        self.unlock.side_effect = answer if isinstance(answer, Exception) else \
            lambda *a: setattr(self, "is_locked", not answer)

    def _ready(self, item):
        return item

    def _locked_at(self, path):
        with keyring_errors():
            self._service()
        return self.is_locked if path == DEFAULT else None

    def search(self, schema, wanted, *args):
        # A locked keyring says nothing about what it holds.
        return [] if self.is_locked else [
            mock.Mock(get_attributes=lambda a=a: a, get_object_path=lambda: DEFAULT + "/1", get_modified=lambda: 1)
            for a in self.saved if a["name"] == wanted.get("name", a["name"])]


ITEM = {"name": "openrouter", "provider": "OpenRouter", "hint": "sk-…a3f2"}
COMMANDS = (["list"], ["list", "--json"], ["vars"], ["projects"], ["check"], ["copy", "openrouter"],
            ["run", "--key", "openrouter", "--", "true"], ["edit", "openrouter", "--project", "x"],
            ["rm", "openrouter", "-y"], ["add", "b", "--provider", "OpenAI"], ["scan", "--no-history"],
            ["remind", "status"], ["remind", "now"])


class StoreErrorTest(unittest.TestCase):
    def test_explains_each_error(self):
        cases = [
            (("g-dbus-error-quark", 2, "x"), "no Secret Service is running", "systemctl --user start"),
            (("g-dbus-error-quark", 23, "x"), "no Secret Service is running", "systemctl --user start"),
            (("g-io-error-quark", 1, "Could not connect: No such file"), "D-Bus", "desktop session"),
            (("secret-error", 2, "x"), "locked", "keys unlock"),
            (("g-io-error-quark", 36, "GDBus.Error:org.x.Failed: odd\nmore"), "org.x.Failed: odd", "keys doctor"),
            (("other", 1, None), "no reason given", "keys doctor"),
        ]
        for args, problem, fix in cases:
            e = explain(*args)
            self.assertIn(problem, e.problem, args)
            self.assertIn(fix, e.fix, args)
            self.assertNotIn("\n", str(e))

    def test_a_bug_is_not_hidden(self):
        with self.assertRaises(TypeError), keyring_errors():
            raise TypeError("ours")

    def test_every_command_without_a_secret_service(self):
        for argv in COMMANDS:
            r = run(FakeKeyring(error=NO_SERVICE), *argv)
            self.assertEqual(r.code, 1, argv)
            self.assertTrue(r.err.startswith("keys: no Secret Service is running"), (argv, r.err))
            self.assertEqual(len(r.err.strip().splitlines()), 1, argv)

    def test_every_command_with_a_locked_keyring(self):
        for argv in COMMANDS:
            store = FakeKeyring([ITEM], locked=True)
            r = run(store, *argv)
            # The daily timer isn't a failure: the keyring opens later in the day.
            self.assertEqual(r.code, 0 if argv == ["remind", "now"] else 1, argv)
            self.assertIn("the keyring is locked", r.err, argv)
            self.assertNotIn("No key", r.out, argv)
            store.unlock.assert_not_called()  # not a terminal: no password window

    def test_message_fits_the_panel(self):
        self.assertLessEqual(len("keys: %s" % KeyringLocked()), 160)
        self.assertLessEqual(len("keys: %s" % explain("g-dbus-error-quark", 2, "")), 160)

    def test_terminal_unlocks_then_lists(self):
        store = FakeKeyring([ITEM], locked=True, prompt=True, answer=True)
        with mock.patch("keyslib.store.warn") as said:
            self.assertIn("openrouter", run(store, "list").out)
        self.assertIn("type its password", said.call_args.args[0])
        store.unlock.assert_called_once()

    def test_dismissed_or_impossible_prompt(self):
        for answer in (False, GError("g-dbus-error-quark", 2, "no prompter")):
            with self.assertRaises(KeyringLocked), mock.patch("keyslib.store.warn"):
                FakeKeyring([ITEM], locked=True, prompt=True, answer=answer).list()

    def test_passwordless_keyring_nobody_opened_yet(self):
        """It says it's locked, but opens without a password (or a window)."""
        store = FakeKeyring(locked=True, passwordless=True)
        self.assertIn("No keys yet", run(store, "list").out)
        store.unlock.assert_not_called()

    def test_empty_unlocked_keyring_is_just_empty(self):
        self.assertIn("No keys yet", run(FakeKeyring(), "list").out)

    def test_no_such_key_is_not_called_locked(self):
        with self.assertRaisesRegex(KeysError, "no key named"):
            FakeKeyring([ITEM]).secret("nope")

    def test_doctor(self):
        def first(store):
            return next(iter(doctor.check_keyring(lambda: store)))
        self.assertEqual(first(FakeKeyring(error=NO_SERVICE)).status, doctor.FAIL)
        locked = first(FakeKeyring([ITEM], locked=True))
        self.assertEqual((locked.status, locked.message), (doctor.WARN, "the keyring is locked"))

    def test_completion_stays_silent(self):
        for store in (FakeKeyring(error=NO_SERVICE), FakeKeyring([ITEM], locked=True)):
            self.assertEqual(tuple(run(store, "_complete", "names")), (0, "", ""))

    def test_errors_carry_problem_and_fix(self):
        e = KeyringError("broken", "Mend it")
        self.assertEqual((str(e), e.problem, e.fix), ("broken. Mend it", "broken", "Mend it"))


if __name__ == "__main__":
    unittest.main()
