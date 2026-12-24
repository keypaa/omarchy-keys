import QtQuick
import Quickshell
import qs.Commons as Commons

// The password window as a program of its own, started by `keys _window`: what
// was typed goes with it when it ends, instead of staying in the memory of
// Omarchy's shell all day.
//
// It answers on stdout, in its log, for whoever started it: never the password.
ShellRoot {
  id: root
  readonly property string folder: Quickshell.env("KEYS_WINDOW_FOLDER")
  function say(answer) { console.info("keys-window " + JSON.stringify(answer)) }

  Commons.Translations { id: strings; directory: "file://" + root.folder + "/i18n" }

  Component.onCompleted: {
    Quickshell.watchFiles = false
    var c = Qt.createComponent("file://" + root.folder + "/PasswordWindow.qml")
    if (c.status !== Component.Ready) { console.warn(c.errorString()); Qt.exit(1); return }
    var w = c.createObject(root, { keysBin: root.folder + "/bin/keys", strings: strings })
    w.onScreen.connect(function() { root.say({ state: "open" }) })
    w.checkingChanged.connect(function() { if (w.shown) root.say({ state: w.checking ? "checking" : "open" }) })
    w.finished.connect(function(ok, error) {
      root.say({ state: w.outcome, trouble: error })
      Qt.callLater(Qt.quit)
    })
    w.ask(Quickshell.env("KEYS_WINDOW_MODE"))
  }
}
