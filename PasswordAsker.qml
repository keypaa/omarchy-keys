import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland

// Asks for the password in a program of its own (`keys _window`, which shows
// PasswordWindow.qml), and says how that went. The password never comes here:
// this shell runs all day, and QML can't wipe what it has held.
Item {
  id: root

  required property string keysBin

  // PasswordWindow.qml says what they are; "" when it isn't asking.
  property string mode: ""
  readonly property bool shown: mode !== ""
  property bool up: false        // it's on screen
  property bool checking: false  // the password was typed
  // How the last one ended: "unlocked", "cancelled", "failed" (trouble says
  // why), or "broken": there was no window, so a terminal can ask instead.
  property string outcome: ""
  property string trouble: ""

  // ok: the keyring is open. error: what went wrong.
  signal finished(bool ok, string error)

  function ask(what) {
    if (shown) return
    outcome = ""
    trouble = ""
    up = false
    checking = false
    mode = what
    if (!program.running) program.start()  // else once the last one is gone
  }

  // Opened some other way while this was asking.
  function openedElsewhere() { if (mode === "unlock" && !checking) end("unlocked", "") }

  function end(how, error) {
    mode = ""
    trouble = error
    outcome = how
    covering.stop()
    program.ours = false
    if (program.running) program.running = false
    finished(how === "unlocked", error)
  }

  function heard(line) {
    var m = /keys-window (\{.*\})\s*$/.exec(line)
    if (m === null || !program.ours) return
    var said
    try { said = JSON.parse(m[1]) } catch (e) { return }
    if (said.state === "open") { checking = false; covering.start() }
    else if (said.state === "checking") checking = true
    else if (["unlocked", "cancelled", "failed"].indexOf(said.state) >= 0)
      end(said.state, String(said.trouble || "").slice(0, 300))
  }

  Process {
    id: program
    property bool ours: false  // started for what's asked now, and not answered
    function start() {
      command = [root.keysBin, "_window", root.mode]
      ours = true
      running = true
    }
    stdout: SplitParser { onRead: function(line) { root.heard(line) } }
    onRunningChanged: if (!running) Qt.callLater(gone)
    function gone() {
      if (running || !root.shown) return
      if (ours) root.end("broken", "keys: the password window couldn't open; run keys unlock in a terminal")
      else start()
    }
  }

  // Until the window is there, the keyboard is held here and goes nowhere: what's
  // typed too soon mustn't land in the program behind.
  Timer { id: covering; interval: 80; onTriggered: root.up = true }
  PanelWindow {
    visible: root.shown && !root.up
    implicitWidth: 1
    implicitHeight: 1
    color: "transparent"
    exclusionMode: ExclusionMode.Ignore
    WlrLayershell.namespace: "omarchy-keys-password-wait"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
  }
}
