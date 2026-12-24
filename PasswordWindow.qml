import QtQuick
import Quickshell
import Quickshell.Io
import Quickshell.Wayland
import qs.Commons as Commons
import qs.Ui
import "Model.js" as Model

// The password of the keys' own keyring, asked for the way Omarchy asks for
// yours (its polkit card: same colors, layer, shake and Cancel pill).
//
// PasswordShell.qml shows it, in a program that ends with it.
//
// What's typed goes to `keys _unlock`, `_create` or `_new` over stdin, never
// argv, and is cleared here at once. Nothing else is done with it.
Item {
  id: root

  required property string keysBin
  required property var strings

  // "" (closed); "unlock"; "verify", the same though it may be open already;
  // "gnome", GNOME Keyring's password while the keys are in a vault;
  // or a new password, typed twice: "create" makes GNOME's keyring with it,
  // "new" hands it to the `keys` command waiting for one.
  property string mode: ""
  readonly property bool choosing: mode === "create" || mode === "new"
  // How the last one ended, for whoever asked: "unlocked", "cancelled", "failed".
  property string outcome: ""
  property string trouble: ""    // failed: what `keys` said
  property string first: ""      // create: what was typed the first time
  property bool confirming: false
  property bool checking: false
  property string problem: ""    // shown in the field for a moment
  property bool cancelRevealed: false
  property int shakeOffset: 0

  // While a new one is typed: {why, level}. `keys` checks it again.
  readonly property var strength: choosing && !confirming && input.text !== "" ? Model.strength(input.text) : null
  readonly property string advice: !choosing || confirming || checking ? ""
    : strength === null || strength.why === "short" ? strings.t("passwordShort").arg(Commons.I18n.formatNumber(Model.LENGTH))
    : strength.why === "easy" ? strings.t("passwordEasy") : strings.t("passwordGood")

  readonly property bool shown: mode !== ""
  readonly property string fontFamily: Commons.Style.font.menuFamily
  readonly property color accent: Commons.Color.polkit.accent
  readonly property color background: Commons.Color.polkit.background
  readonly property color foreground: Commons.Color.polkit.text
  readonly property color errorColor: Commons.Color.polkit.textError
  readonly property int fieldHeight: Math.max(Commons.Style.space(42), Commons.Style.spacing.controlHeight)
  readonly property int margin: Commons.Style.spacing.panelPadding

  // ok: the keyring is open. error: what `keys` said, when it couldn't try.
  signal finished(bool ok, string error)
  // It's there to see, and to type in.
  signal onScreen()

  function ask(what) {
    if (shown) return
    reset()
    outcome = ""
    trouble = ""
    mode = what
    Qt.callLater(refocus)
  }

  function cancel() { if (shown) end("cancelled", "") }

  function end(how, error) {
    reset()
    mode = ""
    trouble = error
    outcome = how
    finished(how === "unlocked", error)
  }

  function reset() {
    input.text = ""
    first = ""
    confirming = false
    checking = false
    problem = ""
    cancelRevealed = false
    pointerGate.reset()
    // An answer still to come is about what was typed before.
    checkProc.secret = ""
    checkProc.next = null
    checkProc.ours = false
    if (checkProc.running) checkProc.running = false
  }

  function refocus() { if (shown) input.forceActiveFocus() }

  function submit() {
    if (checking || problem !== "") return
    var typed = input.text
    if (!choosing) {
      if (typed !== "") check(mode === "gnome" ? ["_unlock", "gnome"] : ["_unlock"], typed)
    } else if (typed === "") {
      fail("passwordBlank")
    } else if (!confirming && strength.why !== "") {
      shake.restart()  // what's typed stays: a few more characters may do
    } else if (!confirming) {
      first = typed
      confirming = true
      input.text = ""
    } else if (typed !== first) {
      first = ""
      confirming = false
      fail("passwordMismatch")
    } else {
      check(["_" + mode], typed)
    }
  }

  function check(command, typed) {
    checking = true
    cancelRevealed = false
    input.text = ""
    first = ""
    checkProc.next = { command: [keysBin].concat(command), secret: typed }
    if (!checkProc.running) checkProc.startNext()  // else once the cancelled one is gone
  }

  function fail(why) {
    checking = false
    input.text = ""
    problem = strings.t(why)
    problemTimer.restart()
    shake.restart()
    Qt.callLater(refocus)
  }

  Process {
    id: checkProc
    property string secret: ""
    property var next: null
    property bool ours: false  // started for what's asked now, and not answered
    function startNext() {
      if (next === null) return
      secret = next.secret
      command = next.command
      next = null
      ours = true
      stdinEnabled = true
      running = true
    }
    onRunningChanged: if (!running) Qt.callLater(ended)
    function ended() {
      if (running) return
      secret = ""
      if (next !== null) startNext()
      else if (ours && root.checking) {  // it never started
        ours = false
        root.end("failed", "keys: couldn't run " + root.keysBin)
      }
    }
    // Argon2 takes a second or two, even on a slow computer.
    property Timer watchdog: Timer {
      interval: 60000
      running: checkProc.running
      onTriggered: { checkProc.ours = false; checkProc.running = false; if (root.shown) root.end("failed", "keys: no answer from the keyring in a minute") }
    }
    stderr: StdioCollector { id: checkErr; waitForEnd: true }
    onStarted: {
      write(secret)
      secret = ""
      stdinEnabled = false  // ends the input
    }
    onExited: function(code) {
      var answered = ours && root.checking
      ours = false
      if (!answered) return  // cancelled meanwhile
      if (code === 0) root.end("unlocked", "")
      else if (code === 2) root.fail("passwordWrong")
      else if (code === 3) {  // `keys` has the last word: choose again
        root.confirming = false
        root.fail("passwordEasy")
      }
      else root.end("failed", String(checkErr.text || "").trim().slice(0, 300))
    }
  }

  Timer {
    id: problemTimer
    interval: 1200
    onTriggered: root.problem = ""
  }

  SequentialAnimation {
    id: shake
    NumberAnimation { target: root; property: "shakeOffset"; to: -8; duration: Commons.Style.duration(35); easing.type: Easing.OutQuad }
    NumberAnimation { target: root; property: "shakeOffset"; to: 8; duration: Commons.Style.duration(50); easing.type: Easing.InOutQuad }
    NumberAnimation { target: root; property: "shakeOffset"; to: 0; duration: Commons.Style.duration(55); easing.type: Easing.OutQuad }
  }

  PointerMoveGate { id: pointerGate; threshold: 8 }

  PanelWindow {
    id: panel
    // Right-to-left languages read this window mirrored.
    Binding { target: panel.contentItem; property: "LayoutMirroring.enabled"; value: Commons.I18n.rightToLeft }
    Binding { target: panel.contentItem; property: "LayoutMirroring.childrenInherit"; value: true }

    visible: root.shown
    onClosed: root.cancel()  // its monitor is gone
    onBackingWindowVisibleChanged: if (backingWindowVisible) root.onScreen()
    anchors { top: true; bottom: true; left: true; right: true }
    color: "transparent"
    WlrLayershell.namespace: "omarchy-keys-password"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.Exclusive
    exclusionMode: ExclusionMode.Ignore

    HoverHandler {
      onPointChanged: if (hovered && pointerGate.moved(panel.contentItem, point.position)) root.cancelRevealed = true
    }

    Rectangle { anchors.fill: parent; color: Commons.Color.polkit.scrim }

    MouseArea {
      anchors.fill: parent
      onClicked: { root.cancelRevealed = true; root.refocus() }
    }

    BorderSurface {
      id: card
      readonly property bool wrong: root.problem !== ""
      width: Math.min(Commons.Style.space(312), Math.max(Commons.Style.space(260), panel.width - Commons.Style.gapsOut * 2))
      height: root.fieldHeight + root.margin * 2
      radius: Commons.Style.cornerRadius
      anchors.centerIn: parent
      anchors.horizontalCenterOffset: root.shakeOffset
      color: root.background
      borderSpec: Commons.Border.surfaceSpec("polkit", wrong ? "border-error" : "border",
        wrong ? Commons.Color.polkit.borderError : Commons.Color.polkit.border,
        Math.max(1, Commons.Style.space(2)), "border-alpha")
      padding: root.margin

      MouseArea { anchors.fill: parent; onClicked: root.refocus() }

      Row {
        anchors.fill: parent
        anchors.topMargin: card.contentTopInset
        anchors.rightMargin: card.contentRightInset
        anchors.bottomMargin: card.contentBottomInset
        anchors.leftMargin: card.contentLeftInset
        spacing: Commons.Style.space(14)

        Text {
          textFormat: Text.PlainText
          width: Commons.Style.space(26)
          height: root.fieldHeight
          text: "\u{F0306}"  // md-key, the panel's icon: not your login password
          color: card.wrong ? root.errorColor : root.accent
          font.family: root.fontFamily
          font.pixelSize: Commons.Style.font.iconLarge
          horizontalAlignment: Text.AlignHCenter
          verticalAlignment: Text.AlignVCenter
        }

        Item {
          width: parent.width - Commons.Style.space(40)
          height: root.fieldHeight

          TextInput {
            id: input
            anchors.fill: parent
            verticalAlignment: TextInput.AlignVCenter
            clip: true
            selectByMouse: true
            selectionColor: Commons.Util.alpha(root.accent, 0.45)
            selectedTextColor: root.foreground
            font.family: root.fontFamily
            font.pixelSize: Commons.Style.font.iconLarge
            echoMode: TextInput.Password
            passwordCharacter: "\u2022"
            horizontalAlignment: TextInput.AlignLeft  // said, so that it mirrors
            maximumLength: 1024
            color: root.foreground
            readOnly: root.checking || card.wrong
            cursorVisible: activeFocus && !readOnly
            onAccepted: root.submit()
            onTextEdited: { root.cancelRevealed = false; pointerGate.reset() }
            Keys.onEscapePressed: root.cancel()

            HoverHandler { enabled: !input.readOnly; cursorShape: Qt.IBeamCursor }
          }

          Text {
            textFormat: Text.PlainText
            anchors.fill: parent
            verticalAlignment: Text.AlignVCenter
            visible: input.text.length === 0
            text: card.wrong ? root.problem
              : root.checking ? root.strings.t("passwordChecking")
              : !root.choosing ? root.strings.t("passwordEnter")
              : root.confirming ? root.strings.t("passwordConfirm") : root.strings.t("passwordNew")
            color: card.wrong ? root.errorColor : root.foreground
            opacity: card.wrong ? 1 : 0.36
            font.family: root.fontFamily
            // A long translation shrinks rather than losing its end.
            font.pixelSize: Commons.Style.font.iconLarge
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: Commons.Style.font.bodySmall
            elide: Text.ElideRight
          }

          Rectangle {
            width: Math.max(1, Commons.Style.space(2))
            height: Commons.Style.space(24)
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            color: root.foreground
            visible: input.activeFocus && input.text.length === 0 && !input.readOnly
          }
        }
      }
    }

    // How far a new password is from good enough, along the card's lower edge.
    Rectangle {
      visible: root.strength !== null
      anchors.left: card.left
      anchors.bottom: card.bottom
      anchors.leftMargin: card.contentLeftInset
      anchors.bottomMargin: Math.round(root.margin / 2)
      width: (card.width - card.contentLeftInset - card.contentRightInset) * (root.strength ? root.strength.level : 0)
      height: Math.max(2, Commons.Style.space(3))
      radius: Math.min(height / 2, Commons.Style.cornerRadius)
      color: root.strength && root.strength.why === "" ? root.accent : root.errorColor
      Behavior on width { NumberAnimation { duration: Commons.Style.duration(120); easing.type: Easing.OutCubic } }
    }

    // What it's for, above the card.
    Rectangle {
      width: Math.min(Math.ceil(label.implicitWidth) + Commons.Style.space(24), panel.width - Commons.Style.gapsOut * 2)
      height: Math.max(Commons.Style.space(28), Math.ceil(label.implicitHeight) + Commons.Style.space(10))
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.bottom: card.top
      anchors.bottomMargin: Commons.Style.space(10)
      radius: Commons.Style.cornerRadius
      color: root.background

      Text {
        id: label
        textFormat: Text.PlainText
        anchors.centerIn: parent
        text: (root.mode === "gnome" ? "GNOME Keyring" : root.strings.t(root.choosing ? "title" : "unlockTitle")) + (root.advice !== "" ? " · " + root.advice : "")
        color: root.foreground
        font.family: root.fontFamily
        font.pixelSize: Commons.Style.font.bodySmall
      }
    }

    // Below it once the pointer moves; Escape does the same.
    Rectangle {
      id: cancelPill
      property real reveal: root.cancelRevealed ? 1 : 0
      Behavior on reveal {
        id: revealing
        enabled: root.shown
        NumberAnimation {
          duration: Commons.Style.duration(revealing.targetValue > 0 ? 180 : 120)
          easing.type: Easing.Bezier
          easing.bezierCurve: Commons.Style.easeOut
        }
      }
      visible: reveal > 0
      opacity: reveal
      width: Math.ceil(cancelText.implicitWidth) + Commons.Style.space(24)
      height: Math.max(Commons.Style.space(28), Math.ceil(cancelText.implicitHeight) + Commons.Style.space(10))
      anchors.horizontalCenter: parent.horizontalCenter
      anchors.top: card.bottom
      anchors.topMargin: Commons.Style.space(10)
      radius: Commons.Style.cornerRadius
      color: cancelMouse.containsMouse
        ? Qt.tint(root.background, Commons.Style.hoverFillFor(root.foreground, root.accent)) : root.background
      transform: Translate { y: -Commons.Style.space(4) * (1 - cancelPill.reveal) }

      Text {
        id: cancelText
        textFormat: Text.PlainText
        anchors.centerIn: parent
        text: root.strings.t("passwordCancel")
        color: root.foreground
        opacity: cancelMouse.containsMouse ? 1 : 0.72
        font.family: root.fontFamily
        font.pixelSize: Commons.Style.font.bodySmall
      }

      MouseArea {
        id: cancelMouse
        anchors.fill: parent
        enabled: root.cancelRevealed
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: root.cancel()
      }
    }
  }
}
