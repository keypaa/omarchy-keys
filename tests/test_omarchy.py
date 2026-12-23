"""Removing a key from Omarchy's clipboard history, against a fake shell.

The fake speaks the shell's socket protocol and implements the clipboard
manager's setFilter / removeDisplayIndex / copyIndex the way Clipboard.qml
does: rows are the entries whose text contains the filter, at most 50.
"""

import json
import os
import socket
import tempfile
import threading
import unittest
from unittest import mock

from keyslib import omarchy, sysclip, window

KEY = "sk-or-v1-0123456789abcdef0123456789abcdef"


class FakeShell:
    def __init__(self, folder, history):
        self.history_path = os.path.join(folder, "clipboard-history.json")
        self.history = list(history)
        self.filter = ""
        self.clipboard = None
        self.calls = []
        self.save()
        self.path = os.path.join(folder, "shell.sock")
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(8)
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def save(self):
        with open(self.history_path, "w") as f:
            json.dump(self.history, f)

    def rows(self):
        needle = self.filter.strip().lower()
        return [i for i, e in enumerate(self.history)
                if e.get("type") == "text" and needle in e["text"].lower()][:50]

    def serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                data = b""
                while not data.endswith(b"\x1e"):
                    data += conn.recv(4096)
                target, verb, plugin, method, arg = data[:-1].decode().split("\x1f")
                self.calls.append((method, arg))
                if method == "setFilter":
                    self.filter = arg
                elif method == "removeDisplayIndex":
                    del self.history[self.rows()[int(arg)]]
                    self.save()
                elif method == "copyIndex":
                    self.clipboard = self.history[self.rows()[int(arg)]]["text"]
                conn.sendall(b"OK\x1fok\x1e")

    def close(self):
        self.server.close()


class ForgetTest(unittest.TestCase):
    def start(self, history):
        self.tmp = tempfile.TemporaryDirectory()
        self.shell = FakeShell(self.tmp.name, history)
        patches = [mock.patch.object(omarchy, "socket_path", return_value=self.shell.path),
                   mock.patch.object(sysclip, "HISTORY", self.shell.history_path)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.shell.close)

    def texts(self):
        return [e.get("text", "<image>") for e in self.shell.history]

    def test_removes_only_exact_copies(self):
        self.start([
            {"type": "text", "text": KEY + "\n"},
            {"type": "image", "path": "/x.png"},
            {"type": "text", "text": "OPENROUTER_API_KEY=" + KEY},  # contains it: the user's text, kept
            {"type": "text", "text": "hello"},
            {"type": "text", "text": KEY},
        ])
        removed = omarchy.forget(KEY, self.shell.history_path)
        self.assertEqual(removed, 2)
        self.assertEqual(self.texts(), ["<image>", "OPENROUTER_API_KEY=" + KEY, "hello"])
        self.assertEqual(self.shell.filter, "")  # left as it found it

    def test_nothing_to_remove_makes_no_call(self):
        self.start([{"type": "text", "text": "hello"}])
        self.assertEqual(omarchy.forget(KEY, self.shell.history_path), 0)
        self.assertEqual(self.shell.calls, [])

    def test_restore_previous(self):
        self.start([{"type": "text", "text": "what I had before"}])
        with mock.patch.object(sysclip, "read", return_value=""):
            self.assertTrue(omarchy.restore_previous(KEY, self.shell.history_path))
        self.assertEqual(self.shell.clipboard, "what I had before")

    def test_never_restores_the_key(self):
        self.start([{"type": "text", "text": "export KEY=" + KEY}])
        self.assertFalse(omarchy.restore_previous(KEY, self.shell.history_path))
        self.assertIsNone(self.shell.clipboard)

    def test_no_shell(self):
        with mock.patch.object(omarchy, "socket_path", return_value=None), \
                tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump([{"type": "text", "text": KEY}], f)
        try:
            self.assertIsNone(omarchy.forget(KEY, f.name))
        finally:
            os.unlink(f.name)


class ScrubTest(unittest.TestCase):
    def test_leaves_a_newer_copy_alone(self):
        with mock.patch.object(sysclip, "read", return_value="something I copied since"), \
                mock.patch.object(omarchy, "forget", return_value=1), \
                mock.patch.object(omarchy, "restore_previous") as restore, \
                mock.patch.object(sysclip, "clear") as clear:
            self.assertEqual(sysclip.scrub(KEY), (1, "untouched"))
        restore.assert_not_called()
        clear.assert_not_called()

    def test_restores_when_the_key_is_still_there(self):
        with mock.patch.object(sysclip, "read", return_value=KEY), \
                mock.patch.object(omarchy, "forget", return_value=1), \
                mock.patch.object(omarchy, "restore_previous", return_value=True):
            self.assertEqual(sysclip.scrub(KEY), (1, "restored"))

    def test_clears_when_nothing_to_restore(self):
        with mock.patch.object(sysclip, "read", return_value=KEY), \
                mock.patch.object(omarchy, "forget", return_value=None), \
                mock.patch.object(omarchy, "restore_previous") as restore, \
                mock.patch.object(sysclip, "clear") as clear:
            self.assertEqual(sysclip.scrub(KEY), (None, "cleared"))
        restore.assert_not_called()  # the key may still be in the history
        clear.assert_called_once()


class PasswordWindowTest(unittest.TestCase):
    def ask(self, *answers):
        answers = list(answers)
        with mock.patch.object(omarchy, "request", lambda *a, **k: answers.pop(0) if answers else None):
            return window.ask("unlock", sleep=lambda s: None)

    def test_how_it_went(self):
        self.assertIs(self.ask("ok", "open", "open", "unlocked"), True)
        self.assertIs(self.ask("ok", "open", "cancelled"), False)
        self.assertIs(self.ask("ok", "open", None, "open", "failed"), False)
        self.assertIs(self.ask("ok", "open"), False)  # the shell went away

    def test_no_such_window(self):
        for answer in (None, "busy", "unknown"):  # no Omarchy, an older panel
            self.assertIsNone(self.ask(answer))


if __name__ == "__main__":
    unittest.main()
