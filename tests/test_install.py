"""install.sh, run in a throwaway home: from a clone, and from the plugin
folder itself, as `omarchy plugin add` leaves it."""

import os
import shutil
import subprocess
import tempfile
import unittest

from helpers import ROOT


def deps_present():
    ok = subprocess.run(["python3", "-c", "import gi; gi.require_version('Secret', '1')"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    return ok and shutil.which("wl-copy") is not None


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="keys-install-")
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        fakebin = os.path.join(self.home, "fakebin")
        os.makedirs(fakebin)
        # Never the real systemd or session bus: these do nothing.
        for name in ("systemctl", "busctl"):
            with open(os.path.join(fakebin, name), "w") as f:
                f.write("#!/bin/sh\nexit 0\n")
            os.chmod(os.path.join(fakebin, name), 0o755)
        self.env = dict(os.environ, HOME=self.home, PATH=fakebin + os.pathsep + os.environ["PATH"],
                        DBUS_SESSION_BUS_ADDRESS="unix:path=%s/none" % self.home, XDG_RUNTIME_DIR=self.home)
        for var in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_BIN_HOME"):
            self.env.pop(var, None)
        # A copy of the checkout as `omarchy plugin add` places it.
        self.plugin = os.path.join(self.home, ".config", "omarchy", "plugins", "keypaa.keys")
        files = subprocess.run(["git", "ls-files"], cwd=ROOT, stdout=subprocess.PIPE, text=True).stdout.split()
        for rel in files:
            dst = os.path.join(self.plugin, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(ROOT, rel), dst)

    def run_install(self, *args):
        return subprocess.run(["bash", os.path.join(self.plugin, "install.sh"), *args], env=self.env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)

    @unittest.skipUnless(deps_present(), "needs libsecret and wl-clipboard")
    def test_from_the_plugin_folder_links_only_the_cli(self):
        r = self.run_install()
        self.assertEqual(r.returncode, 0, r.stdout)
        cli = os.path.join(self.home, ".local", "bin", "keys")
        self.assertEqual(os.path.realpath(cli), os.path.join(self.plugin, "bin", "keys"))
        self.assertFalse(os.path.islink(self.plugin))  # the folder stays itself
        self.assertIn("omarchy plugin update keypaa.keys", r.stdout)
        installed = subprocess.run([cli, "_installed"], env=self.env, stdout=subprocess.PIPE, text=True)
        self.assertEqual(installed.stdout.strip(), '{"installed": true, "plaintext": false, "lockable": false, "vault": false, "locksIn": null}')

    def test_uninstall_from_the_plugin_folder_leaves_it(self):
        r = self.run_install("--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("omarchy plugin remove keypaa.keys", r.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.plugin, "manifest.json")))

    def test_uninstall_with_a_vault_says_how_to_leave(self):
        os.makedirs(os.path.join(self.home, ".local/share/keys"))
        open(os.path.join(self.home, ".local/share/keys/vault"), "w").close()
        self.assertIn("keys encrypt --gnome", self.run_install("--uninstall").stdout)

    def test_not_installed_until_linked(self):
        r = subprocess.run([os.path.join(self.plugin, "bin", "keys"), "_installed"], env=self.env,
                           stdout=subprocess.PIPE, text=True)
        self.assertEqual(r.stdout.strip(), '{"installed": false, "plaintext": false, "lockable": false, "vault": false, "locksIn": null}')


if __name__ == "__main__":
    unittest.main()
