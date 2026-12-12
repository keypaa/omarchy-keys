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
// move; Enter copies; Esc clears the search, then closes. The panel never
// sees a secret: it lists keys with `keys list --json` (names, providers and
// masked hints only) and copies with `keys copy NAME`, which takes the secret
// from GNOME Keyring straight to the clipboard and clears it 30s later.
//
// `Panel` (qs.Ui) is both the bar widget and the panel's controller: it
// gives us `opened`, open()/close()/toggle(), and an IPC target, so
// `omarchy-shell shell toggle keypaa.keys` (the hotkey) works for free.
Panel {
  id: root
  moduleName: "keypaa.keys"
  ipcTarget: "keypaa.keys"

  // bin/keys sits next to this file in the repo, so the panel runs the CLI
  // from the same checkout and never depends on the shell's PATH.
  readonly property string keysBin: Model.localPath(Qt.resolvedUrl("bin/keys"))

  // ---- State. Plain QML properties; every binding that reads them
  //      re-evaluates when they change, which is all the "reactivity" QML has.
  property var entries: []
  property bool loaded: false
  property string errorText: ""
  property string query: ""
  property int selectedIndex: 0
  readonly property var matches: Model.filter(entries, query)
  readonly property var selected: matches.length > 0
    ? matches[Util.clamp(selectedIndex, 0, matches.length - 1)] : null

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
    query = ""
    selectedIndex = 0
    errorText = ""
    if (panel.loadedContent) panel.loadedContent.reset()
    refresh()
  }
  onQueryChanged: selectedIndex = 0

  function refresh() {
    if (!listProc.running) listProc.running = true
  }

  function move(delta) {
    selectedIndex = Model.moveSelection(selectedIndex, delta, matches.length)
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
      var parsed = exitCode === 0 ? Model.parseEntries(listOut.text) : null
      if (parsed === null) {
        root.errorText = strings.t("listFailed").arg(String(listErr.text || "exit " + exitCode).trim().slice(0, 160))
        return
      }
      root.entries = parsed
      root.loaded = true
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
    contentWidth: panel.fittedContentWidth(Style.space(440))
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
          } else if (event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab) {
            root.switchPanel(event.key === Qt.Key_Backtab || (event.modifiers & Qt.ShiftModifier) ? -1 : 1)
          } else {
            return
          }
          event.accepted = true
        }
      }

      Column {
        id: column
        width: parent.width
        spacing: Style.spacing.md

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
            onTextChanged: root.query = text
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
            onPressed: search.forceActiveFocus()
          }

          PlainText {
            anchors.fill: parent
            verticalAlignment: Text.AlignVCenter
            visible: search.text === "" && !search.preeditText
            text: strings.t("search")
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
          visible: count > 0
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
                text: [row.modelData.provider, row.modelData.project].filter(function(s) { return s !== "" }).join(" · ")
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

              PlainText {
                anchors.verticalCenter: parent.verticalCenter
                visible: row.modelData.expiry === "expired" || row.modelData.expiry === "soon"
                text: row.modelData.expiry === "expired" ? strings.t("expired")
                  : strings.t("expiresSoon").arg(row.modelData.expires)
                color: row.modelData.expiry === "expired" ? Commons.Color.urgent : Commons.Color.warning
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

        // Empty, loading, no-match and error states.
        PlainText {
          width: parent.width
          visible: list.count === 0 || root.errorText !== ""
          horizontalAlignment: Text.AlignHCenter
          wrapMode: Text.Wrap
          topPadding: Style.spacing.md
          color: root.errorText !== "" ? Commons.Color.urgent : root.dim
          font.pixelSize: Style.font.bodySmall
          text: root.errorText !== "" ? root.errorText
            : !root.loaded ? strings.t("loading")
            : root.entries.length === 0 ? strings.t("empty")
            : strings.t("noMatches")
        }
        PlainText {
          width: parent.width
          visible: root.loaded && root.entries.length === 0 && root.errorText === ""
          horizontalAlignment: Text.AlignHCenter
          color: root.foreground
          font.pixelSize: Style.font.bodySmall
          text: strings.t("emptyCommand")
        }

        // Footer: what the keys do, and how many keys there are.
        Item {
          width: parent.width
          height: footerHint.implicitHeight
          visible: root.entries.length > 0

          PlainText {
            id: footerHint
            anchors.left: parent.left
            text: strings.t("hint")
            color: root.dim
            font.pixelSize: Style.font.caption
          }
          PlainText {
            anchors.right: parent.right
            text: strings.tn("count", root.entries.length).arg(Commons.I18n.formatNumber(root.entries.length))
            color: root.dim
            font.pixelSize: Style.font.caption
          }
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
