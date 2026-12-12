"""Unit tests for bin/keys, run against an in-memory store (no keyring, no clipboard).

    python3 -m unittest discover -s tests
"""

import contextlib
import datetime as dt
import importlib.machinery
import importlib.util
import io
import json
import pathlib
import unittest
from unittest import mock

PATH = pathlib.Path(__file__).resolve().parent.parent / "bin" / "keys"
loader = importlib.machinery.SourceFileLoader("keys_cli", str(PATH))
spec = importlib.util.spec_from_loader("keys_cli", loader)
keys = importlib.util.module_from_spec(spec)
loader.exec_module(keys)

SECRET = "sk-or-v1-0123456789abcdefa3f2"


class FakeStore:
    def __init__(self):
        self.items = {}

    def list(self):
        return [dict(a) for a, _ in self.items.values()]

    def get(self, name):
        item = self.items.get(name)
        return dict(item[0]) if item else None

    def secret(self, name):
        if name not in self.items:
            raise keys.KeysError("no key named %r" % name)
        return self.items[name][1]

    def store(self, attrs, secret):
        self.items[attrs["name"]] = (dict(attrs), secret)

    def remove(self, name):
        return self.items.pop(name, None) is not None


def run(store, *argv, stdin=SECRET + "\n"):
    out, err = io.StringIO(), io.StringIO()
    fake_stdin = io.StringIO(stdin)
    fake_stdin.isatty = lambda: False
    with mock.patch("sys.stdin", fake_stdin), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = keys.main(list(argv), store=store)
    return code, out.getvalue(), err.getvalue()


class MaskTest(unittest.TestCase):
    def test_prefix_and_tail(self):
        self.assertEqual(keys.mask(SECRET), "sk-…a3f2")
        self.assertEqual(keys.mask("hf_abcdefghijklmnop9k2c"), "hf_…9k2c")

    def test_no_prefix(self):
        self.assertEqual(keys.mask("AIzaSyD0123456789abcdWXYZ"), "…WXYZ")

    def test_short_secret_reveals_nothing(self):
        self.assertEqual(keys.mask("abcd1234"), "••••")


class ValidationTest(unittest.TestCase):
    def test_names(self):
        keys.validate_name("openrouter-main")
        for bad in ["", "-x", "a b", "a;rm", "x" * 65, "$(id)"]:
            with self.assertRaises(keys.KeysError):
                keys.validate_name(bad)

    def test_dates_and_expiry(self):
        self.assertEqual(keys.validate_date("2027-01-31"), "2027-01-31")
        with self.assertRaises(keys.KeysError):
            keys.validate_date("31/01/2027")
        today = dt.date(2026, 12, 12)
        self.assertEqual(keys.expiry_state("", today), "")
        self.assertEqual(keys.expiry_state("2026-12-11", today), "expired")
        self.assertEqual(keys.expiry_state("2026-12-20", today), "soon")
        self.assertEqual(keys.expiry_state("2027-06-01", today), "ok")


class CommandTest(unittest.TestCase):
    def setUp(self):
        self.store = FakeStore()

    def test_add_list_never_print_the_secret(self):
        code, out, _ = run(self.store, "add", "openrouter", "--provider", "OpenRouter",
                           "--project", "inkling", "--expires", "2027-12-31")
        self.assertEqual(code, 0)
        self.assertNotIn(SECRET, out)
        self.assertIn("sk-…a3f2", out)

        code, out, _ = run(self.store, "list")
        self.assertEqual(code, 0)
        self.assertIn("openrouter", out)
        self.assertNotIn(SECRET, out)

        code, out, _ = run(self.store, "list", "--json")
        data = json.loads(out)
        self.assertEqual(data[0]["name"], "openrouter")
        self.assertEqual(data[0]["hint"], "sk-…a3f2")
        self.assertEqual(data[0]["project"], "inkling")
        self.assertNotIn(SECRET, out)

    def test_add_refuses_duplicate_without_force(self):
        run(self.store, "add", "hf", "--provider", "HF")
        code, _, err = run(self.store, "add", "hf", "--provider", "HF")
        self.assertEqual(code, 1)
        self.assertIn("already exists", err)
        code, out, _ = run(self.store, "add", "hf", "--provider", "HF", "--force")
        self.assertEqual(code, 0)
        self.assertIn("Replaced", out)

    def test_add_rejects_empty_and_whitespace(self):
        self.assertEqual(run(self.store, "add", "x", "--provider", "P", stdin="\n")[0], 1)
        self.assertEqual(run(self.store, "add", "x", "--provider", "P", stdin="sk-abc def\n")[0], 1)
        self.assertEqual(self.store.items, {})

    def test_list_filters_by_project(self):
        run(self.store, "add", "a", "--provider", "P", "--project", "one")
        run(self.store, "add", "b", "--provider", "P", "--project", "two")
        _, out, _ = run(self.store, "list", "--json", "--project", "two")
        self.assertEqual([e["name"] for e in json.loads(out)], ["b"])

    def test_rm_needs_yes_when_not_interactive(self):
        run(self.store, "add", "a", "--provider", "P")
        self.assertEqual(run(self.store, "rm", "a")[0], 1)
        self.assertEqual(run(self.store, "rm", "a", "--yes")[0], 0)
        self.assertEqual(self.store.items, {})

    def test_copy_hands_secret_over_a_pipe(self):
        run(self.store, "add", "a", "--provider", "P")
        holder = mock.MagicMock()
        with mock.patch.object(keys.subprocess, "Popen", return_value=holder) as popen:
            code, out, _ = run(self.store, "copy", "a", "--timeout", "30")
        self.assertEqual(code, 0)
        argv = popen.call_args[0][0]
        self.assertNotIn(SECRET, " ".join(argv))  # never on argv
        self.assertEqual(argv[-2:], ["_hold", "30"])
        holder.stdin.write.assert_called_once_with(SECRET.encode())
        self.assertNotIn(SECRET, out)

    def test_copy_unknown_key(self):
        self.assertEqual(run(self.store, "copy", "nope")[0], 1)


if __name__ == "__main__":
    unittest.main()
