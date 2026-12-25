"""No command leaks a secret.

A canary secret is saved, then every command runs, error paths included,
with every process it launches recorded. The test fails if any 8-character
piece of the secret shows up in stdout, stderr, a process's argv (which any
user can read in `ps`), or a file other than the .env it was asked to write.

Where a secret is meant to go, it's checked that it goes there: the
environment of the command `keys run` becomes, a holder's stdin, the .env.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from helpers import FakeStore, MovableStore, add, run

from keyslib import cli, clipboard, inject, omarchy, sysclip

BODY = "LEAKCANARY0123456789abcdef9k2c"
CANARY = "sk-or-v1-" + BODY
CANARY_HF = "hf_" + BODY[::-1] + "Zq"


def pieces(secret, size=8):
    """Every 8-character window of the secret's random part. The masked hint
    shows a short prefix and the last 4 characters, never 8 in a row."""
    body = secret.split("-")[-1] if secret.startswith("sk-") else secret[3:]
    return {body[i:i + size] for i in range(len(body) - size + 1)}


FORBIDDEN = pieces(CANARY) | pieces(CANARY_HF)
REAL_POPEN = subprocess.Popen


class Recorder:
    """Records every process started; runs git for real, anything else as a
    harmless `cat` so nothing touches the real clipboard or shell."""

    def __init__(self):
        self.argvs = []
        self.stdins = []
        recorder = self

        class Popen(REAL_POPEN):
            def __init__(self, args, *a, **k):
                recorder.argvs.append([str(x) for x in args])
                if args[0] != "git":
                    args = ["sh", "-c", "cat >/dev/null"]
                super().__init__(args, *a, **k)

            def communicate(self, input=None, timeout=None):
                if input:
                    recorder.stdins.append(input)
                return super().communicate(input, timeout)

        self.Popen = Popen


class LeakTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(os.path.realpath(self.tmp.name), "inkling")
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        with open(os.path.join(self.repo, ".gitignore"), "w") as f:
            f.write(".env\n")
        self.cwd = os.getcwd()
        os.chdir(self.repo)
        self.recorder = Recorder()
        self.execs = []
        patches = [
            mock.patch("subprocess.Popen", self.recorder.Popen),
            mock.patch("os.execvpe", lambda f, argv, env: self.execs.append((list(argv), dict(env)))),
            mock.patch.object(omarchy, "socket_path", return_value=None),  # no real shell
            mock.patch.object(sysclip, "HISTORY", os.path.join(self.tmp.name, "history.json")),
            mock.patch.dict(os.environ, {"HOME": os.path.join(self.tmp.name, "home")}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter", "--project", "inkling", secret=CANARY)
        add(self.store, "hf-main", "HuggingFace", "--project", "inkling", secret=CANARY_HF)
        self.outputs = []

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def keys(self, *argv, stdin=""):
        r = run(self.store, *argv, stdin=stdin)
        self.outputs.append((" ".join(argv), r.out + r.err))
        return r

    def assert_no_leak(self, label, text):
        found = sorted(p for p in FORBIDDEN if p in text)
        self.assertEqual(found, [], "%s leaked a piece of the secret: %s" % (label, found))

    def check_everything(self):
        for label, text in self.outputs:
            self.assert_no_leak("`keys %s` output" % label, text)
        for argv in self.recorder.argvs + [argv for argv, _ in self.execs]:
            self.assert_no_leak("the argv of %s" % argv[:3], " ".join(argv))
        places = [self.tmp.name] + [os.environ[v] for v in ("XDG_STATE_HOME", "XDG_CONFIG_HOME") if v in os.environ]
        for folder, _, files in (step for place in places for step in os.walk(place)):
            if ".git" in folder.split(os.sep):
                continue
            for name in files:
                if name in (".env", ".bash_history") or not os.path.isfile(os.path.join(folder, name)):
                    continue
                with open(os.path.join(folder, name), errors="replace") as f:
                    self.assert_no_leak("the file %s" % name, f.read())

    def test_every_command(self):
        k = self.keys
        k("list"), k("list", "--json"), k("ls", "--project", "inkling")
        k("vars"), k("vars", "--json"), k("vars", "inkling"), k("projects"), k("projects", "--json")
        k("edit", "openrouter", "--add-project", "detector", "--expires", "2027-01-01")
        k("edit", "openrouter", "--rename", "or-main"), k("edit", "or-main", "--rename", "openrouter")
        k("init"), k("init", "--key", "openrouter=JUDGE_API_KEY")
        k("run", "--dry-run", "--", "python", "train.py")
        k("run", "--dry-run", "--mask", "--", "true")  # what it hides: test_mask.py
        k("run", "--", "python", "train.py")
        k("run", "--dry-run", "--key", "openrouter", "--", "true")
        k("run", "--key", "openrouter=OTHER_API_KEY", "--", "true")
        k("edit", "hf-main", "--ask"), k("run", "--", "python"), k("copy", "hf-main"), k("edit", "hf-main", "--no-ask")
        with mock.patch.dict(os.environ, {"KEYS_PANEL": "1"}):
            k("edit", "hf-main", "--no-ask", "--expires", "90d")
        k("run", "--", "python", CANARY), k("run", "--", CANARY)
        del self.execs[-2:]  # it was typed there
        k("copy", CANARY), k("copy", CANARY_HF)  # in the place of a name
        k("log"), k("log", "openrouter", "--json"), k("hook", "status"), k("hook", "install"), k("hook", "uninstall")
        with open("staged.txt", "w") as f:
            f.write("a = '%s'\nb = '%s'\n" % (CANARY, CANARY_HF))
        subprocess.run(["git", "add", "staged.txt"], check=True)
        assert k("scan", "--staged").code == 1 and k("scan", "--staged", "--json").code == 1
        subprocess.run(["git", "rm", "-qf", "staged.txt"], check=True)
        k("env", "--dry-run"), k("env"), k("env", "--remove"), k("env", "inkling")
        k("skill", "install"), k("skill", "status"), k("skill", "uninstall"), k("lock", "--after", "2h"), k("doctor"), k("doctor", "--json")
        k("_complete", "names"), k("_complete", "projects"), k("--version")
        # keys check, against a provider whose error page echoes the key back.
        from keyslib import check as checks
        from test_health import answer
        echo = ("bad key: " + CANARY).encode()
        with mock.patch.object(checks, "_connection", answer(401, echo, [("X-Key", CANARY)])):
            k("check"), k("check", "openrouter", "--json")
            k("rotate", "openrouter", stdin=CANARY + "9\n")  # refused
        with mock.patch.object(checks, "_connection", answer(200, echo, [("X-Key", CANARY)])):
            os.makedirs("old")
            with open("old/.env", "w") as f:
                f.write("A=%s\n" % CANARY)
            k("rotate", "openrouter", stdin=CANARY + "9\n"), k("rotate", "openrouter", stdin=CANARY + "\n")
            k("rotate", "openrouter", stdin=CANARY_HF + "\n"), k("rotate", "openrouter", stdin=CANARY + "\n")
        k("rotate"), k("rotate", "--json"), k("rotate", CANARY), k("rotate", CANARY, "--done"), k("rotate", "openrouter", "--done")
        k("check", "--providers"), k("remind"), k("remind", "now"), k("remind", "--json"), k("list", "--json")
        with open(checks.state_path()) as f:
            self.assert_no_leak("checks.json", f.read())
        for command in ("add", "list", "copy", "edit", "run", "env", "init", "import", "scan", "vars", "check", "rotate", "remind",
                        "skill", "doctor", "rm", "log", "hook"):
            k(command, "--help")
        with mock.patch.object(clipboard, "copy") as copy:
            k("copy", "openrouter")
        copy.assert_called_once()
        self.assertEqual(copy.call_args[0][0], CANARY)  # handed over in memory, not argv
        k("rm", "hf-main", "-y")
        self.check_everything()
        # Where the secret is meant to go, it went.
        self.assertTrue(any(env.get("OPENROUTER_API_KEY") == CANARY for _, env in self.execs))
        with open(os.path.join(self.repo, ".env")) as f:
            self.assertIn(CANARY, f.read())

    def test_error_paths(self):
        k = self.keys
        k("add", "openrouter", "--provider", "X", stdin=CANARY + "\n")          # exists
        k("add", "new", "--provider", "X", stdin="sk-or " + CANARY + "\n")       # whitespace
        k("add", "new", "--provider", "<b>", stdin=CANARY + "\n")                # bad provider
        k("add", "new", "--expires", "tomorrow", stdin=CANARY + "\n")            # bad date
        k("add", stdin="sk-" + BODY + "\n")                                      # unknown provider, no tty
        k("copy", "nope"), k("edit", "nope", "--provider", "X"), k("rm", "nope", "-y")
        k("run", "nope", "--", "true"), k("env", "nope"), k("init", "--key", "nope")
        with open(".keys", "w") as f:
            f.write("OPENROUTER_API_KEY=" + CANARY + "\n")                       # a pasted secret
        k("run", "--", "true"), k("vars"), k("env", "--dry-run")
        os.unlink(".keys")
        self.check_everything()

    def test_import(self):
        k = self.keys
        k("rm", "hf-main", "-y")  # so the HF key is new to the keyring, and saved by import
        os.makedirs("svc")
        env = os.path.join("svc", ".env")
        with open(env, "w") as f:
            f.write("DEBUG=1\nOPENROUTER_API_KEY=%s\nHF_TOKEN=%s\nALSO=%s\n" % (CANARY, CANARY_HF, CANARY_HF))
        k("import", env, "--dry-run"), k("import", env)                     # no tty, no --yes
        k("import", env, "--yes"), k("import", env, "--move", "--yes"), k("import", env)
        k("import", "--help"), k("import", "missing.env")
        self.assertEqual(self.store.items["huggingface"][1], CANARY_HF)
        with open(env) as f:
            self.assertEqual(f.read(), "DEBUG=1\n")  # the values left the file
        self.check_everything()

    def test_scan(self):
        k = self.keys
        os.makedirs("svc")
        with open(os.path.join("svc", ".env"), "w") as f:
            f.write("OPENROUTER_API_KEY=%s\nHF_TOKEN=%s\n" % (CANARY, CANARY_HF))
        home = os.environ["HOME"]
        os.makedirs(home, exist_ok=True)
        with open(os.path.join(home, ".bash_history"), "w") as f:
            f.write("export HF_TOKEN=%s\ncurl -H 'Authorization: Bearer %s'\n" % (CANARY_HF, CANARY))
        with mock.patch.dict(os.environ, {"HISTFILE": ""}):
            r = k("scan")
            k("scan", "--json"), k("scan", "svc"), k("scan", "--no-history"), k("scan", "--help")
        self.assertEqual(r.code, 1)
        self.assertIn("openrouter", r.out)
        self.check_everything()

    def test_unencrypted_keyring(self):
        """Everything that looks at the keyring's own file, with keys in it."""
        folder = os.path.join(os.environ["HOME"], "data", "keyrings")
        os.makedirs(folder)
        path = os.path.join(folder, "login.keyring")
        with open(path, "w") as f:
            f.write("[keyring]\n\n[1]\nsecret=%s\n\n[1:attribute0]\nname=xdg:schema\ntype=string\n"
                    "value=dev.keypaa.keys\n\n[2]\nsecret=%s\n" % (CANARY, CANARY_HF))
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.dirname(folder)}):
            r = self.keys("doctor")
            self.assertIn("no password", r.out)
            self.keys("doctor", "--json"), self.keys("_atrest"), self.keys("_installed")
            self.assertIn("keyring itself", self.keys("scan", os.environ["HOME"]).out)
            self.keys("scan", folder, "--json")
            self.keys("add", "more", "--provider", "OpenAI", stdin=CANARY + "\n")
        os.unlink(path)  # the test's own copy; everything else must be clean
        self.check_everything()

    def test_encrypt(self):
        self.store = MovableStore()
        add(self.store, "openrouter", "OpenRouter", secret=CANARY)
        add(self.store, "hf-main", "HuggingFace", secret=CANARY_HF)
        folder = os.path.join(os.environ["HOME"], "data", "keyrings")
        os.makedirs(folder)
        with open(os.path.join(folder, "login.keyring"), "w") as f:
            f.write("[keyring]\n")
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": os.path.dirname(folder)}):
            self.assertIn("2 keys to move", self.keys("encrypt", "--dry-run").out)
            self.keys("encrypt")  # not a terminal
            make = self.store.create_encrypted

            def create():
                with open(os.path.join(folder, "API_keys.keyring"), "wb") as f:
                    f.write(b"GnomeKeyring\n\r\0\n")
                return make()
            with mock.patch.object(self.store, "create_encrypted", create):
                r = self.keys("encrypt", "--yes")
            self.assertIn("Removed the unencrypted originals", r.out, r.err)
            self.keys("encrypt"), self.keys("unlock"), self.keys("encrypt", "--help"), self.keys("unlock", "--help")
        self.check_everything()

    def test_password_window(self):
        self.store = MovableStore()
        for command in (("_unlock",), ("_unlock", "gnome"), ("_create",), ("_new",)):
            for typed in (CANARY, "right " + CANARY, CANARY * 200, CANARY + "\0"):
                stdin = mock.Mock(buffer=io.BytesIO(typed.encode()), isatty=lambda: False)
                out, err = io.StringIO(), io.StringIO()
                with mock.patch("sys.stdin", stdin), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    cli.main(list(command), store=self.store)
                self.outputs = getattr(self, "outputs", []) + [out.getvalue() + err.getvalue()]
        for text in self.outputs:
            self.assertFalse(any(CANARY[i:i + 8] in text for i in range(len(CANARY) - 7)), "leaked")

    def test_add_from_clipboard(self):
        with mock.patch.object(sysclip, "read", return_value=CANARY), \
                mock.patch.object(omarchy, "forget", return_value=1), \
                mock.patch.object(omarchy, "restore_previous", return_value=False):
            self.keys("_sniff")
            self.keys("add", "-c", "--project", "inkling")
            self.keys("add", "-c", "--expect-hint", "sk-…0000")                  # clipboard changed
        self.check_everything()
        self.assertEqual(json.loads(self.outputs[0][1])["hint"], "sk-…9k2c")

    def test_clipboard_holder(self):
        """`keys copy`'s holder: the secret goes to wl-copy over stdin only."""
        written = []

        class FakeCopier:
            def __init__(self, args, **k):
                self.args = args
                self.stdin = mock.Mock(write=written.append)

            def wait(self, timeout=None):
                raise subprocess.TimeoutExpired(self.args, timeout)

            terminate = kill = lambda self: None
            poll = lambda self: None

        launched = []

        def fake_popen(args, **k):
            launched.append(list(args))
            return FakeCopier(args, **k)

        with mock.patch("sys.stdin", mock.Mock(buffer=io.BytesIO(CANARY.encode()))), \
                mock.patch("subprocess.Popen", fake_popen), \
                mock.patch("subprocess.run", lambda args, **k: launched.append(list(args))), \
                mock.patch.object(omarchy, "restore_previous", return_value=False):
            clipboard.hold(30)
        for argv in launched:
            self.assert_no_leak("the argv of %s" % argv[:2], " ".join(argv))
        self.assertEqual(written, [CANARY.encode()])
        self.assertIn("--sensitive", launched[0])

    def test_history_cleanup_sends_the_key_over_the_socket_only(self):
        sent = []
        with mock.patch.object(omarchy, "socket_path", return_value="/fake.sock"), \
                mock.patch.object(sysclip, "load_history", return_value=[{"type": "text", "text": CANARY}]), \
                mock.patch("socket.socket") as sock, \
                mock.patch.object(sysclip, "in_history", return_value=False), \
                mock.patch.object(sysclip, "read", return_value=CANARY):
            conn = sock.return_value.__enter__.return_value
            conn.sendall.side_effect = sent.append
            conn.recv.side_effect = lambda n: b"OK\x1fok\x1e"
            sysclip.scrub(CANARY)
        self.assertTrue(any(CANARY.encode() in m for m in sent))   # it went to the shell...
        for argv in self.recorder.argvs:                           # ...and never into argv
            self.assert_no_leak("the argv of %s" % argv[:3], " ".join(argv))


if __name__ == "__main__":
    unittest.main()
