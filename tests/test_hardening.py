"""Regressions for the v2.7.0 audit: each test is one hole that was found."""

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import SECRET, FakeStore, add, run

from keyslib import clipboard, dotenv, model, omarchy, projectfile, skill
from keyslib.model import KeysError


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name)
        self.cwd = os.getcwd()
        os.chdir(self.root)
        self.store = FakeStore()
        add(self.store, "openrouter", "OpenRouter")

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def write(self, name, text):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
        return path


class KeysFileTest(Folder):
    def test_a_key_never_goes_into_a_loader_variable(self):
        # ld.so prints LD_PRELOAD's value when it can't load it: the whole key.
        for var in ("LD_PRELOAD", "PATH", "BASH_ENV", "PYTHONWARNINGS", "NODE_OPTIONS",
                    "GIT_SSH_COMMAND", "ld_library_path"):
            self.write(".keys", "%s=openrouter\n" % var)
            with mock.patch("os.execvpe") as execvpe:
                r = run(self.store, "run", "--", "true")
            self.assertEqual(r.code, 1, var)
            self.assertIn("read by the system", r.err)
            execvpe.assert_not_called()
        self.assertEqual(self.store.secret_reads, [])

    def test_nor_through_a_variable_stored_on_the_key(self):
        name, (attrs, secret) = next(iter(self.store.items.items()))
        attrs["var"] = "LD_PRELOAD"  # written to the keyring by something else
        attrs["project"] = "p"
        with mock.patch("os.execvpe") as execvpe:
            r = run(self.store, "run", "p", "--", "true")
        self.assertEqual(r.code, 1)
        execvpe.assert_not_called()
        self.assertEqual(self.store.secret_reads, [])

    def test_validate_var_refuses_reserved_names(self):
        self.assertRaises(KeysError, model.validate_var, "LD_PRELOAD")
        self.assertRaises(KeysError, model.validate_var, "JAVA_TOOL_OPTIONS")
        self.assertEqual(model.validate_var("OPENROUTER_API_KEY"), "OPENROUTER_API_KEY")
        for var in set(model.PROVIDER_VARS.values()):
            self.assertFalse(model.reserved_var(var), var)

    def test_search_stops_at_the_repo(self):
        if not shutil.which("git"):
            self.skipTest("no git")
        self.write(".keys", "OPENROUTER_API_KEY=openrouter\n")
        repo = os.path.join(self.root, "cloned")
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        self.assertIsNone(projectfile.find(repo))
        self.assertEqual(projectfile.find(self.root), os.path.join(self.root, ".keys"))

    def test_a_folder_anyone_can_write_is_skipped(self):
        shared = os.path.join(self.root, "shared")
        os.makedirs(os.path.join(shared, "mine"))
        with open(os.path.join(shared, ".keys"), "w") as f:
            f.write("OPENROUTER_API_KEY=openrouter\n")
        os.chmod(shared, 0o1777)
        self.assertNotEqual(projectfile.find(os.path.join(shared, "mine")), os.path.join(shared, ".keys"))

    def test_a_symlinked_keys_is_never_read(self):
        target = self.write("config.ini", "PASSWORD=hunter2hunter2\n")
        os.symlink(target, os.path.join(self.root, ".keys"))
        r = run(self.store, "vars")
        self.assertEqual(r.code, 1)
        self.assertIn("symlink", r.err)
        self.assertNotIn("hunter2", r.err + r.out)

    def test_init_never_writes_through_a_symlink(self):
        bashrc = self.write("bashrc", "alias ll='ls -l'\n")
        os.symlink(bashrc, os.path.join(self.root, ".keys"))
        for extra in ((), ("--force",)):
            r = run(self.store, "init", "--key", "openrouter", *extra)
            self.assertEqual(r.code, 1, r.out)
        with open(bashrc) as f:
            self.assertEqual(f.read(), "alias ll='ls -l'\n")

    def test_init_appends_on_a_new_line(self):
        add(self.store, "hf", "HuggingFace")
        self.write(".keys", "OPENROUTER_API_KEY=openrouter")  # no final newline
        self.assertEqual(run(self.store, "init", "--key", "hf").code, 0)
        self.assertEqual(projectfile.load(".keys"), [("OPENROUTER_API_KEY", "openrouter"), ("HF_TOKEN", "hf")])

    def test_a_value_is_never_echoed(self):
        for value in ("sk-ant-api03-abcdefgh", "Abc12XyZ987qwertY", "not!a!name"):
            self.write(".keys", "X_API_KEY=%s\n" % value)
            r = run(self.store, "run", "--", "true")
            self.assertEqual(r.code, 1)
            self.assertNotIn(value, r.err)

    def test_an_unreadable_keys_is_an_error_not_a_traceback(self):
        with open(os.path.join(self.root, ".keys"), "wb") as f:
            f.write(b"\xff\xfe\x00junk")
        r = run(self.store, "vars")
        self.assertEqual(r.code, 1)
        self.assertIn("isn't a text file", r.err)


class SkillTest(Folder):
    def test_project_install_and_uninstall_stay_in_the_repo(self):
        victim = os.path.join(self.root, "victim")
        os.makedirs(os.path.join(victim, ".agents", "skills"))
        repo = os.path.join(self.root, "repo")
        os.makedirs(repo)
        skill.install_project(victim, say=lambda *_: None)
        precious = os.path.join(victim, ".agents", "skills", "keys", "precious.txt")
        with open(precious, "w") as f:
            f.write("mine")
        os.symlink(os.path.join(victim, ".agents"), os.path.join(repo, ".agents"))
        self.assertRaises(KeysError, skill.uninstall_project, repo, say=lambda *_: None)
        self.assertRaises(KeysError, skill.install_project, repo, say=lambda *_: None)
        self.assertTrue(os.path.exists(precious))

    def test_a_dead_link_from_a_moved_checkout_is_relinked(self):
        home = os.path.join(self.root, "home")
        link = os.path.join(home, ".agents", "skills", "keys")
        os.makedirs(os.path.dirname(link))
        os.symlink("/nowhere/old-keys/skill/keys", link)
        with mock.patch.dict("os.environ", {"HOME": home}):
            self.assertEqual(skill.install_user(say=lambda *_: None), ["agents"])
            self.assertTrue(skill._ours(link))


class StoreTest(unittest.TestCase):
    def test_a_failed_replace_keeps_the_old_key(self):
        store = FakeStore()
        add(store, "openrouter", "OpenRouter")
        with mock.patch.object(store, "store", side_effect=KeysError("the keyring refused")):
            r = run(store, "add", "openrouter", "--provider", "OpenRouter", "--force", stdin="sk-or-v1-new0123456789abcdef\n")
        self.assertEqual(r.code, 1)
        self.assertEqual(store.secret("openrouter"), SECRET)


class HistoryTest(unittest.TestCase):
    KEY = "sk-or-v1-" + "a" * 40

    def test_long_entries_are_cut_like_omarchy_does(self):
        # Omarchy cuts an entry over 8192 characters at its last line break, so
        # a key past that break isn't a row: counting it would remove the
        # wrong entry.
        big = "x" * 8000 + "\n" + "y" * 50 + self.KEY + "z" * 500
        history = [{"type": "text", "text": big}, {"type": "text", "text": self.KEY},
                   {"type": "text", "text": "export OPENROUTER_API_KEY=" + self.KEY}]
        self.assertEqual(omarchy.rows_to_remove(history, self.KEY), [0])

    def test_kind_entries_count_too(self):
        history = [{"kind": "text", "text": "x " + self.KEY}, self.KEY]
        self.assertEqual(omarchy.rows_to_remove(history, self.KEY), [1])

    def test_unsure_removes_nothing(self):
        encoded = "%73" + self.KEY[1:]  # "s" percent-encoded: only the decoded name matches
        history = [{"type": "text", "text": "file:///tmp/" + encoded}, self.KEY]
        self.assertIsNone(omarchy.rows_to_remove(history, self.KEY))
        history = [{"type": "text", "text": {"weird": 1}}, self.KEY]
        self.assertIsNone(omarchy.rows_to_remove(history, self.KEY))

    def test_matches_omarchys_own_code(self):
        js = "/usr/share/omarchy/shell/plugins/clipboard/ClipboardHistory.js"
        if not (shutil.which("node") and os.path.exists(js)):
            self.skipTest("needs node and Omarchy")
        key = self.KEY
        histories = [
            [{"type": "text", "text": "x" * 8000 + "\n" + key + "y" * 400}, key],
            [{"type": "text", "text": "a" * 9000 + key}, key, "  " + key + "\n"],
            [{"kind": "text", "text": key}, {"type": "image", "path": "/a.png"}, "export K=" + key, key],
        ]
        script = ("const h=require(%s);const c=JSON.parse(require('fs').readFileSync(0,'utf8'));"
                  "console.log(JSON.stringify(c.map(x=>h.displayRows(x,%s,50,a=>a,(a,b,e)=>e.other,String)"
                  ".map(r=>h.normalizeEntry(x[r.index]).type==='text'&&h.normalizeEntry(x[r.index]).text.trim()===%s))))"
                  % (json.dumps(js), json.dumps(key), json.dumps(key)))
        out = subprocess.run(["node", "-e", script], input=json.dumps(histories),
                             capture_output=True, text=True, check=True).stdout
        for history, exact in zip(histories, json.loads(out)):
            self.assertEqual(omarchy.rows_to_remove(history, key), [i for i, e in enumerate(exact) if e])


class SmallTest(unittest.TestCase):
    def test_completion_offers_no_shell_syntax(self):
        store = FakeStore()
        add(store, "good")
        store.items["$(touch pwned)"] = ({"name": "$(touch pwned)", "provider": "X"}, "v")
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            run_complete = __import__("keyslib.cli", fromlist=["complete"]).complete
            run_complete(store, "names")
        self.assertEqual(out.getvalue().split(), ["good"])

    def test_env_values_survive_every_reader(self):
        self.assertEqual(dotenv.format_value("ab:~root"), "'ab:~root'")
        self.assertRaises(KeysError, dotenv.format_value, "abc\\def")

    def test_hold_without_a_timeout(self):
        self.assertEqual(run(FakeStore(), "_hold").code, 2)

    def test_copy_says_why_it_can_not(self):
        store = FakeStore()
        add(store, "a")
        with mock.patch.dict("os.environ", {"WAYLAND_DISPLAY": ""}), \
                mock.patch("keyslib.clipboard.shutil.which", return_value="/usr/bin/wl-copy"), \
                mock.patch("subprocess.Popen") as popen:
            r = run(store, "copy", "a")
        self.assertEqual(r.code, 1)
        self.assertIn("Wayland", r.err)
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
