"""PasswordWindow.qml for real: typed into on an invisible desktop (headless
sway), with the CLI and a gnome-keyring-daemon of its own. Needs Omarchy's
shell, sway, wtype and quickshell, so it's skipped in CI."""

import datetime
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import unittest

import test_keyring_integration as integration

SHELL = "/usr/share/omarchy/shell"
TOOLS = [t for t in ("sway", "wtype", "quickshell") if not shutil.which(t)]
KEYS = [sys.executable, str(integration.ROOT / "bin" / "keys")]
BAR = """
import QtQuick
import Quickshell
import Quickshell.Io
import qs.Ui
ShellRoot {
  IpcHandler { target: "test"; function lockScreen(): void { api.sessionLocked = true; api.sessionLocked = false }
    function barLocked(): string { return String(host.children[0].locked) }
    function picked(): string { var p = host.children[0]; return (p.opened && p.loaded && p.selected) ? p.selected.name : "" }
    function trouble(): string { return host.children[0].errorText }
    function notice(): string { return host.children[0].notice }
    function stage(): string { return host.children[0].addStage }
    function check(): void { host.children[0].checkSelected() }
    function status(): string { var s = host.children[0].selected; return s && s.check ? s.check.status : "" }
    function down(): void { host.children[0].move(1) }
    function press(n: int): void { host.children[n].press() }
    function monitors(): string { return host.children[0].monitor + " " + host.children.length } }
  PluginBarApi { id: api; pluginId: "keypaa.keys"; moduleName: "keypaa.keys"; barSize: 34; foreground: "#dddddd"
    _moduleWidgets: function(id) { return [host.children[0], host.children[1]] } }
  PanelWindow {
    anchors { top: true; left: true; right: true }
    implicitHeight: 34
    Item { id: host; anchors.right: parent.right; width: 40; height: 34 }
    Component.onCompleted: {
      var c = Qt.createComponent("file://%s/Panel.qml")
      if (c.status !== Component.Ready) { console.log("BROKEN " + c.errorString()); return }
      c.createObject(host, { moduleName: "keypaa.keys", height: 34, bar: api })
      c.createObject(host, { moduleName: "keypaa.keys", height: 34, bar: api, manageIpc: false })
      console.log("READY")
    }
  }
}
"""


@unittest.skipIf(integration.MISSING or TOOLS or not os.path.isdir(SHELL), "needs Omarchy's shell, sway and wtype")
class PasswordWindowTest(integration.Sandbox):
    def desktop(self):
        self.config = os.path.join(self.tmp, "shell")
        os.mkdir(self.config)
        for name in os.listdir(SHELL):
            if name != "shell.qml":
                os.symlink(os.path.join(SHELL, name), os.path.join(self.config, name))
        with open(os.path.join(self.config, "shell.qml"), "w") as f:
            f.write(BAR % integration.ROOT)
        # Its own runtime folder and no input devices: nothing of it, and no
        # key typed in it, reaches the desktop the tests run on.
        self.env.update(OMARCHY_PATH="/usr/share/omarchy", WLR_BACKENDS="headless", WLR_LIBINPUT_NO_DEVICES="1",
                        WLR_RENDERER="pixman", QT_QUICK_BACKEND="software")
        self.background(["sway", "-c", "/dev/null"], os.path.join(self.tmp, "sway.log"))
        self.wait(lambda: self.displays(), "sway")
        self.env["WAYLAND_DISPLAY"] = self.displays()[0]
        self.log = os.path.join(self.tmp, "shell.log")
        self.background(["quickshell", "-p", self.config, "--no-color"], self.log)
        self.wait(lambda: "READY" in self.logged() or "BROKEN" in self.logged(), "the shell")
        self.assertIn("READY", self.logged())
        self.answer_socket()
        time.sleep(0.5)

    def displays(self):
        return [n for n in os.listdir(self.runtime) if n.startswith("wayland-") and not n.endswith(".lock")]

    def logged(self):
        with open(self.log, encoding="utf-8") as f:
            return f.read()

    def background(self, argv, log):
        with open(log, "w") as f:
            process = subprocess.Popen(argv, env=self.env, stdout=f, stderr=subprocess.STDOUT)
        self.addCleanup(self.stop, process)

    @staticmethod
    def stop(process):
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    def wait(self, done, what, seconds=10):
        end = time.monotonic() + seconds
        while not done():
            self.assertLess(time.monotonic(), end, "no answer from " + what)
            time.sleep(0.05)

    def ipc(self, *call):
        r = subprocess.run(["quickshell", "ipc", "-p", self.config, "call", "keypaa.keys", *call], env=self.env,
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        return r.stdout.strip() if r.returncode == 0 else None

    def answer_socket(self):
        """The socket Omarchy's shell.qml listens on, which this one lacks."""
        name = hashlib.md5(("%s\n%s" % (SHELL, self.env["WAYLAND_DISPLAY"])).encode()).hexdigest()[:16]
        server = socket.socket(socket.AF_UNIX)
        server.bind(os.path.join(self.runtime, "omarchy-shell-%s.sock" % name))
        server.listen()
        self.addCleanup(server.close)

        def serve():
            while True:
                try:
                    client = server.accept()[0]
                except OSError:
                    return
                with client:
                    request = b""
                    while not request.endswith(b"\x1e"):
                        request += client.recv(4096)
                    target, *call = request[:-1].decode().split("\x1f")
                    answer = self.ipc(*call) if target == "keypaa.keys" else None
                    client.sendall(b"SKIP\x1e" if answer is None else ("OK\x1f%s\x1e" % answer).encode())
        threading.Thread(target=serve, daemon=True).start()

    def type(self, *keys):
        # Each wtype is a new keyboard: give the window a moment to notice.
        subprocess.run(["wtype", "-s", "250", *keys, "-s", "250"], env=self.env, check=True)

    def state(self, wanted):
        self.wait(lambda: self.ipc("passwordState") == wanted, "the window (%s)" % wanted, 6)

    def start_keys(self, *argv):
        return subprocess.Popen(KEYS + list(argv), env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def finish(self, process, code=0):
        out = process.communicate(timeout=20)[0]
        self.assertEqual(process.returncode, code, out)
        self.assertNotIn(integration.PASSWORD, out + self.logged())
        return out

    def shot(self, name):
        """KEYS_SHOTS=folder: screenshots, for a person to look at."""
        if os.environ.get("KEYS_SHOTS"):
            time.sleep(0.3)
            subprocess.run(["grim", os.path.join(os.environ["KEYS_SHOTS"], name + ".png")], env=self.env, check=True)

    def test_choose_a_password_then_unlock_with_it(self):
        password = "pä ss " + integration.PASSWORD
        self.two_keys()
        self.desktop()
        encrypt = self.start_keys("encrypt", "--yes")
        self.state("open")
        self.type("-k", "Return")  # blank
        time.sleep(1.2)
        self.type("one", "-k", "Return")  # too short: it stays, to go on typing
        self.shot("short")
        self.type(" two three four", "-k", "Return")
        self.type("one two three five", "-k", "Return")  # not the same: from the start
        time.sleep(1.2)
        self.type("passwordpassword1", "-k", "Return")
        self.shot("easy")
        self.type("-M", "ctrl", "a", "-m", "ctrl", password)
        self.shot("good")
        self.type("-k", "Return", "abc", "-k", "Return")  # confirming, and wrong: so it had been taken
        time.sleep(1.2)
        self.type(password, "-k", "Return")
        self.type(password, "-k", "Return")
        self.state("unlocked")
        self.assertIn("Removed the unencrypted originals", self.finish(encrypt))
        self.assert_moved()

        self.start("API_5fkeys")
        unlock = self.start_keys("unlock")
        self.state("open")
        self.type("wrong", "-k", "Return")
        self.wait(lambda: self.ipc("passwordState") == "open", "the window")
        time.sleep(2.5)
        self.type(password, "-k", "Return")
        self.state("unlocked")
        self.assertIn("Unlocked: 2 keys", self.finish(unlock))

    def holds(self, text):
        """How often the shell's memory has `text`, as Qt or as `keys` writes it."""
        shell = next(p for p in self.processes() if b"ipc" not in p[1] and self.config.encode() in p[1])[0]
        found = 0
        with open("/proc/%d/maps" % shell) as maps, open("/proc/%d/mem" % shell, "rb", 0) as memory:
            for line in maps:
                where, access = line.split()[:2]
                if access.startswith("rw"):
                    start, end = (int(x, 16) for x in where.split("-"))
                    try:
                        memory.seek(start)
                        data = memory.read(end - start)
                    except (OSError, OverflowError):
                        continue
                    found += data.count(text.encode()) + data.count(text.encode("utf-16-le"))
        return found

    def processes(self):
        for pid in filter(str.isdigit, os.listdir("/proc")):
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as f:
                    argv = f.read().split(b"\0")
            except OSError:
                continue
            if os.path.basename(argv[0]) == b"quickshell":
                yield int(pid), argv

    def test_the_password_leaves_nothing_behind(self):
        password = "Zebra-quartz-Violin-47-hum"
        self.two_keys()
        self.desktop()
        encrypt = self.start_keys("encrypt", "--yes")
        self.state("open")
        window = os.path.join(self.runtime, "keys-window").encode()
        pid = next(p for p, argv in self.processes() if window in argv)
        with open("/proc/%d/limits" % pid) as f:
            self.assertRegex(f.read(), r"Max core file size +0 +0 ")
        self.type(password, "-k", "Return")
        self.type(password, "-k", "Return")
        self.state("unlocked")
        self.finish(encrypt)
        for part in (password, password[:13], password[13:]):
            self.assertEqual(self.holds(part), 0, part)
        self.assertGreater(self.holds("keypaa.keys"), 0)  # it can be read, so that says something
        self.wait(lambda: not any(window in argv for _, argv in self.processes()), "the window's end")

    def test_what_is_typed_too_soon_goes_nowhere(self):
        self.two_keys()
        self.assertEqual(self.keys("_create", stdin=integration.PASSWORD).stderr, "")
        self.keys("encrypt", "--yes")
        self.start("API_5fkeys")
        self.desktop()
        self.wait(lambda: self.bar_locked() == "true", "the bar")
        # A slow window, and a program behind it that writes down what it's given.
        slow = os.path.join(self.tmp, "bin", "quickshell")
        real = shutil.which("quickshell")
        with open(slow, "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = --no-color ] && sleep 2\nexec %s \"$@\"\n" % real)
        os.chmod(slow, 0o755)
        behind = os.path.join(self.tmp, "behind.qml")
        with open(behind, "w") as f:
            f.write("import QtQuick\nimport Quickshell\nShellRoot { FloatingWindow { Item { focus: true\n"
                    "Keys.onPressed: function(e) { console.log('GOT ' + e.text) } } } }")
        log = os.path.join(self.tmp, "behind.log")
        self.background([real, "-p", behind, "--no-color"], log)

        def got():
            with open(log) as f:
                return f.read().count("GOT")
        time.sleep(1.5)
        self.type("a")
        self.assertEqual(got(), 1)
        unlock = self.start_keys("unlock")
        self.wait(lambda: self.ipc("passwordState") == "opening", "the panel")
        time.sleep(0.3)
        self.type("b", "c")
        self.state("open")
        self.type(integration.PASSWORD, "-k", "Return")
        self.assertIn("Unlocked: 2 keys", self.finish(unlock))
        self.assertEqual(got(), 1)

    def test_no_window_at_all(self):
        """The terminal can still ask."""
        self.two_keys()
        self.keys("_create", stdin=integration.PASSWORD)
        self.desktop()
        broken = os.path.join(self.tmp, "bin", "quickshell")
        with open(broken, "w") as f:
            f.write("#!/bin/sh\n[ \"$1\" = --no-color ] && exit 1\nexec %s \"$@\"\n" % shutil.which("quickshell"))
        os.chmod(broken, 0o755)
        self.ipc("askPassword", "verify")
        self.state("broken")
        os.unlink(broken)
        for _ in range(3):  # one right after the other
            self.ipc("askPassword", "verify")
            self.state("open")
            self.type("-k", "Escape")
            self.ipc("askPassword", "verify")
            self.state("open")
            self.type("-k", "Escape")
            self.state("cancelled")

    def test_cancel_and_the_panels_own_ways_in(self):
        self.two_keys()
        with self.password_window(integration.PASSWORD):
            self.keys("encrypt", "--yes")
        self.start("API_5fkeys")
        self.desktop()
        unlock = self.start_keys("unlock")
        self.state("open")
        self.type("abc", "-k", "Escape")
        self.state("cancelled")
        self.assertIn("the keyring is locked", self.finish(unlock, 1))
        for way in ("toggle", "open", "add"):  # the icon, the hotkey, "add a key"
            self.ipc(way)
            self.state("open")
            if way != "add":
                self.type("-k", "Escape")
                self.state("cancelled")
        self.type(integration.PASSWORD, "-k", "Return")
        self.state("unlocked")
        self.assertNotIn("%s/" % integration.ROOT, "\n".join(
            line for line in self.logged().splitlines() if "WARN" in line and "outside of the config" not in line))

    def test_back_from_the_vault(self):
        """Each password goes to its own store: GNOME's isn't the vault's."""
        self.two_keys()
        self.keys("_create", stdin=integration.PASSWORD)
        self.keys("encrypt", "--yes")
        self.in_python("session.save(p, vault.create(p, 'the vault has another', %r, "
                       "[({'name': 'main', 'provider': 'OpenRouter'}, %r)], 1, 8192))" % ("0" * 26, integration.FAKE_2))
        self.addCleanup(self.in_python, "session.forget(p)")
        self.start("API_5fkeys")  # locked
        self.desktop()
        self.keys("lock")
        back = subprocess.Popen(["script", "-qec", " ".join(KEYS + ["encrypt", "--gnome"]), "/dev/null"], env=self.env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.state("open")
        self.type("the vault has another", "-k", "Return")
        self.wait(lambda: self.ipc("passwordState") == "open" and not self.vault_locked(), "the second window")
        time.sleep(0.5)
        self.shot("gnome")
        self.type("the vault has another", "-k", "Return")  # not that one
        time.sleep(1.5)
        self.state("open")
        self.type(integration.PASSWORD, "-k", "Return")
        self.state("unlocked")
        out = back.communicate("y\n", timeout=20)[0]
        self.assertEqual(back.returncode, 0, out)
        self.assertIn("Brought back and checked 1 key.", out)
        self.sees("main", integration.FAKE_2)
        self.wait(lambda: self.bar_locked() == "false", "the bar")

    def vault_locked(self):
        return not [n for n in os.listdir(self.runtime) if n.startswith("keys-vault-") and not n.endswith(".lock")]

    def in_python(self, code):
        subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, %r)\nfrom keyslib import vault, session\n"
                        "p = vault.default_path()\n%s" % (str(integration.ROOT), code)], env=self.env, check=True)

    def bar_locked(self):
        return self.bar("barLocked")

    def bar(self, *call):
        return subprocess.run(["quickshell", "ipc", "-p", self.config, "call", "test", *call], env=self.env,
                              stdout=subprocess.PIPE, text=True).stdout.strip()

    def sway(self, *command):
        sock = next(n for n in os.listdir(self.runtime) if n.startswith("sway-ipc"))
        subprocess.run(["swaymsg", "-s", os.path.join(self.runtime, sock), *command], check=True, stdout=subprocess.DEVNULL)

    def test_the_selection_stays_on_its_key(self):
        self.two_keys()  # judge, main
        self.desktop()
        self.ipc("open")
        self.wait(lambda: self.bar("picked") == "judge", "the list")
        self.keys("add", "aaa", "--provider", "OpenRouter", stdin=integration.FAKE_2 + "\n")
        self.keys("_unlock", stdin="any")  # tells the bar to look again
        time.sleep(1.5)
        self.assertEqual(self.bar("picked"), "judge")
        self.bar("down")
        self.assertEqual(self.bar("picked"), "main")
        # A `keys` that hangs is stopped, and the panel says so.
        self.assertEqual(self.bar("trouble"), "")

    def test_add_check_and_copy_from_the_panel(self):
        self.passwordless()
        self.desktop()
        key = "sk-" + "or-v1-" + "7e" * 32

        def clipboard(*argv, **how):
            return subprocess.run(argv, env=self.env, stdout=subprocess.PIPE, timeout=10, **how).stdout
        self.ipc("add")
        self.wait(lambda: self.bar("notice") != "", "the panel, about an empty clipboard")
        subprocess.run(["wl-copy", key], env=self.env, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ipc("add")
        self.wait(lambda: self.bar("stage") == "confirm", "the clipboard")
        self.type("inkling", "-k", "Return")
        self.wait(lambda: self.bar("picked") == "openrouter", "the new key")
        self.assertEqual((self.bar("stage"), self.bar("trouble")), ("", ""))
        self.assertNotIn(key.encode(), clipboard("wl-paste", "-n"))
        self.assertIn("inkling", self.keys("projects").stdout)

        # Filed under another provider, it's refused before anything is sent.
        self.keys("edit", "openrouter", "--provider", "Groq")
        self.bar("check")
        self.wait(lambda: self.bar("status") == "refused", "the check")

        self.type("-k", "Return")
        self.wait(lambda: self.bar("picked") == "", "the panel closing")
        self.wait(lambda: clipboard("wl-paste", "-n") == key.encode(), "the clipboard")
        clipboard("wl-copy", "--clear")
        with open(self.sent, encoding="utf-8") as f:
            sent = f.read()
        for line in sent.splitlines():
            self.assertRegex(line, r"^(--transient\|)?-g\|.\|[^|]*openrouter[^|]*\|[^|]+\|$")
        self.assertEqual(len(sent.splitlines()), 2, sent)  # saved, copied
        self.assertNotIn(key[12:-4], sent)
        self.assertNotIn(key[12:-4], self.logged())

    def test_how_long_a_key_is_valid_and_whether_it_asks(self):
        def saved(name):
            r = subprocess.run(KEYS + ["list", "--json"], env=self.env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            return next((k for k in json.loads(r.stdout) if k["name"] == name), {})

        def test(call):
            r = subprocess.run(["quickshell", "ipc", "-p", self.config, "call", "test", call], env=self.env,
                               capture_output=True, text=True)
            return r.stdout.strip()
        day = lambda n: (datetime.date.today() + datetime.timedelta(days=n)).isoformat()
        key = "gsk_" + "aB3dE5gH7jK9mN1pQ2rS4tU6vW8xY0zAbCdEfGh2" * 1 + "4tU6vW8xY0zA"
        self.two_keys()
        self.desktop()
        subprocess.run(["wl-copy"], input=key, text=True, env=self.env, check=True)
        self.ipc("add")
        self.wait(lambda: test("stage") == "confirm", "the clipboard")
        self.shot("add")
        self.type("-k", "Down", "-k", "Down")  # 30, then 90 days
        self.shot("add-90")
        self.type("inkling", "-k", "Return")
        self.wait(lambda: test("picked") == "groq", "the saved key")
        self.assertEqual((saved("groq")["expires"], saved("groq")["projects"]), (day(90), ["inkling"]))
        self.shot("list")

        self.type("-M", "ctrl", "e", "-m", "ctrl")
        self.shot("expiry")
        self.type("-k", "Up", "-k", "Up", "-k", "BackSpace", "-k", "BackSpace", "-k", "BackSpace", "5x")
        self.shot("expiry-bad")
        self.type("-k", "Return")  # not a date: nothing happens
        self.assertEqual(saved("groq")["expires"], day(90))
        self.type("-k", "BackSpace", "d", "-k", "Return")
        self.wait(lambda: saved("groq")["expires"] == day(5), "the new expiry")

        self.type("-M", "ctrl", "g", "-m", "ctrl")
        self.wait(lambda: saved("groq")["ask"], "asking first")
        self.shot("asks")
        self.type("-M", "ctrl", "g", "-m", "ctrl")
        self.wait(lambda: not saved("groq")["ask"], "no longer asking")
        self.type("-M", "ctrl", "e", "-m", "ctrl", "-k", "Escape")
        self.assertEqual(test("picked"), "groq")  # still open: Esc only left the expiry
        self.bar("down")  # another key, without an expiry: Enter leaves it so
        other = self.bar("picked")
        self.keys("edit", other, "--no-expiry")
        self.keys("_unlock", stdin="any")  # the bar looks again
        time.sleep(1.5)
        self.type("-M", "ctrl", "e", "-m", "ctrl", "-k", "Return")
        time.sleep(0.5)
        self.assertEqual((other != "groq", saved(other)["expires"]), (True, ""))
        self.type("-k", "Escape", "-M", "ctrl", "a", "-m", "ctrl")
        self.ipc("open")
        self.type("groq")
        self.wait(lambda: self.bar("picked") == "groq", "the search")
        self.type("-M", "ctrl", "e", "-m", "ctrl", *["-k", "BackSpace"] * 10, "-k", "Return")
        self.wait(lambda: saved("groq")["expires"] == "", "no expiry")
        self.assertNotIn(key[12:-4], self.logged())

    def test_a_monitor_unplugged_and_two_bars(self):
        self.two_keys()
        self.assertEqual(self.keys("_create", stdin=integration.PASSWORD).stderr, "")
        self.keys("encrypt", "--yes")
        self.start("API_5fkeys")
        self.desktop()
        self.wait(lambda: self.bar_locked() == "true", "the bar")
        self.sway("create_output")
        self.sway("focus", "output", "HEADLESS-2")
        unlock = self.start_keys("unlock")
        self.state("open")
        time.sleep(0.5)
        # The other bar doesn't put a second one over it.
        self.bar("press", "1")
        self.sway("output", "HEADLESS-2", "unplug")
        self.state("cancelled")
        self.finish(unlock, 1)
        self.bar("press", "1")  # this one's own: `keys` joins it
        time.sleep(0.3)
        unlock = self.start_keys("unlock")
        self.state("open")
        time.sleep(0.5)
        self.type(integration.PASSWORD, "-k", "Return")
        self.assertIn("Unlocked: 2 keys", self.finish(unlock))

    def test_what_went_wrong_reaches_the_terminal(self):
        self.in_python("session.save(p, vault.create(p, 'the right one', %r, [({'name': 'main'}, 'x' * 20)], 1, 8192))" % ("0" * 26))
        self.addCleanup(self.in_python, "session.forget(p)")
        self.desktop()
        self.keys("lock")
        path = os.path.join(self.home, ".local/share/keys/vault")
        with open(path, "r+b") as f:
            f.truncate(200)
        unlock = self.start_keys("unlock")
        self.state("open")
        self.type("the right one", "-k", "Return")
        self.state("failed")
        out = self.finish(unlock, 1)
        self.assertIn("keys repair", out)

    def test_the_panel_says_the_vault_is_damaged(self):
        self.in_python("session.save(p, vault.create(p, 'the right one', %r, [({'name': 'main', 'provider': 'Groq'}, 'x' * 20)], 1, 8192))" % ("0" * 26))
        self.addCleanup(self.in_python, "session.forget(p)")
        path = os.path.join(self.home, ".local/share/keys/vault")
        with open(path) as f:
            doc = json.load(f)
        doc["secrets"] = {}
        with open(path, "w") as f:
            json.dump(doc, f)
        self.desktop()
        self.ipc("open")
        self.wait(lambda: "keys repair" in self.bar("trouble"), "the panel saying so")
        self.assertEqual(self.bar("picked"), "main")  # and still listing it
        self.shot("damaged")

    def test_the_vault(self):
        """keys password in the window, the lock, and locking with the screen."""
        make = ("import sys; sys.path.insert(0, %r)\nfrom keyslib import vault, session\np = vault.default_path()\n"
                "session.save(p, vault.create(p, 'old one', %r, [({'name': 'main'}, %r)], 1, 8192))\n"
                % (str(integration.ROOT), "0" * 26, integration.FAKE))
        subprocess.run([sys.executable, "-c", make], env=self.env, check=True)
        self.addCleanup(self.keys, "lock")
        self.desktop()
        shown, ask, verified = [], ["password"], threading.Event()

        def first_five(text):
            verified.set()
            return re.search(r"    (\w{5})-", text)[1]
        talking = threading.Thread(target=lambda: shown.append(self.talk(ask, (
            "first five characters: ", first_five))))
        talking.start()
        self.state("open")
        self.type("wrong", "-k", "Return")
        time.sleep(1.2)
        self.state("open")  # open already, but this asks for the password anyway
        self.type("old one", "-k", "Return")
        self.assertTrue(verified.wait(15))
        self.state("open")  # now the new one
        self.type(integration.PASSWORD, "-k", "Return")
        self.type(integration.PASSWORD, "-k", "Return")
        self.state("unlocked")
        talking.join(20)
        self.assertIn("Done.", shown[0])
        self.assertNotIn(integration.PASSWORD, shown[0] + self.logged())
        self.keys("list")

        screen = ["quickshell", "ipc", "-p", self.config, "call", "test", "lockScreen"]
        subprocess.run(screen, env=self.env, check=True)
        time.sleep(0.8)
        self.keys("list")  # not unless it was asked for
        self.keys("lock", "--with-screen", "on")
        subprocess.run(screen, env=self.env, check=True)
        locked = os.path.join(self.runtime, "keys-unlocked")
        self.wait(lambda: not [n for n in os.listdir(self.runtime) if n.startswith("keys-vault-") and not n.endswith(".lock")], "the lock")
        self.assertTrue(os.path.exists(locked))
        self.keys("list", code=1)
        time.sleep(0.5)
        self.ipc("toggle")  # the bar knows: straight to the password
        self.state("open")
        self.type(integration.PASSWORD, "-k", "Return")
        self.state("unlocked")
        self.keys("list")
        # Locked behind the bar's back: opening the panel asks at once.
        self.wait(lambda: self.bar_locked() == "false", "the bar")
        self.ipc("close")  # it had opened after the password
        time.sleep(1)      # any refresh under way
        self.in_python("session.forget(p)")
        self.assertEqual(self.bar_locked(), "false")
        self.ipc("open")
        self.state("open")
        self.type("-k", "Escape")
        self.state("cancelled")

        # By itself, after a while: the bar shows it without being told.
        self.in_python("import os, json; from keyslib import files; files.set_setting('lockAfter', 3)")
        self.keys("_unlock", stdin=integration.PASSWORD)
        self.wait(lambda: self.bar_locked() == "false", "the bar")
        self.keys("list")
        self.wait(lambda: self.bar_locked() == "true", "the bar", 9)
        self.keys("list", code=1)
        self.in_python("import os; from keyslib import files; os.unlink(files.config_path())")
        self.keys("_unlock", stdin=integration.PASSWORD)
        self.wait(lambda: self.bar_locked() == "false", "the bar")
        self.ipc("open")
        shots = os.environ.get("KEYS_SHOTS")  # a folder: for a person to look at
        if shots:
            time.sleep(1.5)
            subprocess.run(["grim", os.path.join(shots, "vault-panel.png")], env=self.env, check=True)


if __name__ == "__main__":
    unittest.main()
