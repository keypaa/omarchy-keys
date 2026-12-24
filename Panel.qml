import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// API keys: a key icon in the bar that opens a keyboard-driven panel.
//
// Type to fuzzy-search by name, provider or project; Up/Down (or Ctrl+J/K)
// move; Enter copies; Esc clears the search, then closes. Ctrl+V (or +)
// saves the key on the clipboard. The panel never sees a secret: it lists
// keys with `keys list --json` (names, providers and masked hints only),
// tests one with `keys check NAME` (Ctrl+T: the key goes only to its own
// provider, and only then), copies with `keys copy NAME`, which takes the secret from GNOME Keyring
// straight to the clipboard and clears it 30s later, and saves with
// `keys add --from-clipboard`, which reads the clipboard itself.
//
// `Panel` (qs.Ui) is both the bar widget and the panel's controller: it
// gives us `opened`, open()/close()/toggle(), and an IPC target, so
// `omarchy-shell shell toggle keypaa.keys` (the hotkey) works for free.
Panel {
  id: root
  moduleName: "keypaa.keys"
  ipcTarget: "keypaa.keys"
  // The panel answers its IPC target itself, to add `add` to the usual
  // open/close/toggle: `omarchy-shell keypaa.keys add` opens it
  // straight on adding the key on the clipboard, for a hotkey of its own.
  manageIpc: false

  // bin/keys sits next to this file in the repo, so the panel runs the CLI
  // from the same checkout and never depends on the shell's PATH.
  readonly property string keysBin: Model.localPath(Qt.resolvedUrl("bin/keys"))

  // ---- State. Plain QML properties; every binding that reads them
  //      re-evaluates when they change, which is all the "reactivity" QML has.
  property var entries: []
  property bool loaded: false
  property string errorText: ""
  // A passing remark ("the clipboard holds no key"), gone at the next keystroke.
  property string notice: ""
  property string query: ""
  property int selectedIndex: 0
  // For "expires in 5 days": the date the panel was opened on.
  property var today: new Date()
  // Keys that need attention (refused, expired, expiring) come first.
  readonly property var matches: Model.filter(Model.byAttention(entries, today), query)
  readonly property var selected: matches.length > 0
    ? matches[Util.clamp(selectedIndex, 0, matches.length - 1)] : null

  // Saving the copied key: "" (not saving), "checking" (asking `keys _sniff`
  // what the clipboard holds), "confirm" (showing it), "saving".
  property string addStage: ""
  property var sniffed: null
  property string addInput: ""
  property string pendingSelect: ""
  readonly property bool adding: addStage !== ""

  // The hero's line under the title, like Omarchy's own panels: a phrase
  // that changes every few seconds while the panel is open.
  property int phraseIndex: 0
  readonly property var phrases: [strings.t("phrase1"), strings.t("phrase2"), strings.t("phrase3"),
    strings.t("phrase4"), strings.t("phrase5"), strings.t("phrase6"), strings.t("phrase7"), strings.t("phrase8")]
  // Unless something needs attention: then the header says what, and stays.
  readonly property var attentionCounts: Model.summary(entries, today)
  readonly property string attentionText: {
    var parts = []
    var c = attentionCounts
    if (c.invalid) parts.push(strings.tn("metaInvalid", c.invalid).arg(Commons.I18n.formatNumber(c.invalid)))
    if (c.expired) parts.push(strings.tn("metaExpired", c.expired).arg(Commons.I18n.formatNumber(c.expired)))
    if (c.soon) parts.push(strings.tn("metaSoon", c.soon).arg(Commons.I18n.formatNumber(c.soon)))
    return parts.join(" · ")
  }
  // How long the key being added is valid, as typed or chosen; "" for no end.
  property string addSpan: ""
  // Ctrl+E: the key whose expiry is being typed on the search line, or null.
  property var expiring: null
  property string expiryInput: ""
  readonly property var newExpiry: Model.expiry(expiring ? expiryInput : addSpan, today)
  // Something is being typed other than a search.
  readonly property bool entering: adding || expiring !== null
  // Whether reminders are on (`keys remind status --json`): true, false, or
  // null when never set up. Off hides the bar mark too.
  property var reminders: null
  // The bar icon turns to an alert, in the urgent color, while a key is
  // refused or expired. Keys expiring soon only show in the panel.
  readonly property bool marked: Model.barMark(attentionCounts, reminders)
  // Added with `omarchy plugin add`, the panel works at once but `keys` isn't
  // in the terminal yet: install.sh does that, from a row in the panel.
  // null until `keys _installed` answers.
  property var installed: null
  property bool settingUp: false
  // The keyring has no password, so what's saved in it is readable on disk
  // (Omarchy's default). Said before a key goes in: at setup, while the
  // keyring holds none, and each time one is added. `keys doctor` has the rest.
  property bool plaintext: false
  // The keyring wants its password. Asked for only on a keystroke or click
  // here, never by a refresh; PasswordWindow takes it and gives it to `keys`.
  property bool locked: false
  // The keys have a keyring of their own, which can be locked from here.
  property bool lockable: false
  // They're in keys' own file, not in GNOME Keyring.
  property bool vault: false
  // Seconds until the kernel locks the vault by itself, when last asked.
  // Looked at again then: no polling, and used meanwhile it just starts over.
  // The clock stops while the computer sleeps, so opening the panel looks too.
  property int locksIn: 0
  Timer {
    id: lockTimer
    onTriggered: { root.refresh(); root.lookAgain() }
  }
  function lookAgain() { if (!installedProc.running) installedProc.running = true }
  // Opened with a key in the bar, though it may have locked since.
  property bool openedAsUnlocked: false
  // `keys _screen` locks them too, if the user chose that.
  readonly property bool screenLocked: !!bar && bar.sessionLocked === true
  onScreenLockedChanged: if (screenLocked) screenProc.running = true
  readonly property string installScript: Model.localPath(Qt.resolvedUrl("install.sh"))
  readonly property string heroMeta: adding ? strings.t("addTitle") : expiring ? expiring.name
    : attentionText !== "" ? attentionText : phrases[phraseIndex % phrases.length]

  // `bar` is injected by the shell after creation, so guard against null.
  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property int visibleRows: 6
  // Two lines (name and hint; provider, projects, status) like Omarchy's
  // own list panels.
  readonly property int rowHeight: Math.round((Style.font.body + Style.font.caption) * 1.35 + Style.spacing.rowPaddingX)
  // The key being tested, while its provider answers.
  property string checkingName: ""

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // Each open starts fresh: empty search, first row, the keyring re-read (a
  // key added in a terminal shows up without reloading anything).
  onOpenedChanged: {
    if (!opened) return
    readReminders()
    openedAsUnlocked = !locked
    lookAgain()
    today = new Date()
    query = ""
    selectedIndex = 0
    notice = ""
    expiring = null
    // A save still running when the panel was closed carries on, and shows.
    if (!addProc.running) {
      errorText = ""
      addStage = ""
      sniffed = null
    }
    clearSearch()
    refresh()
  }
  onQueryChanged: { selectedIndex = 0; notice = "" }

  ShellIpc {
    target: "keypaa.keys"

    function open(): void { root.open() }
    function close(): void { root.close() }
    function show(): void { root.open() }
    function hide(): void { root.close() }
    function toggle(): void { root.press() }
    // For `keys` (keyslib/window.py): show the password window, then ask how
    // it went. It never passes the password.
    function askPassword(mode: string): string {
      if (["unlock", "gnome", "verify", "create", "new"].indexOf(mode) < 0) return "unknown"
      var other = root.asking()
      root.watched = other || passwordWindow
      if (other !== null) return other.mode === mode ? "ok" : "busy"
      root.close()
      root.afterUnlock = ""
      passwordWindow.ask(mode)
      return "ok"
    }
    function passwordState(): string {
      return !root.watched ? "cancelled" : !root.watched.shown ? root.watched.outcome : root.watched.up ? "open" : "opening"
    }
    function passwordTrouble(): string { return root.watched ? root.watched.trouble : "" }
    // This reaches the first bar, whichever monitor you're looking at.
    function add(): void { root.focusedCopy().openAdd() }
  }

  function clearSearch() {
    if (panel.loadedContent) panel.loadedContent.reset()
  }

  // A refresh asked for while a list is running runs again after it, so a
  // key saved meanwhile is never missed.
  property bool refreshAgain: false
  // The bar mark needs the list while the panel is closed: once when the
  // shell starts, then every hour (a key expires at midnight; one checked or
  // added in a terminal shows by the next hour). `keys list` reads names and
  // dates only: nothing is decrypted, and a locked keyring isn't prompted for.
  Component.onCompleted: { readReminders(); refresh(); lookAgain() }
  Timer {
    interval: 60 * 60 * 1000
    repeat: true
    running: true
    onTriggered: {
      if (root.opened) return
      root.today = new Date()
      root.readReminders()
      root.refresh()
    }
  }

  // Touched by `keys` when the password was typed, in a terminal or from a
  // notification, so the lock turns back into a key at once. A file, as every
  // monitor's bar has its own copy of this widget and all of them see it.
  FileView {
    path: Quickshell.env("XDG_RUNTIME_DIR") ? Quickshell.env("XDG_RUNTIME_DIR") + "/keys-unlocked" : ""
    watchChanges: true
    printErrors: false
    onFileChanged: { reload(); root.refresh(); root.lookAgain() }
  }

  // What to do once the password was typed here: "open" the panel, "add" a
  // key in it, or nothing when a terminal or a notification asked.
  property string afterUnlock: ""
  // The password window `keys` was told about: its bar's, or this one's.
  property var watched: null

  // The icon, the hotkey (the shell calls open() itself) or `keys`. Locked,
  // there's nothing to show but the question.
  function open() {
    if (locked) unlock("open")
    else controller.show()
  }
  function openAdd() {
    if (locked) { unlock("add"); return }
    if (!opened) open()
    Qt.callLater(startAdd)  // after onOpenedChanged has reset the panel
  }
  function press() { opened ? close() : open() }

  // Every monitor's bar has its own copy of this widget. Between them, one
  // password window at a time.
  readonly property var passwords: passwordWindow
  readonly property string monitor: QsWindow.window && QsWindow.window.screen ? QsWindow.window.screen.name : ""
  function copies() {
    var all = bar && typeof bar.moduleWidgets === "function" ? bar.moduleWidgets(moduleName) : []
    return all.length > 0 ? all : [root]
  }
  function asking() {
    var all = copies()
    for (var i = 0; i < all.length; i++) if (all[i] && all[i].passwords && all[i].passwords.shown) return all[i].passwords
    return null
  }
  function focusedCopy() {
    var name = Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : ""
    var all = copies()
    for (var i = 0; i < all.length; i++) if (name !== "" && all[i] && all[i].monitor === name) return all[i]
    return root
  }

  // Closed first: the panel holds the keyboard, which the password window needs.
  function unlock(then) {
    if (asking() !== null) return
    root.close()
    afterUnlock = then
    passwordWindow.ask("unlock")
    refresh()  // it may have been opened elsewhere since: then no password
  }

  PasswordAsker {
    id: passwordWindow
    keysBin: root.keysBin
    onFinished: function(ok, error) {
      var then = root.afterUnlock
      root.afterUnlock = ""
      if (ok) root.locked = false
      if (then !== "" && (ok || error !== "")) {
        controller.show()
        if (error !== "") root.errorText = error.replace(/^keys: /, "")
        else if (then === "add") Qt.callLater(root.startAdd)
      } else if (ok) root.refresh()
    }
  }

  function runSetup() {
    if (settingUp || installed !== false) return
    settingUp = true
    errorText = ""
    setupProc.running = true
  }

  function lockNow() {
    if (lockable && !locked && !entering && !lockProc.running) lockProc.running = true
  }

  // Said in the panel; or, once it's closed, where it will be seen.
  function tell(text) {
    errorText = text
    if (!opened) notify(text, "", true)
  }

  // `stays`: until it's read, and in the notification history.
  function notify(title, body, stays) {
    Quickshell.execDetached(["omarchy-notification-send"].concat(stays ? [] : ["--transient"],
      ["-g", "\u{F0306}", title], body ? [body] : []))
  }

  // Locked since the bar last looked: the password, and back to the panel.
  function askAgain() {
    locked = true
    if (opened) unlock("open")
  }

  function readReminders() {
    if (!remindProc.running) remindProc.running = true
  }

  function refresh() {
    if (listProc.running) refreshAgain = true
    else listProc.running = true
  }

  function move(delta) {
    selectedIndex = Model.moveSelection(selectedIndex, delta, matches.length)
  }

  function startAdd() {
    if (adding) return
    if (locked) { unlock("add"); return }
    expiring = null
    addSpan = ""
    addInput = ""
    errorText = ""
    notice = ""
    addStage = "checking"
    // A check still running from a cancelled add answers this one.
    if (!sniffProc.running) sniffProc.running = true
  }

  function cancelAdd() {
    if (addStage === "saving") return  // too late: the key is being saved
    addStage = ""
    sniffed = null
    errorText = ""
    clearSearch()
  }

  function saveAdd() {
    if (addStage !== "confirm" || addProc.running) return
    var argv = Model.addCommand(keysBin, sniffed, addInput, newExpiry.date)
    if (argv === null) {
      errorText = sniffed.provider ? strings.t("badProjects") : strings.t("needProvider")
      return
    }
    errorText = ""
    addStage = "saving"
    addProc.command = argv
    addProc.running = true
  }

  function startExpiry() {
    if (!selected || entering || locked) return
    var entry = selected
    errorText = ""
    notice = ""
    today = new Date()
    expiring = entry
    clearSearch()
    expiryInput = entry.expires  // an empty line that stays empty says nothing
    typeSpan(entry.expires)
  }

  function cancelExpiry() {
    expiring = null
    expiryInput = ""
    errorText = ""
    clearSearch()
  }

  // On the line, so that it can be typed over.
  function typeSpan(text) {
    if (panel.loadedContent) panel.loadedContent.fill(text)
  }

  function saveExpiry() {
    if (!expiring || editProc.running) return
    if (newExpiry === null) { errorText = strings.t("badExpiry"); return }
    if (newExpiry.date === expiring.expires) { cancelExpiry(); return }
    change(expiring, Model.expiryCommand(keysBin, expiring.name, newExpiry.date), true)
  }

  // Whether a program has to ask before using the key.
  function toggleAsk() {
    if (selected && !entering && !locked)
      change(selected, [keysBin, "edit", selected.name, selected.ask ? "--no-ask" : "--ask"])
  }

  function change(entry, argv, expiry) {
    if (editProc.running) return
    errorText = ""
    editProc.entry = entry
    editProc.expiry = expiry === true
    editProc.command = argv
    editProc.running = true
  }

  // Ask the key's provider whether it still works. Only on Ctrl+T, never
  // in the background: it's the one thing keys does over the network.
  function checkSelected() {
    if (!selected || !selected.checkable || checkProc.running) return
    checkProc.entry = selected
    notice = ""
    checkingName = selected.name
    checkProc.command = [keysBin, "check", selected.name, "--json"]
    checkProc.running = true
  }

  function copySelected() {
    if (!selected || copyProc.running) return
    copyProc.entry = selected
    // An argv list, not a shell string: a name can never be run as code.
    copyProc.command = [keysBin, "copy", selected.name]
    copyProc.running = true
  }

  // ---- Processes. `Process` (Quickshell.Io) runs a command; setting
  //      `running = true` starts it. StdioCollector gathers a stream, and
  //      waitForEnd makes `text` hold all of it when the stream finishes.
  //      Exit and end-of-stream arrive in no fixed order, so `done` waits
  //      for all three.
  // `keys` answers in a second or so. One that hangs (a stuck keyring) is
  // stopped, and its end says so, rather than leaving the panel waiting.
  component Guarded: Process {
    id: guarded
    property int seconds: 20  // 0: however long it takes
    property bool stuck: false
    property int exitCode: -1
    property int ends: 0
    signal done(int code, string out, string err)
    onRunningChanged: if (running) { stuck = false; ends = 0 }
    onExited: function(code) { exitCode = code; ended() }
    stdout: StdioCollector { id: out; waitForEnd: true; onStreamFinished: guarded.ended() }
    stderr: StdioCollector { id: err; waitForEnd: true; onStreamFinished: guarded.ended() }
    function ended() { if (++ends === 3) done(exitCode, String(out.text || ""), String(err.text || "")) }
    property Timer watchdog: Timer {
      interval: guarded.seconds * 1000
      running: guarded.running && guarded.seconds > 0
      onTriggered: { guarded.stuck = true; guarded.running = false }
    }
    function said(text, code) {
      return stuck ? "no answer in " + seconds + "s; see keys doctor"
        : text.replace(/^keys: /gm, "").trim().slice(0, 200) || "exit " + code
    }
  }

  Guarded {
    id: listProc
    command: [root.keysBin, "list", "--json"]
    environment: ({ KEYS_PANEL: "1" })  // it shows the lock: no notification
    onDone: function(code, out, err) {
      if (root.refreshAgain) {
        root.refreshAgain = false
        Qt.callLater(function() { listProc.running = true })
        return
      }
      var parsed = code === 0 ? Model.parseEntries(out) : null
      root.locked = parsed === null && Model.isLocked(err)
      if (root.locked) {
        if (root.opened && root.openedAsUnlocked && !root.adding) root.unlock("open")
        root.openedAsUnlocked = false
        return
      }
      root.openedAsUnlocked = false
      if (parsed === null) {
        root.errorText = strings.t("listFailed").arg(said(err, code))
        return
      }
      passwordWindow.openedElsewhere()
      // The list may have moved under the selection: it stays on its key.
      var keep = root.pendingSelect || (root.selected ? root.selected.name : "")
      root.pendingSelect = ""
      root.entries = parsed
      root.loaded = true
      if (/the vault is damaged/.test(err) && root.errorText === "") root.errorText = said(err, code)
      root.selectedIndex = Model.indexOfName(root.matches, keep, root.selectedIndex)
    }
  }

  // What's on the clipboard, as a would-be key: provider, name, masked hint.
  Guarded {
    id: sniffProc
    command: [root.keysBin, "_sniff"]
    onDone: function(code, out) {
      if (root.addStage !== "checking") return
      var result = Model.parseSniff(out)
      if (result === null || !result.ok) {
        root.addStage = ""
        root.clearSearch()
        root.notice = result && result.reason === "not-a-key" ? strings.t("notAKey") : strings.t("clipboardEmpty")
        return
      }
      root.sniffed = result
      root.addStage = "confirm"
      root.clearSearch()
    }
  }

  // `keys add --from-clipboard`: the CLI reads the clipboard, saves, empties it.
  Guarded {
    id: addProc
    seconds: 60
    onDone: function(code, out, err) {
      if (code !== 0) {
        root.tell(strings.t("saveFailed").arg(said(err, code)))
        if (/changed since it was checked/.test(err)) {
          // The key on the clipboard changed: check it again.
          root.sniffed = null
          root.addStage = "checking"
          if (!sniffProc.running) sniffProc.running = true
        } else {
          root.addStage = "confirm"
        }
        return
      }
      var name = Model.savedName(out) || root.sniffed.name
      // `keys` takes the key out of Omarchy's clipboard history itself; only
      // if it couldn't does it warn, and that notification stays until read.
      var inHistory = /history recorded/.test(err)
      root.notify(strings.t("saved").arg(name),
        inHistory ? strings.t("savedHistory") : strings.t("savedBody").arg(root.vault ? "keys" : "GNOME Keyring"), inHistory)
      root.addStage = ""
      root.sniffed = null
      root.pendingSelect = name
      root.clearSearch()
      root.refresh()
    }
  }

  Guarded {
    id: installedProc
    command: [root.keysBin, "_installed"]
    onDone: function(code, out) {
      var is = Model.parseInstalled(out)
      root.installed = is.installed
      root.plaintext = is.plaintext
      root.lockable = is.lockable
      root.vault = is.vault
      root.locksIn = is.locksIn
      lockTimer.stop()
      if (root.locksIn > 0) {
        // A day at most: longer doesn't fit in a Timer. It just looks again.
        lockTimer.interval = Math.min(root.locksIn + 2, 86400) * 1000
        lockTimer.start()
      }
    }
  }

  // install.sh: checks what keys needs, links the CLI and completion into
  // this folder, and turns reminders on. No secret goes through it.
  Guarded {
    id: setupProc
    seconds: 0
    command: ["bash", root.installScript]
    onDone: function(code, out) {
      root.settingUp = false
      if (code === 0) {
        // The warning stays until it's read; the plain "done" doesn't need to.
        root.notify(strings.t("setupDone"), root.plaintext ? strings.t("plaintext") : strings.t("setupDoneBody"), root.plaintext)
      } else {
        root.tell(strings.t("setupFailed").arg(Model.setupProblem(out) || "exit " + code))
      }
      root.lookAgain()
      root.readReminders()
    }
  }

  // Both make `keys` touch keys-unlocked, so every bar looks again.
  Process { id: screenProc; command: [root.keysBin, "_screen"] }
  Guarded {
    id: lockProc
    command: [root.keysBin, "lock"]
    onDone: function(code, out, err) {
      if (code === 0) root.close()
      else root.tell(said(err, code))
    }
  }

  Guarded {
    id: remindProc
    command: [root.keysBin, "remind", "status", "--json"]
    onDone: function(code, out) { root.reminders = Model.parseRemindStatus(out) }
  }

  Guarded {
    id: checkProc
    seconds: 60
    environment: ({ KEYS_PANEL: "1" })
    property var entry: null
    onDone: function(code, out, err) {
      var r = Model.parseCheckResult(out)
      root.checkingName = ""
      // ok, invalid and refused show on the row itself; the rest says why here.
      if (r === null && Model.isLocked(err)) { root.askAgain(); return }
      if (r === null) root.notice = strings.t("checkFailed").arg(entry.name)
      else if (r.status === "error" || r.status === "unsupported")
        root.notice = strings.t("checkResult").arg(entry.name).arg(r.detail)
      root.refresh()
    }
  }

  // `keys edit`: only what's written beside the key, never the key.
  Guarded {
    id: editProc
    environment: ({ KEYS_PANEL: "1" })
    property var entry: null
    property bool expiry: false
    onDone: function(code, out, err) {
      if (code !== 0) {
        if (Model.isLocked(err)) { root.askAgain(); return }
        root.tell(strings.t("changeFailed").arg(entry.name).arg(said(err, code)))
        return
      }
      root.pendingSelect = entry.name
      // Another key's may have been opened meanwhile.
      if (expiry && root.expiring && root.expiring.name === entry.name) root.cancelExpiry()
      root.refresh()
    }
  }

  Guarded {
    id: copyProc
    environment: ({ KEYS_PANEL: "1" })
    property var entry: null
    onDone: function(code, out, err) {
      if (code !== 0) {
        if (Model.isLocked(err)) { root.askAgain(); return }
        root.tell(strings.t("copyFailed").arg(entry.name).arg(said(err, code)))
        return
      }
      // Feedback that outlives the panel. Only the name and the masked hint;
      // transient, so it stays out of the notification history.
      root.notify(strings.t("copied").arg(entry.name), strings.t("clears").arg(entry.hint), false)
      root.close()
    }
  }

  // ---- The bar icon. BarIconButton gives the bar's icon sizing, hover,
  //      tooltip and press feedback; md-key (U+F0306) from the Nerd Font.
  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    // md-key, or md-key-alert while a key needs replacing.
    // md-lock while the keyring wants its password: no key can be used yet.
    text: root.locked ? "\u{F033E}" : root.marked ? "\u{F1983}" : "\u{F0306}"
    active: root.marked && !root.locked
    tooltipText: root.opened ? "" : root.locked ? strings.t("unlockTitle") : root.marked ? strings.t("tooltip") + " · " + root.attentionText : strings.t("tooltip")
    onPressed: function(mouseButton) { root.press() }
  }

  // ---- The panel. KeyboardPanel is a layer-shell window that grows out of
  //      the icon, takes the keyboard when summoned by hotkey, and closes on
  //      an outside click. `content` is a Component, built on first open.
  KeyboardPanel {
    id: panel
    anchorItem: button
    owner: root
    bar: root.bar
    open: root.opened
    focusTarget: panel.loadedContent
    contentWidth: panel.fittedContentWidth(Style.space(380))
    contentHeight: panel.fittedContentHeight(panel.loadedContentHeight)

    // A FocusScope hands the focus it receives to its child marked
    // `focus: true`: the search line.
    content: FocusScope {
      id: content
      implicitHeight: column.implicitHeight

      function reset() {
        search.text = ""
        search.forceActiveFocus()
      }
      function fill(text) { search.text = text }

      // The search line forwards every key here first (Keys.forwardTo in
      // FilterInput). What this accepts is a command; the rest is typed.
      Item {
        id: keyHandler
        Keys.onPressed: function(event) {
          var ctrl = (event.modifiers & Qt.ControlModifier) !== 0
          // Paste never reaches the search line: a key pasted there would
          // show in plain text. Ctrl+V means "add the key on the clipboard" instead.
          if ((ctrl && event.key === Qt.Key_V) || ((event.modifiers & Qt.ShiftModifier) && event.key === Qt.Key_Insert)) {
            root.startAdd()
            event.accepted = true
            return
          }
          if (root.adding) {
            if (event.key === Qt.Key_Escape) root.cancelAdd()
            else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) root.saveAdd()
            else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab)
              root.switchPanel(event.key === Qt.Key_Backtab || (event.modifiers & Qt.ShiftModifier) ? -1 : 1)
            else if (event.key === Qt.Key_Down || event.key === Qt.Key_Up)
              root.addSpan = Model.nextSpan(root.addSpan, event.key === Qt.Key_Down ? 1 : -1)
            else return
            event.accepted = true
            return
          }
          if (root.expiring) {
            if (event.key === Qt.Key_Escape) root.cancelExpiry()
            else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) root.saveExpiry()
            else if (event.key === Qt.Key_Down || event.key === Qt.Key_Up)
              root.typeSpan(Model.nextSpan(root.expiryInput, event.key === Qt.Key_Down ? 1 : -1))
            else return
            event.accepted = true
            return
          }
          if (event.key === Qt.Key_Escape) {
            if (search.text !== "") search.text = ""
            else root.close()
          } else if (event.key === Qt.Key_Down || (ctrl && (event.key === Qt.Key_J || event.key === Qt.Key_N))) {
            root.move(1)
          } else if (event.key === Qt.Key_Up || (ctrl && (event.key === Qt.Key_K || event.key === Qt.Key_P))) {
            root.move(-1)
          } else if (event.key === Qt.Key_PageDown) {
            root.move(root.visibleRows)
          } else if (event.key === Qt.Key_PageUp) {
            root.move(-root.visibleRows)
          } else if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
            if (root.locked) root.unlock("open")
            else root.copySelected()
          } else if (ctrl && event.key === Qt.Key_T) {
            root.checkSelected()
          } else if (ctrl && event.key === Qt.Key_E) {
            root.startExpiry()
          } else if (ctrl && event.key === Qt.Key_G) {
            root.toggleAsk()
          } else if (ctrl && event.key === Qt.Key_L) {
            root.lockNow()
          } else if (ctrl && event.key === Qt.Key_S) {
            root.runSetup()
          } else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
            root.switchPanel(event.key === Qt.Key_Backtab || (event.modifiers & Qt.ShiftModifier) ? -1 : 1)
          } else {
            return
          }
          event.accepted = true
        }
      }

      // The phrase under the title fades out, changes, fades back in.
      Timer {
        interval: 2800
        running: root.opened && !root.entering && root.attentionText === ""
        repeat: true
        onTriggered: phraseSwap.restart()
      }
      SequentialAnimation {
        id: phraseSwap
        PropertyAnimation {
          target: hero; property: "metaOpacity"
          to: 0.0; duration: Style.duration(150); easing.type: Easing.OutCubic
        }
        ScriptAction { script: root.phraseIndex = (root.phraseIndex + 1) % root.phrases.length }
        PropertyAnimation {
          target: hero; property: "metaOpacity"
          to: 1.0; duration: Style.duration(200); easing.type: Easing.OutCubic
        }
      }

      Column {
        id: column
        width: parent.width
        spacing: Style.spacing.md

        // The header every Omarchy panel has: icon, title, a changing
        // phrase, and + to add the key on the clipboard.
        PanelHero {
          id: hero
          width: parent.width
          title: strings.t("title")
          meta: root.heroMeta
          foreground: root.foreground
          fontFamily: root.fontFamily
          iconComponent: Component {
            Text {
              textFormat: Text.PlainText
              text: "\u{F0306}"
              color: root.foreground
              font.family: root.fontFamily
              font.pixelSize: Style.font.display
            }
          }
          trailingControl: Component {
            Row {
              spacing: Style.spacing.sm
              HeroButton {
                visible: root.lockable && !root.locked && !root.entering
                fontFamily: root.fontFamily
                glyph: "\u{F033E}"
                tooltip: strings.t("lock") + " (Ctrl+L)"
                onClicked: root.lockNow()
              }
              HeroButton {
                fontFamily: root.fontFamily
                glyph: root.entering ? "\u{F0156}" : "\u{F0415}"
                tooltip: root.entering ? strings.t("addCancel") : strings.t("addTooltip")
                onClicked: root.adding ? root.cancelAdd() : root.expiring ? root.cancelExpiry() : root.startAdd()
              }
            }
          }
        }

        // The search field: a softly tinted, rounded well with a magnifier
        // (a pencil while naming a new key), the placeholder drawn under the
        // input while it's empty. No rules above and below: the well itself
        // sets the search apart from the header and the list.
        Rectangle {
          width: parent.width
          height: search.implicitHeight + Style.space(12)
          radius: Style.cornerRadius
          color: Style.hoverFillFor(root.foreground, Commons.Color.accent)

          PlainText {
            id: searchGlyph
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            // The same box as the rows' key glyph, so the text lines up with
            // the key names below.
            anchors.leftMargin: Style.space(8)
            width: Math.round(Style.font.heading * 1.3)
            horizontalAlignment: Text.AlignHCenter
            text: root.expiring ? root.calendar : root.adding ? "\u{F0CB6}" : "\u{F0349}"
            color: root.dim
            font.pixelSize: Style.font.heading
          }

          FilterInput {
            id: search
            anchors.left: searchGlyph.right
            anchors.leftMargin: Style.space(10)
            anchors.right: parent.right
            anchors.rightMargin: Style.space(10)
            anchors.verticalCenter: parent.verticalCenter
            focus: true
            keyHandler: keyHandler
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.body
            onTextChanged: {
              // Paste is refused (see keyHandler), but a middle-click or an
              // input method can still put a key here: never keep it on screen.
              if (Model.looksLikeKey(text)) {
                root.clearSearch()
                root.notice = strings.t("pastedKey")
                return
              }
              if (root.expiring) root.expiryInput = text
              else if (root.adding) root.addInput = text
              else root.query = text
            }
            // FilterInput hides the caret (the panel owns Left/Right, so it
            // always sits at the end). A thin blinking bar shows that typing
            // goes here; with animations turned off it stays solid.
            cursorDelegate: Rectangle {
              width: Math.max(1, Style.space(2))
              color: root.foreground
              visible: search.activeFocus
              SequentialAnimation on opacity {
                running: search.activeFocus && Style.duration(1) > 0
                loops: Animation.Infinite
                PropertyAction { value: 1 }
                PauseAnimation { duration: 530 }
                PropertyAction { value: 0 }
                PauseAnimation { duration: 530 }
              }
            }
          }

          // An I-beam over the line, and a click gives it the keyboard back
          // (after clicking a row, say). The caret stays at the end.
          MouseArea {
            anchors.fill: parent
            cursorShape: Qt.IBeamCursor
            // Every button, so a middle-click can't paste the primary
            // selection (a key selected in a terminal) into the line.
            acceptedButtons: Qt.AllButtons
            onPressed: search.forceActiveFocus()
          }

          PlainText {
            anchors.fill: search
            verticalAlignment: Text.AlignVCenter
            visible: search.text === "" && !search.preeditText
            // "Search 3 keys…": the count lives here rather than in a pill.
            text: root.expiring ? "90d, 6m, 1y, 2027-06-30"
              : !root.adding ? (root.loaded && root.entries.length > 0
                ? strings.tn("searchCount", root.entries.length).arg(Commons.I18n.formatNumber(root.entries.length))
                : strings.t("search"))
              : root.sniffed && !root.sniffed.provider ? strings.t("addProvider") : strings.t("addProjects")
            color: root.dim
            font.pixelSize: Style.font.body
            elide: Text.ElideRight
            horizontalAlignment: Text.AlignLeft  // said, so that it mirrors
          }
        }

        // Not set up yet (added with `omarchy plugin add`): one row to finish.
        KeyRow {
          width: parent.width
          visible: root.installed === false && !root.entering
          name: strings.t("setupTitle")
          hint: "Ctrl+S"
          glyph: "\u{F05B7}"
          glyphColor: root.settingUp ? root.foreground : Commons.Color.accent
          status: root.settingUp ? strings.t("setupRunning") : ""
          statusColor: root.foreground
          details: root.settingUp ? "" : strings.t("setupBody")
          onActivated: root.runSetup()
        }

        KeyRow {
          width: parent.width
          visible: root.locked && !root.adding
          hasCursor: true
          name: strings.t("unlockTitle")
          hint: "Enter"
          glyph: "\u{F033E}"
          glyphColor: Commons.Color.accent
          details: strings.t("unlockBody")
          onActivated: root.unlock("open")
        }

        ListView {
          id: list
          width: parent.width
          height: Math.min(count, root.visibleRows) * (root.rowHeight + spacing)
          visible: count > 0 && !root.entering && !root.locked
          clip: true
          spacing: Style.space(2)
          model: root.matches
          boundsBehavior: Flickable.StopAtBounds
          currentIndex: root.selectedIndex
          onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)

          delegate: KeyRow {
            id: row
            required property var modelData
            required property int index
            readonly property var alert: Model.attention(modelData, root.today)
            readonly property bool checking: root.checkingName === modelData.name

            width: ListView.view.width
            hasCursor: index === root.selectedIndex
            name: modelData.name
            hint: modelData.hint
            glyph: alert.kind !== "" ? "\u{F1983}" : "\u{F0306}"
            glyphColor: alert.kind === "" ? (modelData.check && modelData.check.status === "ok" ? root.foreground : root.dim)
              : root.alertColor(alert.kind)
            status: checking ? strings.t("checking").arg(modelData.provider) : root.alertText(alert, modelData)
            statusColor: checking ? root.foreground : root.alertColor(alert.kind)
            // The status already names the provider when it refused the key.
            details: [Model.subtitle(modelData, alert.kind === "invalid" || alert.kind === "refused"),
              modelData.ask ? strings.t("asksFirst") : "",
              alert.kind === "" && modelData.expires ? root.expiryText(modelData.expires) : ""]
              .filter(function(part) { return part !== "" }).join(" · ")
            canTest: modelData.checkable && (hasCursor || hovered) && !checking
            canEdit: hasCursor || hovered
            asks: modelData.ask
            testTip: strings.t("testTooltip").arg(modelData.provider)

            onPointed: root.selectedIndex = row.index
            onActivated: { root.selectedIndex = row.index; root.copySelected() }
            onTested: { root.selectedIndex = row.index; root.checkSelected() }
            onExpiryAsked: { root.selectedIndex = row.index; root.startExpiry() }
            onAskToggled: { root.selectedIndex = row.index; root.toggleAsk() }
          }
        }

        // Saving: the key as it will appear in the list, with what it'll be
        // called. Only the provider and masked hint, as `keys _sniff` said.
        KeyRow {
          width: parent.width
          visible: root.adding && root.sniffed !== null
          hasCursor: true
          name: root.sniffed ? (root.sniffed.provider ? root.sniffed.name : strings.t("unknownProvider")) : ""
          hint: root.sniffed ? root.sniffed.hint : ""
          glyph: "\u{F0309}"
          glyphColor: root.foreground
          details: root.sniffed && root.sniffed.provider
            ? strings.t("addAs").arg(root.sniffed.provider).arg(root.sniffed.variable) : ""
          onActivated: root.saveAdd()
        }

        // How long the key is valid: chosen with Up and Down, or a click; for a
        // saved key, also typed. It says what will be saved.
        KeyRow {
          width: parent.width
          visible: root.expiring !== null || (root.adding && root.sniffed !== null)
          hasCursor: root.expiring !== null
          name: root.newExpiry === null ? strings.t("badExpiry") : root.expiryText(root.newExpiry.date)
          hint: "↑ ↓"
          glyph: root.calendar
          glyphColor: root.newExpiry !== null && root.newExpiry.date !== "" ? root.foreground : root.dim
          details: root.newExpiry === null ? "" : root.newExpiry.date
          onActivated: {
            if (root.expiring) root.typeSpan(Model.nextSpan(root.expiryInput, 1))
            else root.addSpan = Model.nextSpan(root.addSpan, 1)
          }
        }

        // Empty, loading, no-match and error states.
        PlainText {
          width: parent.width
          visible: root.errorText !== "" || root.notice !== "" || (!root.entering && !root.locked && list.count === 0)
          horizontalAlignment: Text.AlignHCenter
          wrapMode: Text.Wrap
          topPadding: Style.spacing.md
          color: root.errorText !== "" ? Commons.Color.urgent : root.dim
          font.pixelSize: Style.font.bodySmall
          text: root.errorText !== "" ? root.errorText
            : root.notice !== "" ? root.notice
            : root.entering ? ""
            : !root.loaded ? strings.t("loading")
            : root.entries.length === 0 ? strings.t("empty")
            : strings.t("noMatches")
        }
        PlainText {
          width: parent.width
          visible: root.loaded && root.entries.length === 0 && root.errorText === "" && !root.entering && !root.locked
          horizontalAlignment: Text.AlignHCenter
          color: root.foreground
          font.pixelSize: Style.font.bodySmall
          text: strings.t("emptyCommand")
        }

        PlainText {
          width: parent.width
          visible: root.plaintext && (root.adding || root.installed === false
            || (root.loaded && root.entries.length === 0))
          text: strings.t("plaintext")
          color: Commons.Color.warning
          font.pixelSize: Style.font.caption
          wrapMode: Text.Wrap
        }

        // While saving: what Enter does, and what happens to the clipboard.
        PlainText {
          width: parent.width
          visible: root.entering
          text: root.expiring ? strings.t("expiryHint") : strings.t("addHint")
          color: root.dim
          font.pixelSize: Style.font.caption
          wrapMode: Text.Wrap
        }
      }
    }
  }

  readonly property string calendar: "\u{F00F0}"  // md-calendar-clock

  function expiryText(date) {
    var days = Model.daysLeft(date, today)
    return days === null ? strings.t("noExpiry") : days < 0 ? strings.t("expired") : days === 0 ? strings.t("expiresToday")
      : strings.tn("expiresIn", days).arg(Commons.I18n.formatNumber(days))
  }

  function alertColor(kind) {
    return kind === "invalid" || kind === "refused" || kind === "expired" ? Commons.Color.urgent
      : kind === "today" || kind === "soon" ? Commons.Color.warning : root.dim
  }

  function alertText(alert, entry) {
    switch (alert.kind) {
    case "invalid": return strings.t("checkInvalid").arg(entry.provider)
    case "refused": return strings.t("checkRefused").arg(entry.provider)
    case "expired": return strings.t("expired")
    case "today": return strings.t("expiresToday")
    case "soon": return strings.tn("expiresIn", alert.days).arg(Commons.I18n.formatNumber(alert.days))
    }
    return ""
  }

  // A key in the list: a glyph tinted by its state; the name and masked
  // hint; under them what needs attention, then provider, projects and the
  // last check. A stethoscope tests it with its provider (Ctrl+T).
  component KeyRow: CursorSurface {
    id: keyRow
    property string name: ""
    property string hint: ""
    property string glyph: "\u{F0306}"
    property color glyphColor: root.dim
    property string status: ""
    property color statusColor: root.dim
    property string details: ""
    property bool canTest: false
    property string testTip: ""
    property bool canEdit: false
    property bool asks: false
    readonly property bool hovered: mouse.containsMouse
    signal pointed()
    signal activated()
    signal tested()
    signal expiryAsked()
    signal askToggled()

    height: root.rowHeight
    foreground: root.foreground

    MouseArea {
      id: mouse
      anchors.fill: parent
      hoverEnabled: true
      cursorShape: Qt.PointingHandCursor
      // Moving the pointer selects; resting doesn't, so the list rebuilding
      // under a still pointer can't steal the selection.
      onPositionChanged: keyRow.pointed()
      onClicked: keyRow.activated()
    }

    // A fixed box, so a wider or narrower glyph never shifts the text.
    PlainText {
      id: glyphText
      anchors.left: parent.left
      anchors.leftMargin: Style.space(8)
      anchors.verticalCenter: parent.verticalCenter
      width: Math.round(Style.font.heading * 1.3)
      horizontalAlignment: Text.AlignHCenter
      text: keyRow.glyph
      color: keyRow.glyphColor
      font.pixelSize: Style.font.heading
    }

    Column {
      anchors.left: glyphText.right
      anchors.leftMargin: Style.space(10)
      anchors.right: buttons.visible ? buttons.left : parent.right
      anchors.rightMargin: Style.space(10)
      anchors.verticalCenter: parent.verticalCenter
      spacing: Style.space(1)

      Item {
        width: parent.width
        height: nameText.implicitHeight
        PlainText {
          id: nameText
          anchors.left: parent.left
          anchors.right: hintText.left
          anchors.rightMargin: Style.space(8)
          text: keyRow.name
          horizontalAlignment: Text.AlignLeft  // a Latin name too, in a mirrored panel
          font.pixelSize: Style.font.body
          elide: Text.ElideRight
        }
        PlainText {
          id: hintText
          anchors.right: parent.right
          anchors.baseline: nameText.baseline
          text: keyRow.hint
          color: root.dim
          font.pixelSize: Style.font.caption
        }
      }

      Row {
        width: parent.width
        spacing: Style.space(6)
        PlainText {
          id: statusText
          visible: keyRow.status !== ""
          text: keyRow.status
          color: keyRow.statusColor
          font.pixelSize: Style.font.caption
        }
        PlainText {
          width: Math.max(0, parent.width - (statusText.visible ? statusText.width + parent.spacing : 0))
          visible: keyRow.details !== ""
          text: (statusText.visible ? "· " : "") + keyRow.details
          color: root.dim
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }

    Row {
      id: buttons
      anchors.right: parent.right
      anchors.rightMargin: Style.space(6)
      anchors.verticalCenter: parent.verticalCenter
      visible: keyRow.canTest || keyRow.canEdit
      RowButton {
        visible: keyRow.canTest
        iconText: "\u{F04D9}"
        tooltipText: keyRow.testTip
        onClicked: keyRow.tested()
      }
      RowButton {
        visible: keyRow.canEdit
        iconText: root.calendar
        tooltipText: strings.t("expiryTooltip")
        onClicked: keyRow.expiryAsked()
      }
      RowButton {
        visible: keyRow.canEdit
        iconText: keyRow.asks ? "\u{F0498}" : "\u{F0499}"  // md-shield, filled when on
        tooltipText: keyRow.asks ? strings.t("asksFirst") + " (Ctrl+G)" : strings.t("askTooltip")
        onClicked: keyRow.askToggled()
      }
    }
  }

  component RowButton: PanelActionButton {
    foreground: root.foreground
    hoverColor: root.foreground
    fontFamily: root.fontFamily
  }

  // Every text in this plugin is plain text: never rich text, so nothing
  // markup-shaped in a key's name or provider can be rendered as HTML.
  component PlainText: Text {
    textFormat: Text.PlainText
    color: root.foreground
    font.family: root.fontFamily
  }
}
