import QtQuick
import Quickshell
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
  // open/close/toggle: `omarchy-shell shell call keypaa.keys add` opens it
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
  readonly property var matches: Model.filter(entries, query)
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
  readonly property string heroMeta: adding ? strings.t("addTitle") : phrases[phraseIndex % phrases.length]

  // `bar` is injected by the shell after creation, so guard against null.
  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color dim: Qt.darker(foreground, 1.55)
  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family
  readonly property int visibleRows: 7

  Commons.Translations { id: strings; directory: Qt.resolvedUrl("i18n") }

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  // Each open starts fresh: empty search, first row, the keyring re-read (a
  // key added in a terminal shows up without reloading anything).
  onOpenedChanged: {
    if (!opened) return
    today = new Date()
    query = ""
    selectedIndex = 0
    notice = ""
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
    function toggle(): void { root.toggle() }
    function add(): void {
      if (!root.opened) root.open()
      // After onOpenedChanged has reset the panel.
      Qt.callLater(root.startAdd)
    }
  }

  function clearSearch() {
    if (panel.loadedContent) panel.loadedContent.reset()
  }

  // A refresh asked for while a list is running runs again after it, so a
  // key saved meanwhile is never missed.
  property bool refreshAgain: false
  function refresh() {
    if (listProc.running) refreshAgain = true
    else listProc.running = true
  }

  function move(delta) {
    selectedIndex = Model.moveSelection(selectedIndex, delta, matches.length)
  }

  function startAdd() {
    if (adding) return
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
    var argv = Model.addCommand(keysBin, sniffed, addInput)
    if (argv === null) {
      errorText = sniffed.provider ? strings.t("badProjects") : strings.t("needProvider")
      return
    }
    errorText = ""
    addStage = "saving"
    addProc.command = argv
    addProc.running = true
  }

  // Ask the key's provider whether it still works. Only on Ctrl+T, never
  // in the background: it's the one thing keys does over the network.
  function checkSelected() {
    if (!selected || checkProc.running) return
    checkProc.entry = selected
    notice = strings.t("checking").arg(selected.name)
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
  //      Exit and end-of-stream arrive in no fixed order, so the list waits
  //      for both before it decides anything.
  Process {
    id: listProc
    command: [root.keysBin, "list", "--json"]
    property int exitCode: -1
    property bool outDone: false
    property bool exited: false

    onRunningChanged: if (running) { outDone = false; exited = false }
    stdout: StdioCollector {
      id: listOut
      waitForEnd: true
      onStreamFinished: { listProc.outDone = true; listProc.settle() }
    }
    stderr: StdioCollector { id: listErr; waitForEnd: true }
    onExited: function(code) { exitCode = code; exited = true; settle() }

    function settle() {
      if (!outDone || !exited) return
      if (root.refreshAgain) {
        root.refreshAgain = false
        Qt.callLater(function() { listProc.running = true })
        return
      }
      var parsed = exitCode === 0 ? Model.parseEntries(listOut.text) : null
      if (parsed === null) {
        root.errorText = strings.t("listFailed").arg(String(listErr.text || "exit " + exitCode).trim().slice(0, 160))
        return
      }
      root.entries = parsed
      root.loaded = true
      if (root.pendingSelect !== "") {
        for (var i = 0; i < root.matches.length; i++)
          if (root.matches[i].name === root.pendingSelect) root.selectedIndex = i
        root.pendingSelect = ""
      }
    }
  }

  // What's on the clipboard, as a would-be key: provider, name, masked hint.
  Process {
    id: sniffProc
    command: [root.keysBin, "_sniff"]
    property bool outDone: false
    property bool exited: false
    onRunningChanged: if (running) { outDone = false; exited = false }
    stdout: StdioCollector {
      id: sniffOut
      waitForEnd: true
      onStreamFinished: { sniffProc.outDone = true; sniffProc.settle() }
    }
    onExited: function(code) { exited = true; settle() }

    function settle() {
      if (!outDone || !exited || root.addStage !== "checking") return
      var result = Model.parseSniff(sniffOut.text)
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
  Process {
    id: addProc
    property bool outDone: false
    property bool errDone: false
    property bool exited: false
    property int exitCode: -1
    property bool reported: true
    onRunningChanged: if (running) { outDone = false; errDone = false; exited = false; reported = false }
    stdout: StdioCollector {
      id: addOut
      waitForEnd: true
      onStreamFinished: { addProc.outDone = true; addProc.settle() }
    }
    stderr: StdioCollector {
      id: addErr
      waitForEnd: true
      onStreamFinished: { addProc.errDone = true; addProc.settle() }
    }
    onExited: function(code) { exitCode = code; exited = true; settle() }

    function settle() {
      if (!outDone || !errDone || !exited || reported) return
      reported = true
      var err = String(addErr.text || "").replace(/^keys: /gm, "").trim()
      if (exitCode !== 0) {
        root.errorText = strings.t("saveFailed").arg(err.slice(0, 200) || "exit " + exitCode)
        if (!root.opened)
          Quickshell.execDetached(["omarchy-notification-send", "-g", "\u{F0306}", root.errorText])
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
      var name = Model.savedName(addOut.text) || root.sniffed.name
      // `keys` takes the key out of Omarchy's clipboard history itself; only
      // if it couldn't does it warn, and that notification stays until read.
      var inHistory = /history recorded/.test(err)
      Quickshell.execDetached(["omarchy-notification-send"].concat(inHistory ? [] : ["--transient"]).concat([
        "-g", "\u{F0306}", strings.t("saved").arg(name),
        inHistory ? strings.t("savedHistory") : strings.t("savedBody")]))
      root.addStage = ""
      root.sniffed = null
      root.pendingSelect = name
      root.clearSearch()
      root.refresh()
    }
  }

  Process {
    id: checkProc
    property var entry: null
    property bool outDone: false
    property bool exited: false
    onRunningChanged: if (running) { outDone = false; exited = false }
    stdout: StdioCollector {
      id: checkOut
      waitForEnd: true
      onStreamFinished: { checkProc.outDone = true; checkProc.settle() }
    }
    onExited: function(code) { exited = true; settle() }

    function settle() {
      if (!outDone || !exited) return
      var r = Model.parseCheckResult(checkOut.text)
      root.notice = r === null ? strings.t("checkFailed").arg(entry.name)
        : strings.t("checkResult").arg(entry.name).arg(r.detail)
      root.pendingSelect = entry.name
      root.refresh()
    }
  }

  Process {
    id: copyProc
    property var entry: null
    stderr: StdioCollector { id: copyErr; waitForEnd: true }
    onExited: function(code) {
      var e = copyProc.entry
      if (code !== 0) {
        root.errorText = strings.t("copyFailed").arg(e.name).arg(String(copyErr.text || code).trim().slice(0, 160))
        return
      }
      // Feedback that outlives the panel. Only the name and the masked hint;
      // transient, so it stays out of the notification history.
      Quickshell.execDetached(["omarchy-notification-send", "--transient", "-g", "\u{F0306}",
        strings.t("copied").arg(e.name), strings.t("clears").arg(e.hint)])
      root.close()
    }
  }

  // ---- The bar icon. BarIconButton gives the bar's icon sizing, hover,
  //      tooltip and press feedback; md-key (U+F0306) from the Nerd Font.
  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    text: "\u{F0306}"
    tooltipText: root.opened ? "" : strings.t("tooltip")
    onPressed: function(mouseButton) { root.toggle() }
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
    contentWidth: panel.fittedContentWidth(Style.space(520))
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
            root.copySelected()
          } else if (ctrl && event.key === Qt.Key_T) {
            root.checkSelected()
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
        running: root.opened && !root.adding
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
            HeroButton {
              fontFamily: root.fontFamily
              glyph: root.adding ? "\u{F0156}" : "\u{F0415}"
              tooltip: root.adding ? strings.t("addCancel") : strings.t("addTooltip")
              onClicked: root.adding ? root.cancelAdd() : root.startAdd()
            }
          }
        }

        PanelSeparator { width: parent.width }

        // Search line, with its placeholder drawn underneath while empty.
        Item {
          width: parent.width
          height: search.implicitHeight

          FilterInput {
            id: search
            anchors.fill: parent
            focus: true
            keyHandler: keyHandler
            color: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Style.font.heading
            onTextChanged: {
              // Paste is refused (see keyHandler), but a middle-click or an
              // input method can still put a key here: never keep it on screen.
              if (Model.looksLikeKey(text)) {
                root.clearSearch()
                root.notice = strings.t("pastedKey")
                return
              }
              if (root.adding) root.addInput = text; else root.query = text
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
            anchors.fill: parent
            verticalAlignment: Text.AlignVCenter
            visible: search.text === "" && !search.preeditText
            // "Search 3 keys…": the count lives here rather than in a pill.
            text: !root.adding ? (root.loaded && root.entries.length > 0
                ? strings.tn("searchCount", root.entries.length).arg(Commons.I18n.formatNumber(root.entries.length))
                : strings.t("search"))
              : root.sniffed && !root.sniffed.provider ? strings.t("addProvider") : strings.t("addProjects")
            color: root.foreground
            opacity: 0.58
            font.pixelSize: Style.font.heading
          }
        }

        PanelSeparator { width: parent.width }

        ListView {
          id: list
          width: parent.width
          height: Math.min(count, root.visibleRows) * (Style.spacing.popupRowHeight + spacing)
          visible: count > 0 && !root.adding
          clip: true
          spacing: Style.space(2)
          model: root.matches
          boundsBehavior: Flickable.StopAtBounds
          currentIndex: root.selectedIndex
          onCurrentIndexChanged: positionViewAtIndex(currentIndex, ListView.Contain)

          delegate: CursorSurface {
            id: row
            required property var modelData
            required property int index

            width: ListView.view.width
            height: Style.spacing.popupRowHeight
            foreground: root.foreground
            hasCursor: index === root.selectedIndex

            Row {
              anchors.left: parent.left
              anchors.leftMargin: Style.spacing.xl
              anchors.right: right.left
              anchors.rightMargin: Style.spacing.lg
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.spacing.md
              clip: true

              PlainText {
                id: nameText
                text: row.modelData.name
                font.pixelSize: Style.font.bodySmall
                font.bold: true
              }
              PlainText {
                anchors.baseline: nameText.baseline
                width: Math.max(0, parent.width - nameText.width - parent.spacing)
                text: Model.subtitle(row.modelData)
                color: root.dim
                font.pixelSize: Style.font.caption
                elide: Text.ElideRight
              }
            }

            Row {
              id: right
              anchors.right: parent.right
              anchors.rightMargin: Style.spacing.xl
              anchors.verticalCenter: parent.verticalCenter
              spacing: Style.spacing.md

              // "expires in 5 days" within two weeks, "expired" after.
              PlainText {
                readonly property var days: Model.daysLeft(row.modelData.expires, root.today)
                anchors.verticalCenter: parent.verticalCenter
                visible: days !== null && days <= 14
                text: days === null ? "" : days < 0 ? strings.t("expired")
                  : days === 0 ? strings.t("expiresToday")
                  : strings.tn("expiresIn", days).arg(Commons.I18n.formatNumber(days))
                color: days !== null && days < 0 ? Commons.Color.urgent : Commons.Color.warning
                font.pixelSize: Style.font.caption
              }
              // The last check, when it failed: the provider refused the key.
              PlainText {
                anchors.verticalCenter: parent.verticalCenter
                visible: row.modelData.check !== null && row.modelData.check.status !== "ok"
                text: row.modelData.check && row.modelData.check.status === "invalid"
                  ? strings.t("checkInvalid") : strings.t("checkRefused")
                color: Commons.Color.urgent
                font.pixelSize: Style.font.caption
              }
              PlainText {
                anchors.verticalCenter: parent.verticalCenter
                text: row.modelData.hint
                color: root.dim
                font.pixelSize: Style.font.bodySmall
              }
            }

            // Moving the pointer selects; resting doesn't, so the list
            // rebuilding under a still pointer can't steal the selection.
            MouseArea {
              anchors.fill: parent
              hoverEnabled: true
              cursorShape: Qt.PointingHandCursor
              onPositionChanged: root.selectedIndex = row.index
              onClicked: { root.selectedIndex = row.index; root.copySelected() }
            }
          }
        }

        // Saving: the key as it will appear in the list, with what it'll be
        // called. Only the provider and masked hint, as `keys _sniff` said.
        CursorSurface {
          id: pending
          width: parent.width
          height: Style.spacing.popupRowHeight
          visible: root.adding && root.sniffed !== null
          foreground: root.foreground
          hasCursor: true

          Row {
            anchors.left: parent.left
            anchors.leftMargin: Style.spacing.xl
            anchors.right: pendingHint.left
            anchors.rightMargin: Style.spacing.lg
            anchors.verticalCenter: parent.verticalCenter
            spacing: Style.spacing.md
            clip: true

            PlainText {
              id: pendingName
              text: root.sniffed ? (root.sniffed.provider ? root.sniffed.name : strings.t("unknownProvider")) : ""
              font.pixelSize: Style.font.bodySmall
              font.bold: true
            }
            PlainText {
              anchors.baseline: pendingName.baseline
              width: Math.max(0, parent.width - pendingName.width - parent.spacing)
              text: root.sniffed && root.sniffed.provider
                ? strings.t("addAs").arg(root.sniffed.provider).arg(root.sniffed.variable) : ""
              color: root.dim
              font.pixelSize: Style.font.caption
              elide: Text.ElideRight
            }
          }
          MouseArea {
            anchors.fill: parent
            cursorShape: Qt.PointingHandCursor
            onClicked: root.saveAdd()
          }

          PlainText {
            id: pendingHint
            anchors.right: parent.right
            anchors.rightMargin: Style.spacing.xl
            anchors.verticalCenter: parent.verticalCenter
            text: root.sniffed ? root.sniffed.hint : ""
            color: root.dim
            font.pixelSize: Style.font.bodySmall
          }
        }

        // Empty, loading, no-match and error states.
        PlainText {
          width: parent.width
          visible: root.errorText !== "" || root.notice !== "" || (!root.adding && list.count === 0)
          horizontalAlignment: Text.AlignHCenter
          wrapMode: Text.Wrap
          topPadding: Style.spacing.md
          color: root.errorText !== "" ? Commons.Color.urgent : root.dim
          font.pixelSize: Style.font.bodySmall
          text: root.errorText !== "" ? root.errorText
            : root.notice !== "" ? root.notice
            : root.adding ? ""
            : !root.loaded ? strings.t("loading")
            : root.entries.length === 0 ? strings.t("empty")
            : strings.t("noMatches")
        }
        PlainText {
          width: parent.width
          visible: root.loaded && root.entries.length === 0 && root.errorText === "" && !root.adding
          horizontalAlignment: Text.AlignHCenter
          color: root.foreground
          font.pixelSize: Style.font.bodySmall
          text: strings.t("emptyCommand")
        }

        // Footer: what the keys do.
        PlainText {
          width: parent.width
          visible: root.entries.length > 0 || root.adding
          text: root.adding ? strings.t("addHint") : strings.t("hint")
          color: root.dim
          font.pixelSize: Style.font.caption
          elide: Text.ElideRight
        }
      }
    }
  }

  // Every text in this plugin is plain text: never rich text, so nothing
  // markup-shaped in a key's name or provider can be rendered as HTML.
  component PlainText: Text {
    textFormat: Text.PlainText
    color: root.foreground
    font.family: root.fontFamily
  }
}
