"""keys rotate: the new key is tested before the old one goes, and what's left is remembered."""

import builtins
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from helpers import FakeStore, add, run
from test_health import FakeConnection, FakeResponse

from keyslib import check, cli, cmd_rotate, files, log, model, remind, sysclip

OLD = "sk-or-v1-" + "ab12cd34" * 8
NEW = "sk-or-v1-" + "9f8e7d6c" * 8


class RotateTest(unittest.TestCase):
    def setUp(self):
        for d in (os.environ["XDG_STATE_HOME"], os.environ["XDG_CONFIG_HOME"]):
            shutil.rmtree(d, ignore_errors=True)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = os.path.realpath(tmp.name)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.dir)
        FakeConnection.calls = []
        self.valid = {NEW: b'{"data": {"limit_remaining": 5}}', OLD: b"{}"}  # key -> the provider's answer
        for p in (mock.patch.object(check, "_connection", self.connect),
                  mock.patch.object(cmd_rotate, "open_page", side_effect=AssertionError("no browser here"))):
            p.start()
            self.addCleanup(p.stop)
        self.store = FakeStore()
        add(self.store, "or", "OpenRouter", "--project", "inkling", "--var", "MY_KEY", "--ask", "--expires", "90d", secret=OLD)

    def connect(self, host):
        c = FakeConnection(host)
        ask = c.request

        def request(method, path, headers):
            ask(method, path, headers)
            body = self.valid.get(headers["Authorization"][7:])
            if isinstance(body, OSError):
                raise body
            c.response = FakeResponse(401 if body is None else 200, body or b"")
        c.request = request
        return c

    def rotate(self, *argv, key=NEW):
        return run(self.store, "rotate", *argv, stdin=key + "\n")

    def person(self, *argv, typed="", answers=(), clipboard=None):
        """At a terminal. `answers`: to each question in turn, or a function to call for it."""
        answers, out, asked = list(answers), io.StringIO(), []

        def reply(question=""):
            asked.append(question)
            a = answers.pop(0)
            return a() if callable(a) else a
        tty = mock.Mock(isatty=lambda: True)
        with mock.patch("sys.stdin", tty), mock.patch.object(builtins, "input", reply), \
                mock.patch("getpass.getpass", lambda q="": typed), \
                mock.patch.object(sysclip, "read", lambda: clipboard), \
                mock.patch.object(sysclip, "scrub", return_value=(1, "cleared")) as scrub, \
                mock.patch.object(sysclip, "in_history", return_value=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = cli.main(["rotate", *argv], store=self.store)
        self.assertEqual(answers, [], "asked less than expected: %s" % out.getvalue())
        self.assertNotIn(NEW[-12:], out.getvalue() + "".join(asked))
        self.assertNotIn(OLD[-12:], out.getvalue() + "".join(asked))
        self.scrubbed = scrub.called
        return code, out.getvalue(), asked

    def test_tested_then_saved_with_its_details(self):
        r = self.rotate("or")
        self.assertEqual(r.code, 0, r.err)
        attrs, secret = self.store.items["or"]
        self.assertEqual(secret, NEW)
        self.assertEqual((attrs["project"], attrs["var"], attrs["ask"], attrs["hint"]), ("inkling", "MY_KEY", "1", model.mask(NEW)))
        self.assertNotIn("expires", attrs)  # the old key's
        self.assertIn("works, $5 left", r.out)
        self.assertIn("still works", r.out)  # the old one
        self.assertIn(cmd_rotate.PAGES["openrouter"], r.out)
        [p] = cmd_rotate.pending()
        self.assertEqual((p["name"], p["old"]), ("or", model.mask(OLD)))
        self.assertEqual(check.load_results()["or"]["status"], "ok")
        self.assertEqual(log.read()[-1]["did"], "rotate")
        with open(cmd_rotate.state_path()) as f:
            text = f.read()
        self.assertNotIn(OLD[-12:], text)

    def test_nothing_changes_unless_the_new_key_works(self):
        before = dict(self.store.items)
        del self.valid[NEW]
        for key, says in ((NEW, "wasn't accepted"), (OLD, "already has"), ("short", "doesn't look like"),
                          ("ghp_" + "a1B2" * 9, "from GitHub"), ("zz" * 20, "wasn't accepted"), ("", "empty")):
            r = self.rotate("or", key=key)
            self.assertEqual(r.code, 1, key)
            self.assertIn(says, r.err)
            if len(key) > 16:
                self.assertNotIn(key[-10:], r.out + r.err)
        self.valid[NEW] = OSError("down")
        r = self.rotate("or")
        self.assertIn("--no-check", r.err)
        self.assertEqual(self.store.items, before)
        self.assertEqual(cmd_rotate.pending(), [])
        self.assertEqual([c for c in FakeConnection.calls if "ghp_" in str(c)], [])  # never sent to another provider

    def test_a_key_saved_under_another_name(self):
        add(self.store, "or-2", "OpenRouter", secret=NEW)
        r = self.rotate("or")
        self.assertIn("already saved, as or-2", r.err)
        self.assertEqual(self.store.items["or"][1], OLD)

    def test_changed_while_it_was_tested(self):
        other = "sk-or-v1-" + "77aa" * 16

        def connect(host):
            self.store.items["or"] = (self.store.items["or"][0], other)
            return self.connect(host)
        with mock.patch.object(check, "_connection", connect):
            r = self.rotate("or")
        self.assertIn("changed meanwhile", r.err)
        self.assertEqual(self.store.items["or"][1], other)

    def test_a_failed_save_keeps_the_old_key(self):
        with mock.patch.object(self.store, "replace", side_effect=model.KeysError("the keyring said no")):
            r = self.rotate("or")
        self.assertEqual((r.code, self.store.items["or"][1]), (1, OLD))
        self.assertEqual(cmd_rotate.pending(), [])

    def test_expiry(self):
        self.valid[NEW] = b'{"data": {"expires_at": "2031-05-06T01:00:00Z"}}'
        self.rotate("or")
        self.assertEqual(self.store.items["or"][0]["expires"], "2031-05-06")
        self.valid[OLD] = b"{}"
        self.rotate("or", "--expires", "2030-01-01", key=OLD)  # what you say wins
        self.assertEqual(self.store.items["or"][0]["expires"], "2030-01-01")

    def test_no_check_and_unknown_provider_send_nothing(self):
        self.assertEqual(self.rotate("or", "--no-check").code, 0)
        add(self.store, "own", "MyService", secret="first" * 6)
        r = self.rotate("own", key="second" * 6)
        self.assertEqual(r.code, 0, r.err)
        self.assertIn("untested", r.out)
        self.assertIn("MyService's site", r.out)
        self.assertEqual(FakeConnection.calls, [])

    def test_at_a_terminal_to_the_end(self):
        env = os.path.join(self.dir, ".env")
        with open(env, "w") as f:
            f.write("A=1\r\nexport MY_KEY='%s'  # mine\nB=2" % OLD)
        code, out, asked = self.person("or", clipboard=NEW, answers=[
            "n",                                       # has the key already
            "y",                                       # put it in the .env
            "",                                        # says it's deleted, but it isn't
            lambda: self.valid.pop(OLD) and ""])       # now it is
        self.assertEqual(code, 0, out)
        with open(env, newline="") as f:
            self.assertEqual(f.read(), "A=1\r\nexport MY_KEY='%s'  # mine\nB=2" % NEW)
        self.assertEqual(os.stat(env).st_mode & 0o777, 0o600)
        self.assertTrue(self.scrubbed)
        self.assertIn("It still works; some", out)
        self.assertIn("All done", out)
        self.assertEqual(cmd_rotate.pending(), [])

    def test_at_a_terminal_later_and_unreachable(self):
        self.valid[NEW] = OSError("down")
        code, out, _ = self.person("or", typed=NEW, answers=["n", "n"])
        self.assertEqual((code, self.store.items["or"][1]), (1, OLD))
        code, out, _ = self.person("or", typed=NEW, answers=["n", "y", "later"])
        self.assertEqual((code, self.store.items["or"][1]), (0, NEW))
        self.assertFalse(self.scrubbed)
        self.assertEqual(len(cmd_rotate.pending()), 1)
        with mock.patch.object(cmd_rotate, "open_page") as opened:
            del self.valid[NEW]  # now the old one, and dead: nothing more to ask
            self.person("or", typed=OLD, answers=[""])
        opened.assert_called_once_with(cmd_rotate.PAGES["openrouter"])

    def test_an_old_key_already_dead(self):
        del self.valid[OLD]
        r = self.rotate("or")
        self.assertIn("no longer works", r.out)
        self.assertEqual(cmd_rotate.pending(), [])

    def test_files_that_hold_the_old_key(self):
        used, elsewhere = os.path.join(self.dir, "used"), tempfile.mkdtemp(dir=self.dir)
        for folder in (used, elsewhere):
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, ".env"), "w") as f:
                f.write("K=%s\n" % OLD)
        here = os.path.join(self.dir, "here")
        os.mkdir(here)
        os.chdir(used)
        log.record("run", ["or"], "python")
        os.chdir(here)
        self.assertEqual(cmd_rotate.folders("or", []), [here, used])
        with mock.patch.dict(os.environ, {"HOME": here}):
            self.assertEqual(cmd_rotate.folders("or", []), [used])  # never the whole home folder
        r = self.rotate("or", "--search", elsewhere)
        self.assertIn(os.path.join(used, ".env"), r.out)
        self.assertIn(os.path.join(elsewhere, ".env"), r.out)
        with open(os.path.join(used, ".env")) as f:
            self.assertIn(OLD, f.read())  # not without asking

    def test_done_and_reminders(self):
        self.rotate("or")
        today, sent = dt.date.today(), []
        send = lambda t, b: sent.append(t + b) or True
        later = lambda n: today + dt.timedelta(days=n)
        self.assertEqual(cmd_rotate.remind(send, today), [])
        self.assertEqual(cmd_rotate.remind(lambda t, b: False, later(1)), [])  # not sent: again next time
        for day in (1, 1, 3, 7, 30):
            cmd_rotate.remind(send, later(day))
        self.assertEqual(len(sent), 2)
        self.assertIn("keys rotate --done or", sent[0])
        self.assertIn(model.mask(OLD), sent[0])
        self.assertEqual(run(self.store, "rotate", "or", "--done").code, 0)
        self.assertEqual(run(self.store, "rotate", "or", "--done").code, 1)
        self.assertEqual(cmd_rotate.remind(send, later(8)), [])

    def test_the_timer_reminds_while_locked(self):
        self.rotate("or")
        state = files.load(cmd_rotate.state_path())
        state["waiting"][0]["day"] = "2026-01-01"
        files.save(cmd_rotate.state_path(), state)
        locked = mock.Mock(list=mock.Mock(side_effect=model.KeyringLocked()))
        with mock.patch.object(remind, "notify", return_value=True) as sent:
            self.assertEqual(run(locked, "remind", "now").code, 0)
            self.assertEqual(sent.call_count, 1)
            remind.set_setting(False)
            run(locked, "remind", "now")
            self.assertEqual(sent.call_count, 1)

    def test_a_year_old(self):
        today = dt.date.today()
        e = lambda n, days, expires="": {"name": n, "created": (today - dt.timedelta(days=days)).isoformat(), "expires": expires}
        keys, sent = [e("a", 400), e("b", 10), e("c", 500, "2031-01-01")], []
        send = lambda t, b: sent.append(t + b) or True
        self.assertEqual(cmd_rotate.remind_aged(keys, lambda t, b: False), [])
        self.assertEqual(cmd_rotate.remind_aged(keys, send), ["a"])
        self.assertEqual(cmd_rotate.remind_aged(keys, send), [])
        self.assertEqual(cmd_rotate.remind_aged(keys + [e("d", 365)], send), ["d"])
        self.assertEqual(len(sent), 2)
        self.assertEqual(cmd_rotate.pending(), [])

    def test_the_list(self):
        self.assertIn("No key needs replacing", run(self.store, "rotate").out)
        today = dt.date.today()
        ago = lambda n: (today - dt.timedelta(days=n)).isoformat()
        add(self.store, "aged", "Groq", secret="gsk_" + "a1" * 20)
        self.store.items["aged"][0]["created"] = ago(400)
        add(self.store, "used", "Groq", secret="gsk_" + "b1" * 20)
        self.store.items["used"][0]["created"] = ago(300)
        os.makedirs(os.path.dirname(log.path()), exist_ok=True)
        with open(log.path(), "w") as f:
            for n, days in (("aged", 200), ("used", 5)):
                f.write(json.dumps({"at": ago(days) + "T10:00:00+00:00", "did": "run", "keys": [n], "by": "you"}) + "\n")
        check.record("used", {"status": "invalid", "detail": "x"})
        found = {k["name"]: " ".join(k["why"]) for k in json.loads(run(self.store, "rotate", "--json").out)["rotate"]}
        self.assertEqual(set(found), {"aged", "used"})
        self.assertIn("over a year ago", found["aged"])
        self.assertIn("not used", found["aged"])
        self.assertIn("refused", found["used"])
        self.assertNotIn("not used", found["used"])
        run(self.store, "log", "--off")  # then it can't say
        self.assertNotIn("not used", run(self.store, "rotate").out)
        self.rotate("or")
        r = run(self.store, "rotate")
        self.assertIn("--done", r.out)
        self.assertEqual(json.loads(run(self.store, "rotate", "--json").out)["delete"][0]["name"], "or")

    def test_a_damaged_state_file(self):
        os.makedirs(os.path.dirname(cmd_rotate.state_path()), exist_ok=True)
        for text in ("x", "[]", '{"waiting": 3, "aged": []}', '{"waiting": [1, {"name": "a"}, {"name": 1, "provider": "", "old": "", "day": "2026-01-01"}]}',
                     '{"waiting": [{"name": "a", "provider": "b", "old": "c", "day": "soon"}]}'):
            with open(cmd_rotate.state_path(), "w") as f:
                f.write(text)
            self.assertEqual(cmd_rotate.pending(), [])
            self.assertEqual(cmd_rotate.remind(lambda t, b: True), [])
            self.assertEqual(run(self.store, "rotate").code, 0)

    def test_wrong_use(self):
        for argv in (["--done"], ["-c"], ["or", "--json"], ["nope"], ["or", "--search", "/nonexistent"], ["or", "--expires", "x"]):
            self.assertEqual(run(self.store, "rotate", *argv).code, 1, argv)
        self.assertEqual(self.store.items["or"][1], OLD)

    def test_pages(self):
        for name, url in cmd_rotate.PAGES.items():
            self.assertRegex(url, r"^https://[a-z0-9.-]+/[A-Za-z0-9_/.-]*$")
            self.assertEqual(check.canonical(name), name)
        self.assertEqual(set(check.PROVIDERS) - set(cmd_rotate.PAGES), set())
        self.assertIsNone(cmd_rotate.page("Else"))


if __name__ == "__main__":
    unittest.main()
