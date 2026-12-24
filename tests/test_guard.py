"""Keys that ask first (allow.py), what used them (log.py), the commit hook, and
how long a key is valid."""

import datetime as dt
import json
import os
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from helpers import SECRET, FakeStore, add, run

from keyslib import allow, files, log, model, nudge, remind
from keyslib.model import KeyringLocked, KeysError

HF = "hf_" + "aB3dE5gH7jK9mN1pQ2rS4tU6vW8xY0zAbC"


class Clean(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(self.enterContext(tempfile.TemporaryDirectory()))
        dirs = {v: os.path.join(self.tmp, v.lower()) for v in ("XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_CONFIG_HOME")}
        os.mkdir(dirs["XDG_RUNTIME_DIR"], 0o700)
        self.enterContext(mock.patch.dict(os.environ, dirs))
        for name in (*nudge.AGENTS, nudge.PANEL):
            os.environ.pop(name, None)
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter", "--project", "inkling")


class ExpiryTest(Clean):
    TODAY = dt.date(2026, 12, 24)

    def test_how_long_or_until_when(self):
        with open(os.path.join(os.path.dirname(__file__), "expiries.json"), encoding="utf-8") as f:
            cases = json.load(f)
        for text, wanted in cases["ok"].items():
            self.assertEqual(model.validate_expiry(text, self.TODAY), wanted, text)
        for text in cases["bad"]:
            with self.assertRaises(KeysError, msg=text):
                model.validate_expiry(text, self.TODAY)

    def test_the_end_of_a_month(self):
        self.assertEqual(model.validate_expiry("1m", dt.date(2027, 1, 31)), "2027-02-28")
        self.assertEqual(model.validate_expiry("1y", dt.date(2028, 2, 29)), "2029-02-28")

    def test_add_and_edit(self):
        want = (dt.date.today() + dt.timedelta(days=90)).isoformat()
        self.assertEqual(run(self.store, "edit", "openrouter", "--expires", "90d").code, 0)
        self.assertEqual(self.store.get("openrouter")["expires"], want)
        run(self.store, "edit", "openrouter", "--expires", "never")
        self.assertNotIn("expires", self.store.get("openrouter"))
        r = run(self.store, "add", "hf-main", "--expires", "90d", stdin=HF + "\n")
        self.assertIn("Expires on " + want, r.out)
        r = run(self.store, "edit", "openrouter", "--expires", "soon")
        self.assertEqual(r.code, 1)
        self.assertIn("90d", r.err)

    def test_a_key_typed_as_the_expiry_isnt_repeated(self):
        r = run(self.store, "edit", "openrouter", "--expires", SECRET)
        self.assertEqual(r.code, 1)
        self.assertNotIn(SECRET[-10:], r.out + r.err)


class AskTest(Clean):
    def setUp(self):
        super().setUp()
        run(self.store, "edit", "openrouter", "--ask")
        self.sent, self.clock = [], 1000.0
        self.enterContext(mock.patch.object(allow, "WAIT", 60))
        self.reply = None

    def send(self, title, body, **options):
        self.sent.append((title, body, options))
        return True

    def sleep(self, seconds):
        self.clock += seconds
        if self.reply and self.sent:
            label, self.reply = self.reply, None
            argv = dict(self.sent[-1][2]["actions"])[label]
            allow.answer(*argv[2:], now=self.now)

    def now(self):
        return self.clock

    def ask(self, program="python"):
        allow.ask(model.entries(self.store), ["openrouter"], program, send=self.send, sleep=self.sleep, now=self.now)

    def test_allowed_for_ten_minutes(self):
        self.reply = "Allow"
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.ask()
        self.assertEqual(self.sent[0][0], "Claude Code wants to use openrouter")
        self.clock += 9 * 60
        self.ask()
        self.assertEqual(len(self.sent), 1)
        self.clock += 2 * 60
        with self.assertRaises(KeysError):
            self.ask()
        self.assertEqual(len(self.sent), 2)

    def test_refused_then_not_asked_again_at_once(self):
        self.reply = "Refuse"
        for _ in range(3):
            with self.assertRaisesRegex(KeysError, "said no"):
                self.ask()
        self.assertEqual(len(self.sent), 1)

    def test_no_answer(self):
        with self.assertRaisesRegex(KeysError, "didn't answer"):
            self.ask()
        with self.assertRaisesRegex(KeysError, "didn't answer"):
            self.ask()
        self.assertEqual(len(self.sent), 1)
        # A click that comes too late allows nothing.
        argv = dict(self.sent[0][2]["actions"])["Allow"]
        self.assertFalse(allow.answer(*argv[2:], now=self.now))

    def test_two_programs_share_one_question(self):
        threads_done = []
        real = {"send": self.send}

        def one():
            allow.ask(model.entries(self.store), ["openrouter"], "python", **real)
            threads_done.append(1)
        threads = [threading.Thread(target=one) for _ in range(4)]
        for t in threads:
            t.start()
        while not self.sent:
            pass
        self.assertTrue(allow.answer(*dict(self.sent[0][2]["actions"])["Allow"][2:]))
        for t in threads:
            t.join(5)
        self.assertEqual((len(threads_done), len(self.sent)), (4, 1))

    def test_locking_ends_it(self):
        self.reply = "Allow"
        self.ask()
        allow.forget()
        with self.assertRaises(KeysError):
            self.ask()

    def test_only_the_question_that_was_asked(self):
        for argv in (["yes", "../../x", "1"], ["yes", "0" * 16, "1"], ["maybe", "0" * 16, "1"]):
            self.assertFalse(allow.answer(*argv))

    def test_a_program_name_cant_put_markup_in_the_notification(self):
        self.reply = "Allow"
        self.ask("<img src=x>")
        self.assertIn("a program", self.sent[0][1])
        self.assertNotIn("<", self.sent[0][1])

    def test_the_user_isnt_asked(self):
        for patch in (mock.patch.dict(os.environ, {nudge.PANEL: "1"}), mock.patch.object(allow, "may_prompt", lambda: True)):
            with patch:
                self.ask()
        self.assertEqual(self.sent, [])

    def test_nothing_is_read_when_refused(self):
        nobody = (lambda *a, **k: False, *allow.ask.__defaults__[1:])
        with mock.patch.object(allow.ask, "__defaults__", nobody), mock.patch("os.execvpe") as execvpe:
            for argv in (["run", "inkling", "--", "true"], ["env", "inkling"], ["copy", "openrouter"]):
                r = run(self.store, *argv)
                self.assertEqual(r.code, 1, argv)
                self.assertIn("asks the user first", r.err)
        execvpe.assert_not_called()
        self.assertEqual(self.store.secret_reads, [])
        self.assertEqual([e.get("refused") for e in log.read()], [True] * 3)

    def test_a_program_cant_turn_it_off(self):
        r = run(self.store, "edit", "openrouter", "--no-ask")
        self.assertEqual(r.code, 1)
        self.assertEqual(self.store.get("openrouter")["ask"], "1")
        with mock.patch.dict(os.environ, {nudge.PANEL: "1"}):
            self.assertEqual(run(self.store, "edit", "openrouter", "--no-ask").code, 0)
        self.assertNotIn("ask", self.store.get("openrouter"))

    def test_replacing_or_renaming_keeps_it(self):
        run(self.store, "add", "openrouter", "--force")
        run(self.store, "edit", "openrouter", "--rename", "or-main")
        self.assertEqual(self.store.get("or-main")["ask"], "1")
        self.assertTrue(json.loads(run(self.store, "list", "--json").out)[0]["ask"])
        self.assertIn("asks first", run(self.store, "list").out)

    def test_the_buttons_as_omarchy_takes_them(self):
        ran = []
        with mock.patch("shutil.which", lambda n: "/bin/" + n if n.startswith("omarchy") else None):
            remind.notify("t", "b", run=lambda argv, **k: ran.append(argv) or mock.Mock(returncode=0),
                          actions=[("Allow", ["keys", "_allow", "yes"]), ("Refuse", ["keys", "_allow", "no"])])
        self.assertEqual(ran[0][-10:], ["t", "b", "--action", "Allow", "keys", "_allow", "yes", "--action", "Refuse",
                                       "keys", "_allow", "no"][-10:])
        with mock.patch("shutil.which", lambda n: "/bin/" + n if n == "notify-send" else None):
            self.assertFalse(remind.notify("t", "b", run=ran.append, actions=[("Allow", ["x"])]))


class LogTest(Clean):
    def use(self, *command):
        with mock.patch("os.execvpe"):
            return run(self.store, "run", "inkling", "--", *command)

    def test_what_is_written_down(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.use("/usr/bin/python", "train.py", "--token", "hunter2")
        [e] = log.read()
        self.assertEqual((e["did"], e["keys"], e["by"], e["program"], e["folder"]),
                         ("run", ["openrouter"], "Claude Code", "python", os.getcwd()))
        with open(log.path()) as f:
            self.assertNotIn("hunter2", f.read())
        self.assertEqual(os.stat(log.path()).st_mode & 0o777, 0o600)
        out = run(self.store, "log").out
        self.assertIn("Claude Code ran python", out)
        self.assertIn("today", out)
        self.assertIn("Nothing yet for other", run(self.store, "log", "other").out)
        self.assertEqual(json.loads(run(self.store, "log", "openrouter", "--json").out), [e])

    def test_a_dry_run_uses_nothing(self):
        run(self.store, "run", "inkling", "--dry-run", "--", "true")
        self.assertEqual(log.read(), [])

    def test_off_on_and_clear(self):
        run(self.store, "log", "--off")
        self.use("true")
        self.assertEqual(log.read(), [])
        self.assertIn("It's off", run(self.store, "log").out)
        run(self.store, "log", "--on")
        self.use("true")
        self.assertEqual(len(log.read()), 1)
        run(self.store, "log", "--clear")
        self.assertEqual(log.read(), [])

    def test_it_stays_small_and_survives_damage(self):
        with mock.patch.object(log, "MAX_BYTES", 2000):
            for i in range(60):
                log.record("run", ["k%d" % i], "true")
            self.assertLess(os.path.getsize(log.path()), 2300)
            self.assertEqual(log.read()[-1]["keys"], ["k59"])
        with open(log.path(), "a") as f:
            f.write('{"at": 1}\nnot json\n[]\n{"at":"x","keys":[]}\n')
        log.record("run", ["last"], "true")
        self.assertEqual(log.read()[-1]["keys"], ["last"])
        self.assertEqual(run(self.store, "log").code, 0)

    def test_a_disk_that_cant_be_written_stops_nothing(self):
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": "/proc/nope"}):
            self.assertEqual(self.use("true").code, 0)

    def test_escape_codes_in_a_folder_name(self):
        with mock.patch("os.getcwd", return_value="/x/\x1b[2J"):
            log.record("run", ["openrouter"], "true")
        self.assertNotIn("\x1b", run(self.store, "log").out)


class HookTest(Clean):
    def setUp(self):
        super().setUp()
        self.repo = os.path.join(self.tmp, "repo")
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(HOME=self.tmp, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null", GIT_AUTHOR_NAME="t",
                   GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
        self.enterContext(mock.patch.dict(os.environ, env, clear=True))
        self.git("init", "-q", self.repo, cwd=self.tmp)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)

    def git(self, *argv, cwd=None, code=0):
        r = subprocess.run(["git", *argv], cwd=cwd or self.repo, capture_output=True, text=True)
        self.assertEqual(r.returncode, code, r.stderr)
        return r.stdout + r.stderr

    def write(self, name, text):
        os.makedirs(os.path.dirname(os.path.join(self.repo, name)), exist_ok=True)
        with open(os.path.join(self.repo, name), "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode())
        self.git("add", "-f", "--", name)

    def staged(self):
        return run(self.store, "scan", "--staged")

    def test_a_saved_key_and_an_unsaved_one(self):
        self.write("a b/é.py", "x = 1\nkey = '%s'\n" % SECRET)
        self.write("c.py", "hf = '%s'\n" % HF)
        r = self.staged()
        self.assertEqual(r.code, 1)
        self.assertIn("a b/é.py line 2  openrouter", r.err)
        self.assertIn("c.py line 1  an unsaved HuggingFace key", r.err)
        self.assertNotIn(SECRET, r.out + r.err)
        self.assertNotIn(HF, r.out + r.err)
        self.assertEqual(len(json.loads(run(self.store, "scan", "--staged", "--json").out)["findings"]), 2)

    def test_what_is_staged_not_what_is_on_disk(self):
        self.write("a.py", "key = '%s'\n" % SECRET)
        with open("a.py", "w") as f:
            f.write("clean\n")
        self.assertEqual(self.staged().code, 1)
        self.git("add", "a.py")
        self.assertEqual(self.staged().code, 0)
        with open("a.py", "w") as f:
            f.write(SECRET)
        self.assertEqual(self.staged().code, 0)

    def test_a_key_already_committed_isnt_news(self):
        self.write("a.py", "key = '%s'\n" % SECRET)
        self.git("commit", "-qm", "oops")
        self.write("a.py", "key = '%s'\nmore\n" % SECRET)
        self.assertEqual(self.staged().code, 0)
        self.write("a.py", "key = '%s'\nhf = '%s'\n" % (SECRET, HF))
        r = self.staged()
        self.assertEqual(r.code, 1)
        self.assertNotIn("openrouter", r.err)

    def test_a_saved_key_in_a_binary(self):
        self.write("db.sqlite", b"\0\1\2" + SECRET.encode() + b"\0")
        self.assertEqual(self.staged().code, 1)

    def test_a_deleted_file_and_an_empty_commit(self):
        self.write("a.py", SECRET)
        self.git("commit", "-qm", "oops")
        self.git("rm", "-q", "a.py")
        self.assertEqual(self.staged().code, 0)

    def test_locked_it_still_knows_the_formats(self):
        self.write("c.py", HF)
        with mock.patch.object(self.store, "list", side_effect=KeyringLocked()):
            r = self.staged()
        self.assertEqual(r.code, 1)
        self.assertIn("locked", r.err)

    def test_outside_a_repo(self):
        os.chdir(self.tmp)
        self.assertEqual(self.staged().code, 1)
        self.assertEqual(run(self.store, "hook", "install").code, 1)

    def test_the_hook_stops_a_real_commit(self):
        launcher = os.path.join(self.tmp, "it's keys")
        with open(launcher, "w") as f:
            f.write('#!/bin/sh\necho "ran $*" >&2\ncd "$(git rev-parse --show-toplevel)" || exit 9\n'
                    '! git diff --cached | grep -q STOP\n')
        os.chmod(launcher, 0o755)
        with mock.patch.object(files, "LAUNCHER", launcher):
            self.assertEqual(run(self.store, "hook", "status").code, 1)
            self.assertEqual(run(self.store, "hook", "install").code, 0)
            self.assertEqual(run(self.store, "hook", "install").code, 0)
            self.assertEqual(run(self.store, "hook", "status").code, 0)
        self.write("a", "STOP")
        self.assertIn("ran scan --staged", self.git("commit", "-qm", "x", code=1))
        self.git("commit", "-qm", "x", "--no-verify")
        os.unlink(launcher)
        self.write("b", "STOP")
        self.assertIn("wasn't searched", self.git("commit", "-qm", "gone"))
        self.assertEqual(run(self.store, "hook", "uninstall").code, 0)
        self.assertFalse(os.path.lexists(".git/hooks/pre-commit"))

    def test_the_real_launcher_during_a_commit(self):
        """`git commit -a` gives its hooks another index: that's the one to read."""
        run(self.store, "hook", "install")
        self.write("a.py", "clean")
        env = {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent", "XDG_DATA_HOME": os.path.join(self.tmp, "data")}
        with mock.patch.dict(os.environ, env):
            r = subprocess.run(["git", "commit", "-qm", "first"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            with open("a.py", "w") as f:
                f.write(HF)
            r = subprocess.run(["git", "commit", "-aqm", "second"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("a.py line 1  an unsaved HuggingFace key", r.stderr)

    def test_someone_elses_hook_is_left_alone(self):
        path = ".git/hooks/pre-commit"
        os.makedirs(".git/hooks", exist_ok=True)
        with open(path, "w") as f:
            f.write("#!/bin/sh\nmake lint\n")
        r = run(self.store, "hook", "install")
        self.assertEqual(r.code, 1)
        self.assertIn("keys scan --staged || exit 1", r.err)
        run(self.store, "hook", "uninstall")
        with open(path) as f:
            self.assertEqual(f.read(), "#!/bin/sh\nmake lint\n")
        with open(path, "a") as f:
            f.write("keys scan --staged || exit 1\n")
        self.assertIn("Already on", run(self.store, "hook", "install").out)

    def test_hooks_kept_elsewhere(self):
        self.git("config", "core.hooksPath", ".husky")
        r = run(self.store, "hook", "install")
        self.assertEqual(r.code, 1)
        self.assertIn("core.hooksPath", r.err)
        self.assertFalse(os.path.exists(".husky"))


if __name__ == "__main__":
    unittest.main()
