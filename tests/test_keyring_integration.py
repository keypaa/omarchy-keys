"""keys against a real gnome-keyring-daemon, with fake keys.

Everything is private to the test: its own home, runtime folder and D-Bus, on
which nothing can be started, so it can't reach your keyring or open a
password window. Skipped where gnome-keyring, dbus-daemon or PyGObject is
missing, unless KEYS_INTEGRATION=1 (CI), which makes that a failure.
"""

import json
import os
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from helpers import ROOT

FAKE = "sk-or-v1-" + "9f3a7c1e5b8d2f40a6c9e7b31d5f8a2c" * 2
FAKE_2 = "sk-or-v1-" + "17c4e8a05d2b9f63c8e1a7d40b6f3952" * 2
PASSWORD = "integration-test-password"
BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:dir=%s</listen><auth>EXTERNAL</auth>
<policy context="default"><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/>
</policy></busconfig>"""
# As Omarchy's install/user/default-keyring.sh writes it.
OMARCHY_KEYRING = """[keyring]
display-name=Default keyring
ctime=1700000000
mtime=0
lock-on-idle=false
lock-after=false
"""


def missing():
    out = [t for t in ("gnome-keyring-daemon", "dbus-daemon") if not shutil.which(t)]
    try:
        import gi
        gi.require_version("Secret", "1")
        from gi.repository import Secret  # noqa: F401
    except (ImportError, ValueError):
        out.append("libsecret for Python")
    return out


MISSING = missing()
if MISSING and os.environ.get("KEYS_INTEGRATION") == "1":
    raise RuntimeError("KEYS_INTEGRATION=1, but missing: %s" % ", ".join(MISSING))


@unittest.skipIf(MISSING, "needs %s" % ", ".join(MISSING))
class IntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="keys-it-")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "home")
        self.keyrings = os.path.join(self.home, ".local", "share", "keyrings")
        os.makedirs(self.keyrings, mode=0o700)
        self.runtime = os.path.join(self.tmp, "run")
        os.mkdir(self.runtime, 0o700)
        config = os.path.join(self.tmp, "bus.conf")
        with open(config, "w") as f:
            f.write(BUS_CONFIG % self.runtime)
        bus = subprocess.Popen(["dbus-daemon", "--nofork", "--config-file=" + config, "--print-address"],
                               stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.end, bus)
        self.address = bus.stdout.readline().strip()
        self.assertIn(self.runtime, self.address)  # never the real session bus
        # Built from nothing: no DISPLAY, no XDG_*, nothing of this session.
        self.env = {"PATH": os.environ["PATH"], "HOME": self.home, "XDG_RUNTIME_DIR": self.runtime,
                    "DBUS_SESSION_BUS_ADDRESS": self.address, "LANG": "C.UTF-8"}
        self.daemon = None

    @staticmethod
    def end(process):
        process.terminate()
        process.wait(10)
        for stream in (process.stdin, process.stdout):
            if stream and not stream.closed:
                stream.close()

    # -- the daemon

    def call(self, path, interface, method, args, reply):
        from gi.repository import Gio, GLib
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        connection = Gio.DBusConnection.new_for_address_sync(self.address, flags, None, None)
        try:
            return connection.call_sync("org.freedesktop.secrets", path, interface, method,
                                        GLib.Variant(*args), GLib.VariantType(reply),
                                        Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()[0]
        finally:
            connection.close_sync(None)

    def is_locked(self, collection):
        return self.call("/org/freedesktop/secrets/collection/" + collection, "org.freedesktop.DBus.Properties",
                         "Get", ("(ss)", ("org.freedesktop.Secret.Collection", "Locked")), "(v)")

    def start(self, collection, password=None):
        """Start the daemon, and wait until `collection` is there and, as
        --unlock with the password should leave it, open."""
        from gi.repository import GLib
        if self.daemon:
            self.end(self.daemon)
        else:
            self.addCleanup(lambda: self.end(self.daemon))
        argv = ["gnome-keyring-daemon", "--foreground", "--components=secrets",
                "--control-directory=" + os.path.join(self.runtime, "keyring")]
        self.daemon = subprocess.Popen(argv + (["--unlock"] if password else []), env=self.env, text=True,
                                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.daemon.stdin.write(password or "")
        self.daemon.stdin.close()
        last = None
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                last = self.is_locked(collection)
                if not (password and last):
                    return
            except GLib.Error as e:
                last = e
            time.sleep(0.05)
        self.fail("gnome-keyring-daemon didn't get ready: %s" % last)

    def passwordless(self):
        with open(os.path.join(self.keyrings, "Default_keyring.keyring"), "w") as f:
            f.write(OMARCHY_KEYRING)
        with open(os.path.join(self.keyrings, "default"), "w") as f:
            f.write("Default_keyring\n")
        self.start("Default_5fkeyring")

    def on_disk(self):
        out = b""
        for name in os.listdir(self.keyrings):
            with open(os.path.join(self.keyrings, name), "rb") as f:
                out += f.read()
        return out

    # -- keys

    def keys(self, *argv, stdin="", code=0):
        r = subprocess.run([sys.executable, str(ROOT / "bin" / "keys"), *argv], env=self.env, cwd=self.home,
                           input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
        self.assertEqual(r.returncode, code, (argv, r.stdout.replace(FAKE, "<key>"), r.stderr.replace(FAKE, "<key>")))
        self.assertNotIn("Traceback", r.stderr)
        for secret in (FAKE, FAKE_2):
            self.assertNotIn(secret[9:-4], r.stdout + r.stderr, argv)
        return r

    def sees(self, name, secret):
        """The command gets the right value, compared without printing it."""
        self.keys("run", "--key", name, "--", "sh", "-c", 'test "$OPENROUTER_API_KEY" = "%s"' % secret)

    def life_of_a_key(self):
        self.assertIn("No keys yet", self.keys("list").stdout)
        self.keys("add", "main", "--provider", "OpenRouter", "--project", "demo", stdin=FAKE + "\n")
        self.sees("main", FAKE)
        self.keys("edit", "main", "--rename", "first", "--expires", "2099-01-01")
        self.sees("first", FAKE)
        self.keys("add", "first", "--force", stdin=FAKE_2 + "\n")
        self.sees("first", FAKE_2)
        listed = json.loads(self.keys("list", "--json").stdout)
        self.assertEqual([(k["name"], k["projects"]) for k in listed], [("first", ["demo"])])
        self.keys("rm", "first", "--yes")
        self.assertIn("No keys yet", self.keys("list").stdout)

    def test_passwordless_keyring(self):
        self.passwordless()
        self.life_of_a_key()
        added = self.keys("add", "main", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.assertIn("no password", added.stderr)
        # The premise of the warning: GNOME Keyring really writes it in the clear.
        self.assertIn(FAKE.encode(), self.on_disk())
        self.assertIn("stores it unencrypted", self.keys("doctor", code=self.doctor_code()).stdout)
        self.assertIs(json.loads(self.keys("_installed").stdout)["plaintext"], True)
        found = json.loads(self.keys("scan", self.home, "--json", code=1).stdout)["findings"]
        self.assertEqual([(f["name"], f["kind"]) for f in found], [("main", "keyring")])
        self.assertIn("Don't edit or delete this file", self.keys("scan", self.home, code=1).stdout)
        # No password, so it's open again after a restart.
        self.start("Default_5fkeyring")
        self.sees("main", FAKE)

    def test_password_protected_keyring(self):
        self.start("login", PASSWORD)
        self.life_of_a_key()
        added = self.keys("add", "main", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.assertEqual(added.stderr, "")
        self.assertNotIn(FAKE.encode(), self.on_disk())
        self.assertIn("encrypted on disk", self.keys("doctor", code=self.doctor_code()).stdout)
        self.assertIs(json.loads(self.keys("_installed").stdout)["plaintext"], False)
        self.keys("scan", self.home)

    def test_locked_keyring(self):
        self.start("login", PASSWORD)
        self.keys("add", "main", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.start("login")  # as after an automatic login: nobody typed the password
        self.assertTrue(self.is_locked("login"))
        for argv in (["list"], ["list", "--json"], ["vars"], ["copy", "main"], ["run", "--key", "main", "--", "true"],
                     ["edit", "main", "--project", "x"], ["rm", "main", "--yes"], ["scan", self.home],
                     ["add", "other", "--provider", "OpenRouter"], ["add", "main", "--force"]):
            r = self.keys(*argv, stdin=FAKE_2 + "\n", code=1)
            self.assertIn("the keyring is locked", r.stderr, argv)
        self.assertIn("the keyring is locked", self.keys("doctor", code=self.doctor_code()).stdout)
        self.assertEqual(self.keys("_complete", "names").stdout, "")
        self.start("login", PASSWORD)
        self.sees("main", FAKE)  # nothing above changed it

    def test_locked_keyring_in_a_terminal_without_a_password_window(self):
        self.start("login", PASSWORD)
        self.start("login")
        terminal, child_end = pty.openpty()
        child = subprocess.Popen([sys.executable, str(ROOT / "bin" / "keys"), "list"], env=self.env,
                                 stdin=child_end, stdout=child_end, stderr=child_end)
        os.close(child_end)
        out, deadline = b"", time.monotonic() + 20
        while time.monotonic() < deadline:
            if select.select([terminal], [], [], 0.2)[0]:
                try:
                    out += os.read(terminal, 4096)
                except OSError:
                    break
        os.close(terminal)
        self.assertEqual(child.wait(10), 1, out)
        self.assertIn(b"type its password", out)
        self.assertIn(b"the keyring is locked. Run", out)
        self.assertNotIn(b"Traceback", out)

    def test_no_secret_service(self):
        for argv in (["list"], ["copy", "main"], ["add", "main", "--provider", "OpenRouter"], ["scan"]):
            r = self.keys(*argv, stdin=FAKE + "\n", code=1)
            self.assertIn("no Secret Service is running", r.stderr, argv)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertIn("no Secret Service is running", self.keys("doctor", code=1).stdout)

    def test_no_session_bus(self):
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + os.path.join(self.tmp, "nothing")
        self.assertIn("desktop session", self.keys("list", code=1).stderr)

    @staticmethod
    def doctor_code():
        """The doctor also fails on a machine without wl-clipboard (CI)."""
        return 0 if shutil.which("wl-copy") and shutil.which("wl-paste") else 1


if __name__ == "__main__":
    unittest.main()
