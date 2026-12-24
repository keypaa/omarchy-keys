"""keys doctor, in a fake home with a fake Omarchy tree."""

import json
import os
import subprocess
import tempfile
import unittest
from unittest import mock

from helpers import FakeStore, add, run

from keyslib import doctor, omarchy, sysclip
from keyslib.model import KeysError

ALL_METHODS = "\n".join("  function %s(x) {}" % m for m in doctor.CLIPBOARD_METHODS)


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.join(self.tmp.name, "home")
        self.omarchy = os.path.join(self.tmp.name, "omarchy")
        self.clipboard_qml = os.path.join(self.omarchy, "shell", "plugins", "clipboard", "Clipboard.qml")
        os.makedirs(os.path.dirname(self.clipboard_qml))
        self.write(self.clipboard_qml, ALL_METHODS)
        os.makedirs(os.path.join(self.home, ".config", "omarchy", "plugins"))
        os.symlink(doctor.REPO, os.path.join(self.home, ".config", "omarchy", "plugins", "keypaa.keys"))
        self.write(os.path.join(self.home, ".config", "omarchy", "shell.json"), '{"right": ["keypaa.keys"]}')
        self.write(os.path.join(self.home, ".config", "hypr", "bindings.lua"), 'o.bind("X", "Y", { panel = "keypaa.keys" })')
        self.history = os.path.join(self.home, "history.json")
        self.write(self.history, "[]")
        self.repo = os.path.join(self.tmp.name, "inkling")
        os.makedirs(self.repo)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.cwd = os.getcwd()
        os.chdir(self.repo)
        patches = [
            mock.patch.dict(os.environ, {"HOME": self.home, "OMARCHY_PATH": self.omarchy,
                                         "WAYLAND_DISPLAY": "wayland-1", "XDG_DATA_HOME": ""}),
            mock.patch("keyslib.sysclip.HISTORY", self.history),
            mock.patch.object(sysclip, "load_history", side_effect=lambda path=None: self.read_history()),
            mock.patch.object(omarchy, "socket_path", return_value="/fake.sock"),
            mock.patch.object(omarchy, "call", return_value="false"),
            # The machine running the tests (CI has no wl-clipboard) doesn't decide.
            mock.patch.object(doctor.shutil, "which", side_effect=lambda name: self.tools.get(name)),
        ]
        self.tools = {"wl-copy": "/usr/bin/wl-copy", "wl-paste": "/usr/bin/wl-paste"}
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.store = FakeStore()

    def tearDown(self):
        os.chdir(self.cwd)
        self.tmp.cleanup()

    def read_history(self):
        with open(self.history) as f:
            return json.load(f)

    @staticmethod
    def write(path, text):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)

    def findings(self, factory=None):
        return doctor.run_checks(factory or (lambda: self.store))

    def by_status(self, status, factory=None):
        return [f.message for f in self.findings(factory) if f.status == status]

    def test_healthy_omarchy_setup(self):
        messages = [f.message for f in self.findings()]
        self.assertIn("GNOME Keyring: 0 keys", messages)
        self.assertIn("plugin linked to %s" % doctor._tilde(doctor.REPO), messages)
        self.assertIn("the Omarchy shell answers on its IPC socket", messages)
        self.assertEqual(self.by_status(doctor.FAIL), [])

    def test_broken_keyring_is_a_failure_not_a_crash(self):
        def broken():
            raise KeysError("libsecret's Python bindings are missing")
        fails = self.by_status(doctor.FAIL, broken)
        self.assertEqual(fails, ["libsecret's Python bindings are missing"])

    def test_cli_runs_even_when_the_keyring_cannot_open(self):
        with mock.patch("keyslib.store.KeyringStore", side_effect=KeysError("no bindings")):
            r = run(None, "doctor")
        self.assertEqual(r.code, 1)
        self.assertIn("✗ no bindings", r.out)
        self.assertIn("Install python-gobject", r.out)

    def test_missing_wl_clipboard_is_a_failure(self):
        del self.tools["wl-copy"]
        fails = self.by_status(doctor.FAIL)
        self.assertEqual(fails, ["wl-copy not found: keys can't copy"])

    def test_expired_and_soon(self):
        add(self.store, "old", "OpenAI", "--expires", "2020-01-01")
        warns = self.by_status(doctor.WARN)
        self.assertIn("old expired on 2020-01-01", warns)

    def test_locked_keyring_warns(self):
        with mock.patch.object(doctor, "collection_locked", return_value=True):
            self.assertIn("GNOME Keyring: 0 keys, locked", self.by_status(doctor.WARN))

    def test_omarchy_update_removed_a_method(self):
        self.write(self.clipboard_qml, ALL_METHODS.replace("removeDisplayIndex", "removeRow"))
        warns = self.by_status(doctor.WARN)
        self.assertTrue(any("no longer has removeDisplayIndex" in w for w in warns), warns)

    def test_shell_not_answering(self):
        with mock.patch.object(omarchy, "call", return_value=None):
            warns = self.by_status(doctor.WARN)
        self.assertTrue(any("didn't answer" in w for w in warns), warns)

    def test_plugin_link_elsewhere_and_missing_hotkey(self):
        link = os.path.join(self.home, ".config", "omarchy", "plugins", "keypaa.keys")
        os.unlink(link)
        os.makedirs(link)  # a copy, not a link: git pull wouldn't update it
        os.unlink(os.path.join(self.home, ".config", "hypr", "bindings.lua"))
        warns = self.by_status(doctor.WARN)
        self.assertTrue(any("isn't this checkout" in w for w in warns), warns)
        self.assertIn("no hotkey for the panel", warns)

    def test_plugin_folder_that_is_this_checkout(self):
        # `omarchy plugin add` clones the repo as the plugin folder itself.
        link = os.path.join(self.home, ".config", "omarchy", "plugins", "keypaa.keys")
        os.unlink(link)
        os.makedirs(link)
        with mock.patch.object(doctor, "REPO", link):
            oks = self.by_status(doctor.OK)
        self.assertTrue(any("plugin is a git checkout" in o for o in oks), oks)

    def test_not_on_omarchy(self):
        with mock.patch.dict(os.environ, {"OMARCHY_PATH": os.path.join(self.tmp.name, "nope")}), \
                mock.patch.object(doctor, "omarchy_root", return_value=None):
            sections = {f.section for f in self.findings()}
            messages = [f.message for f in self.findings()]
        self.assertNotIn("Panel", sections)
        self.assertIn("not on Omarchy: no clipboard history to clean", messages)

    def test_keys_file_with_a_missing_key(self):
        add(self.store, "openrouter", "OpenRouter")
        self.write(os.path.join(self.repo, ".keys"), "OPENROUTER_API_KEY=openrouter\nHF_TOKEN=hf-main\n")
        warns = self.by_status(doctor.WARN)
        self.assertIn(".keys names hf-main for HF_TOKEN, which isn't in the keyring", warns)

    def test_no_check_reads_a_secret(self):
        add(self.store, "openrouter", "OpenRouter")
        self.findings()
        self.assertEqual(self.store.secret_reads, [])

    def test_json_and_exit_code(self):
        r = run(self.store, "doctor", "--json")
        data = json.loads(r.out)
        self.assertTrue(all(set(d) == {"section", "status", "message", "fix"} for d in data))
        self.assertEqual(r.code, 0)


if __name__ == "__main__":
    unittest.main()
