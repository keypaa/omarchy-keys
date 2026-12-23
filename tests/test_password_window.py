"""PasswordWindow.qml for real: typed into on an invisible desktop (headless
sway), with the CLI and a gnome-keyring-daemon of its own. Needs Omarchy's
shell, sway, wtype and quickshell, so it's skipped in CI."""

import hashlib
import os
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
import qs.Ui
ShellRoot {
  PluginBarApi { id: api; pluginId: "keypaa.keys"; moduleName: "keypaa.keys"; barSize: 34; foreground: "#dddddd" }
  PanelWindow {
    anchors { top: true; left: true; right: true }
    implicitHeight: 34
    Item { id: host; anchors.right: parent.right; width: 40; height: 34 }
    Component.onCompleted: {
      var c = Qt.createComponent("file://%s/Panel.qml")
      if (c.status !== Component.Ready) { console.log("BROKEN " + c.errorString()); return }
      c.createObject(host, { moduleName: "keypaa.keys", height: 34, bar: api })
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

    def test_choose_a_password_then_unlock_with_it(self):
        password = "pä ss " + integration.PASSWORD
        self.two_keys()
        self.desktop()
        encrypt = self.start_keys("encrypt", "--yes")
        self.state("open")
        self.type("-k", "Return")  # blank
        time.sleep(1.2)
        self.type("one", "-k", "Return")
        self.type("two", "-k", "Return")  # not the same: from the start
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
        time.sleep(1.2)
        self.type(password, "-k", "Return")
        self.state("unlocked")
        self.assertIn("Unlocked: 2 keys", self.finish(unlock))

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


if __name__ == "__main__":
    unittest.main()
