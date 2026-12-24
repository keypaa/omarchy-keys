"""keys against a real gnome-keyring-daemon, with fake keys.

Everything is private to the test: its own home, runtime folder and D-Bus, on
which nothing can be started, so it can't reach your keyring or open a
password window. Skipped where gnome-keyring, dbus-daemon or PyGObject is
missing, unless KEYS_INTEGRATION=1 (CI), which makes that a failure.
"""

import contextlib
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


# Stands in for the desktop's password window (gcr-prompter), over the same
# D-Bus protocol: argv are the answers in turn, "-" to cancel. gcr's own
# exchange encrypts them; through ctypes, since its Python binding crashes.
PASSWORD_WINDOW = r"""
import ctypes, sys
from gi.repository import Gio, GLib
for lib in ("libgcr-base-3.so.1", "libgcr-4.so.4"):
    try:
        C = ctypes.CDLL(lib)
        break
    except OSError:
        pass
P, S = ctypes.c_void_p, ctypes.c_char_p
C.gcr_secret_exchange_new.restype, C.gcr_secret_exchange_new.argtypes = P, [S]
C.gcr_secret_exchange_begin.restype, C.gcr_secret_exchange_begin.argtypes = S, [P]
C.gcr_secret_exchange_receive.argtypes = [P, S]
C.gcr_secret_exchange_send.restype, C.gcr_secret_exchange_send.argtypes = S, [P, S, ctypes.c_ssize_t]
answers, exchanges = sys.argv[1:], {}
NAME = "org.gnome.keyring.internal.Prompter"
XML = '''<node><interface name="%s">
<method name="BeginPrompting"><arg type="o" direction="in"/></method>
<method name="PerformPrompt"><arg type="o" direction="in"/><arg type="s" direction="in"/>
<arg type="a{sv}" direction="in"/><arg type="s" direction="in"/></method>
<method name="StopPrompting"><arg type="o" direction="in"/></method></interface></node>''' % NAME
bus = Gio.bus_get_sync(Gio.BusType.SESSION)

def reply(to, path, method, args):
    bus.call(to, path, NAME + ".Callback", method, args, None, 0, -1, None, None)

def asked(connection, sender, path, interface, method, params, invocation, *rest):
    args = params.unpack()
    callback = args[0]
    invocation.return_value(None)
    if method == "BeginPrompting":
        exchanges[callback] = C.gcr_secret_exchange_new(None)
        first = C.gcr_secret_exchange_begin(exchanges[callback]).decode()
        reply(sender, callback, "PromptReady", GLib.Variant("(sa{sv}s)", ("", {}, first)))
    elif method == "PerformPrompt":
        C.gcr_secret_exchange_receive(exchanges[callback], args[3].encode())
        answer = answers.pop(0) if answers else "-"
        print(args[1], args[2].get("description", ""), flush=True)
        props = {}
        if args[1] == "password" and answer != "-":
            # gcr wraps its property values twice.
            props["password-strength"] = GLib.Variant("v", GLib.Variant("i", min(len(answer), 9)))
        sent = C.gcr_secret_exchange_send(exchanges[callback], None if answer == "-" else answer.encode(), -1)
        reply(sender, callback, "PromptReady",
              GLib.Variant("(sa{sv}s)", ("no" if answer == "-" else "yes", props, sent.decode())))
    else:
        reply(sender, callback, "PromptDone", GLib.Variant("()", ()))

bus.register_object("/org/gnome/keyring/Prompter", Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], asked, None, None)
Gio.bus_own_name_on_connection(bus, "org.gnome.keyring.SystemPrompter", 0, lambda *a: print("ready", flush=True), None)
GLib.MainLoop().run()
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
class Sandbox(unittest.TestCase):
    """A home, a D-Bus and a gnome-keyring-daemon of the test's own."""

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
        # Stands in for Omarchy's: writes down what it was asked to show.
        stubs = os.path.join(self.tmp, "bin")
        os.mkdir(stubs)
        self.sent = os.path.join(self.tmp, "sent")
        stub = os.path.join(stubs, "omarchy-notification-send")
        with open(stub, "w") as f:
            f.write('#!/bin/sh\nprintf "%%s|" "$@" >> %s\necho >> %s\n' % (self.sent, self.sent))
        os.chmod(stub, 0o755)
        self.env["PATH"] = stubs + os.pathsep + self.env["PATH"]

    def notifications(self):
        try:
            with open(self.sent, encoding="utf-8") as f:
                return f.read().count("--exec")
        except FileNotFoundError:
            return 0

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
            # Say hello first. gnome-keyring-daemon (51.1) now and then aborts
            # when the first thing a connection asks for is a property of a
            # keyring or an item: it hasn't registered the client yet.
            connection.call_sync("org.freedesktop.secrets", "/org/freedesktop/secrets",
                                 "org.freedesktop.Secret.Service", "ReadAlias", GLib.Variant("(s)", ("default",)),
                                 None, Gio.DBusCallFlags.NO_AUTO_START, 2000, None)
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
        last = None
        self.daemon = subprocess.Popen(argv + (["--unlock"] if password else []), env=self.env, text=True,
                                       stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.daemon.stdin.write(password or "")
        self.daemon.stdin.close()
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline and self.daemon.poll() is None:
            try:
                last = self.is_locked(collection)
                if not (password and last):
                    return
            except GLib.Error as e:
                last = e
            time.sleep(0.05)
        self.fail("gnome-keyring-daemon didn't get ready: %s" % last)

    @contextlib.contextmanager
    def password_window(self, *answers):
        """The desktop's window, giving `answers`. Yields what it was asked,
        filled in once it's closed."""
        window = subprocess.Popen([sys.executable, "-c", PASSWORD_WINDOW, *answers, *(a for a in answers[-1:] if a != "-")], env=self.env,
                                  stdout=subprocess.PIPE, text=True)
        asked = []
        try:
            self.assertEqual(window.stdout.readline(), "ready\n")
            yield asked
        finally:
            window.terminate()
            asked += window.stdout.read().splitlines()
            window.stdout.close()
            window.wait(10)

    def file(self, name):
        with open(os.path.join(self.keyrings, name + ".keyring"), "rb") as f:
            return f.read()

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

    slips = 0

    def keys(self, *argv, stdin="", code=0):
        for _ in range(2):
            r = subprocess.run([sys.executable, str(ROOT / "bin" / "keys"), *argv], env=self.env, cwd=self.home,
                               input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30)
            if code or "If you did choose a password, run this again" not in r.stderr:
                break  # GNOME Keyring's own slip, about once in 250: do as it says
            self.slips += 1
        self.assertEqual(r.returncode, code, (argv, r.stdout.replace(FAKE, "<key>"), r.stderr.replace(FAKE, "<key>")))
        self.assertNotIn("Traceback", r.stderr)
        for secret in (FAKE, FAKE_2):
            self.assertNotIn(secret[9:-4], r.stdout + r.stderr, argv)
        return r

    def talk(self, argv, *answers, code=0, again=False):
        """Run keys in a terminal of its own and answer it: (what to wait for,
        what to type, or a function of the text so far). -> all it showed"""
        pid, fd = pty.fork()
        if pid == 0:
            os.chdir(self.home)
            os.execve(sys.executable, [sys.executable, str(ROOT / "bin" / "keys"), *argv], self.env)
        shown, seen, waiting = "", 0, list(answers)
        deadline = time.monotonic() + 30
        try:
            while time.monotonic() < deadline:
                if waiting and waiting[0][0] in shown[seen:]:
                    seen = shown.index(waiting[0][0], seen) + len(waiting[0][0])
                    answer = waiting.pop(0)[1]
                    time.sleep(0.05)  # getpass drops what was typed before it asked
                    os.write(fd, ((answer(shown) if callable(answer) else answer) + "\n").encode())
                    continue
                if select.select([fd], [], [], 0.2)[0]:
                    try:
                        data = os.read(fd, 4096)
                    except OSError:
                        break
                    if not data:
                        break
                    shown += data.decode("utf-8", "replace")
        finally:
            os.close(fd)
            if time.monotonic() >= deadline:
                os.kill(pid, 9)
            status = os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
        if status and not code and "If you did choose a password, run this again" in shown and not again:
            return self.talk(argv, *answers, again=True)  # as in keys(), above
        self.assertEqual((status, [w for w, _ in waiting]), (code, []), shown)
        for secret in (FAKE, FAKE_2):
            self.assertNotIn(secret[9:-4], shown)
        return shown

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

    def two_keys(self):
        """An Omarchy keyring with two keys, and another app's password."""
        self.passwordless()
        self.keys("add", "main", "--provider", "OpenRouter", "--project", "demo,x", "--expires", "2099-01-01",
                  stdin=FAKE + "\n")
        self.keys("add", "judge", "--provider", "OpenRouter", "--var", "JUDGE_API_KEY", stdin=FAKE_2 + "\n")
        self.python("Secret.password_store_sync(Secret.Schema.new('org.example.App', 0, {}), {}, None, 'App', "
                    "'other-app-password', None)")
        self.before = json.loads(self.keys("list", "--json").stdout)

    def python(self, code):
        """Something the CLI can't do, on the test's own keyring."""
        r = subprocess.run([sys.executable, "-c", "import gi; gi.require_version('Secret', '1')\n"
                            "from gi.repository import Secret\nimport sys; sys.path.insert(0, %r)\n"
                            "from keyslib.store import KeyringStore\n%s" % (str(ROOT), code)],
                           env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stdout)

    def assert_moved(self):
        self.assertEqual(json.loads(self.keys("list", "--json").stdout), self.before)  # every detail kept
        self.sees("main", FAKE)
        self.keys("run", "--key", "judge", "--", "sh", "-c", 'test "$JUDGE_API_KEY" = "%s"' % FAKE_2)
        old, new = self.file("Default_keyring"), self.file("API_keys")
        self.assertTrue(new.startswith(b"GnomeKeyring\n"))
        for secret in (FAKE, FAKE_2):
            self.assertNotIn(secret.encode(), old + new)
        self.assertNotIn(b"dev.keypaa.keys", old)
        self.assertIn(b"other-app-password", old)  # not ours: untouched

    def assert_untouched(self):
        self.assertFalse(os.path.exists(os.path.join(self.keyrings, "API_keys.keyring")))
        self.assertIn(FAKE.encode(), self.file("Default_keyring"))
        self.assertEqual(json.loads(self.keys("list", "--json").stdout), self.before)

    @staticmethod
    def doctor_code():
        """The doctor also fails on a machine without wl-clipboard (CI)."""
        return 0 if shutil.which("wl-copy") and shutil.which("wl-paste") else 1


class IntegrationTest(Sandbox):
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

    # -- keys encrypt

    def test_encrypt_moves_every_key_and_nothing_else(self):
        self.two_keys()
        dry = self.keys("encrypt", "--dry-run").stdout
        self.assertIn("2 keys to move", dry)
        self.keys("encrypt", code=1)  # not a terminal, no --yes
        self.assert_untouched()
        with self.password_window(PASSWORD) as asked:
            out = self.keys("encrypt", "--yes").stdout
        self.assertEqual(len(asked), 1 + self.slips)
        self.assertIn("Removed the unencrypted originals", out)
        self.assert_moved()
        self.assertIn("already in their own encrypted keyring", self.keys("encrypt").stdout)
        self.assertIs(json.loads(self.keys("_installed").stdout)["plaintext"], False)
        self.keys("scan", self.home)
        # New keys go there too, with no warning, and the rest of a key's life works.
        added = self.keys("add", "third", "--provider", "OpenRouter", stdin=FAKE + "\n")
        self.assertEqual(added.stderr, "")
        self.assertNotIn(FAKE.encode(), self.on_disk())
        self.keys("edit", "third", "--rename", "fourth")
        self.keys("add", "fourth", "--force", stdin=FAKE_2 + "\n")
        self.sees("fourth", FAKE_2)
        self.keys("rm", "fourth", "--yes")

        # The next session: locked until its password is typed, once.
        self.start("API_5fkeys")
        self.assertIn("the keyring is locked", self.keys("list", code=1).stderr)
        self.assertIn("the keyring is locked", self.keys("add", "new", "--provider", "OpenRouter",
                                                         stdin=FAKE + "\n", code=1).stderr)
        self.assertIn("locked until you use a key", self.keys("doctor", code=self.doctor_code()).stdout)
        self.assertIn("no expiry date was checked", self.keys("remind", "now").stderr)
        # An agent is told to wait and the user is asked, once; no window opens.
        self.assertEqual(self.notifications(), 1)
        with self.password_window() as asked:
            for argv in (["vars"], ["run", "--key", "main", "--", "true"]):
                self.assertIn("the user has just been asked", self.keys(*argv, code=1).stderr)
        self.assertEqual((asked, self.notifications()), ([], 1))
        with open(self.sent, encoding="utf-8") as f:
            self.assertIn("--exec|%s|unlock|" % (ROOT / "bin" / "keys"), f.read())
        mark = os.path.join(self.runtime, "keys-unlocked")  # what the panel watches
        with self.password_window("-"):
            self.assertIn("the keyring is locked", self.keys("unlock", code=1).stderr)
        self.assertFalse(os.path.exists(mark))
        with self.password_window("wrong", PASSWORD) as asked:
            self.assertIn("Unlocked: 2 keys", self.keys("unlock").stdout)
        self.assertEqual(len(asked), 2)
        self.assertTrue(os.path.exists(mark))
        self.assertFalse(os.path.exists(os.path.join(self.runtime, "keys-asked")))
        self.assert_moved()

    def test_encrypt_cancelled_or_with_a_blank_password(self):
        self.two_keys()
        with self.password_window("-"):
            self.assertIn("Cancelled; nothing changed", self.keys("encrypt", "--yes", code=1).stdout)
        self.assert_untouched()
        with self.password_window("", "yes"):  # "Store passwords unencrypted?"
            self.assertIn("a blank password means no encryption", self.keys("encrypt", "--yes", code=1).stderr)
        self.assert_untouched()

    def test_encrypt_picks_up_where_it_stopped(self):
        self.two_keys()
        # Stopped after copying one key, before removing anything.
        with self.password_window(PASSWORD):
            self.python("s = KeyringStore(prompt=False); assert s.create_encrypted()\n"
                        "s.copy_in([i for i in s.outside_encrypted() if i.get_attributes()['name'] == 'main'][0])")
        self.assertIn(FAKE.encode(), self.file("Default_keyring"))
        self.assertEqual(json.loads(self.keys("list", "--json").stdout), self.before)  # each key once
        self.assertIn("keys encrypt", self.keys("edit", "main", "--project", "y", code=1).stderr)
        # Locked, half of the list must not pass for all of it.
        self.start("API_5fkeys")
        self.assertIn("the keyring is locked", self.keys("list", code=1).stderr)
        with self.password_window(PASSWORD):
            self.keys("encrypt", "--yes")
        self.assert_moved()

    def test_encrypt_stops_when_two_copies_differ(self):
        self.two_keys()
        with self.password_window(PASSWORD):
            self.python("s = KeyringStore(prompt=False); assert s.create_encrypted() or s.create_encrypted()\n"
                        "from keyslib import store\n"
                        "s.store({'name': 'main', 'provider': 'OpenRouter'}, 'not-the-same-value', store.ENCRYPTED)")
        r = self.keys("encrypt", "--yes", code=1)
        self.assertIn("main is in both keyrings with different values", r.stderr)
        self.assertIn(FAKE.encode(), self.file("Default_keyring"))
        self.assertIn(FAKE_2.encode(), self.file("Default_keyring"))
        # The way out it gives: the right value replaces both copies.
        self.keys("add", "main", "--force", stdin=FAKE + "\n")
        self.keys("encrypt", "--yes")
        self.sees("main", FAKE)
        self.assertNotIn(b"dev.keypaa.keys", self.file("Default_keyring"))

    def test_the_omarchy_windows_commands(self):
        """What PasswordWindow.qml runs, with the password on stdin."""
        self.two_keys()
        self.assertIn("blank password", self.keys("_create", stdin="", code=1).stderr)
        self.assertIn("too long", self.keys("_create", stdin="x" * 5000, code=1).stderr)
        self.assert_untouched()
        self.assertEqual(self.keys("_create", stdin=PASSWORD).stdout, "")
        self.assertIn("already there", self.keys("_create", stdin="another one altogether", code=1).stderr)
        self.keys("encrypt", "--yes")
        self.assert_moved()
        self.start("API_5fkeys")
        self.assertEqual(self.keys("_unlock", stdin="wrong", code=2).stderr, "")
        self.assertIn("the keyring is locked", self.keys("list", code=1).stderr)
        self.keys("_unlock", stdin=PASSWORD)
        self.assertTrue(os.path.exists(os.path.join(self.runtime, "keys-unlocked")))
        self.keys("_unlock", stdin="anything")  # already open
        self.assert_moved()

    def test_encrypt_when_there_is_nothing_to_do(self):
        self.start("login", PASSWORD)
        self.assertIn("already encrypted", self.keys("encrypt", "--yes").stdout)
        self.assertFalse(os.path.exists(os.path.join(self.keyrings, "API_keys.keyring")))

    def test_encrypt_before_the_first_key(self):
        self.passwordless()
        with self.password_window(PASSWORD):
            self.assertIn("New keys go there", self.keys("encrypt", "--yes").stdout)
        self.assertEqual(self.keys("add", "main", "--provider", "OpenRouter", stdin=FAKE + "\n").stderr, "")
        self.assertNotIn(FAKE.encode(), self.on_disk())

    def test_no_secret_service(self):
        for argv in (["list"], ["copy", "main"], ["add", "main", "--provider", "OpenRouter"], ["scan"]):
            r = self.keys(*argv, stdin=FAKE + "\n", code=1)
            self.assertIn("no Secret Service is running", r.stderr, argv)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertIn("no Secret Service is running", self.keys("doctor", code=1).stdout)

    def test_no_session_bus(self):
        self.env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + os.path.join(self.tmp, "nothing")
        self.assertIn("desktop session", self.keys("list", code=1).stderr)


if __name__ == "__main__":
    unittest.main()
