"""Weak passwords refused, and nothing of ours in a crash dump."""

import io
import json
import os
import resource
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import ROOT

from keyslib import cmd_encrypt, memory, newpassword, strength


class StrengthTest(unittest.TestCase):
    def test_the_same_answers_as_the_window(self):
        with open(ROOT / "tests" / "passwords.json", encoding="utf-8") as f:
            for typed, why in json.load(f):
                self.assertEqual(strength.weakness(typed), why, typed)
        self.assertEqual(strength.weakness("ab" * 2048), "easy")

    @unittest.skipUnless(shutil.which("qml6"), "needs qml6")
    def test_the_same_answers_in_qt(self):
        """Not Node's: Qt's own JavaScript treats emoji differently."""
        cases = (ROOT / "tests" / "passwords.json").read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "check.qml")
            with open(path, "w", encoding="utf-8") as f:
                f.write('import QtQuick\nimport "file://%s/Model.js" as Model\nItem { Component.onCompleted: {\n'
                        'var bad = %s.filter(function(c) { return Model.strength(c[0]).why !== c[1] })\n'
                        'console.log("BAD " + JSON.stringify(bad)); Qt.quit() } }\n' % (ROOT, cases))
            out = subprocess.run(["qml6", path], env=dict(os.environ, QT_QPA_PLATFORM="offscreen",
                                                            QT_FORCE_STDERR_LOGGING="1"), timeout=30,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True).stdout
        self.assertIn("BAD []", out)

    def test_the_same_lists_as_the_window(self):
        source = (ROOT / "Model.js").read_text(encoding="utf-8")
        for name in ("WORDS", "ROWS", "FAMOUS"):
            listed = source.split("var %s = [" % name)[1].split("]")[0]
            self.assertEqual(tuple(json.loads("[%s]" % listed)), getattr(strength, name))
        self.assertIn("var LENGTH = %d\nvar PIECES = %d\n" % (strength.LENGTH, strength.PIECES), source)

    def test_refused_whatever_the_window_let_through(self):
        for mode in ("_new", "_create"):
            store = mock.Mock()
            with mock.patch("sys.stdin", mock.Mock(buffer=io.BytesIO(b"passwordpassword"))), \
                    mock.patch.object(newpassword, "deliver") as deliver, \
                    mock.patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(cmd_encrypt.with_typed_password(store, mode), 3)
            self.assertIn("easy to guess", err.getvalue())
            deliver.assert_not_called()
            store.create_with.assert_not_called()

    def test_an_old_short_password_still_unlocks(self):
        store = mock.Mock(open_with=lambda p: p == "short")
        with mock.patch("sys.stdin", mock.Mock(buffer=io.BytesIO(b"short"))):
            self.assertEqual(cmd_encrypt.with_typed_password(store, "_unlock"), 0)

    def test_in_a_terminal(self):
        typed = iter(["short", "passwordpassword", "velvet tractor ninth", "velvet tractor nine",
                      "velvet tractor ninth", "velvet tractor ninth"])
        with mock.patch.object(newpassword.window, "ask", return_value=None), \
                mock.patch("getpass.getpass", lambda prompt: next(typed)), \
                mock.patch("sys.stdin", mock.Mock(isatty=lambda: True)), \
                mock.patch("sys.stderr", io.StringIO()) as err:
            self.assertEqual(newpassword.ask(), "velvet tractor ninth")
        self.assertIn("too short", err.getvalue())
        self.assertIn("too easy", err.getvalue())


class MemoryTest(unittest.TestCase):
    def test_no_dump_of_keys(self):
        """The kernel gives a process that can't be dumped to root."""
        keys = subprocess.Popen([sys.executable, str(ROOT / "bin" / "keys"), "_unlock"], stdin=subprocess.PIPE,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                env=dict(os.environ, DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent"))
        plain = subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if os.stat("/proc/%d/environ" % keys.pid).st_uid != os.getuid() or keys.poll() is not None:
                    break
                __import__("time").sleep(0.01)
            self.assertEqual(os.stat("/proc/%d/environ" % keys.pid).st_uid, 0)
            self.assertEqual(os.stat("/proc/%d/environ" % plain.pid).st_uid, os.getuid())
            with self.assertRaises(PermissionError):
                open("/proc/%d/environ" % keys.pid, "rb").read()
        finally:
            for p in (keys, plain):
                p.kill()
                p.communicate()

    def test_what_keys_run_starts_is_the_users(self):
        code = ("import os, sys; sys.path.insert(0, %r)\nfrom keyslib import memory\nmemory.private()\n"
                "os.execv(sys.executable, [sys.executable, '-c', 'import os; print(os.stat(\"/proc/self/environ\").st_uid)'])"
                % str(ROOT))
        out = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, check=True).stdout
        self.assertEqual(int(out), os.getuid())

    def test_the_helper_holding_a_copied_key(self):
        code = "import resource; print(resource.getrlimit(resource.RLIMIT_CORE))"
        out = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, check=True,
                             preexec_fn=memory.no_dump_after_exec).stdout
        self.assertEqual(out.strip(), "(0, 0)")
        self.assertIsNotNone(resource.RLIMIT_CORE)


if __name__ == "__main__":
    unittest.main()
