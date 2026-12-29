import QtQuick
import Quickshell
import Quickshell.Hyprland
import Quickshell.Io
import Quickshell.Services.Mpris
import Quickshell.Wayland
import qs.Commons
import qs.Commons as Commons
import qs.Ui

// Runs controller.py and draws what it asks for. All input logic is in Python.
Item {
  id: root

  property string mode: ""        // "", "wheel", "radio", "hold", "grab", "guide"
  property bool connected: false
  property var items: []
  property int sel: -1
  property var station: ({})
  property var target: ({})
  property var sections: []
  property var stations: []       // the band on screen; kept between moves so tiles can slide
  property string stationBand: ""
  property bool tuning: false

  readonly property var player: {
    var all = Mpris.players ? Mpris.players.values : []
    for (var i = 0; i < all.length; i++)
      if (String(all[i].dbusName || "").toLowerCase().indexOf("spotify") !== -1) return all[i]
    return null
  }
  readonly property string song: player ? String(player.trackTitle || "") : ""
  readonly property string songArtist: player ? String(player.trackArtist || "") : ""
  readonly property bool songPlaying: player !== null && player.isPlaying === true
  readonly property real songLength: player ? Math.max(0, player.length || 0) : 0
  onSongChanged: tuning = false
  property real progress: 0
  property string lastError: ""

  readonly property string script: String(Qt.resolvedUrl("controller.py")).replace(/^file:\/\//, "").replace(/\?.*$/, "")
  readonly property color fg: Commons.Color.popups.text
  readonly property color accent: Commons.Color.accent

  function handle(line) {
    var m
    try { m = JSON.parse(line) } catch (e) { return }
    if (m.t === "wheel") { items = m.items; sel = -1; mode = "wheel" }
    else if (m.t === "pick") sel = m.sel
    else if (m.t === "radio") {
      if (m.band !== stationBand || !m.stations || m.stations.length !== stations.length) { stations = m.stations || []; stationBand = m.band || "" }
      station = m
      tuning = m.tuning === true
      if (tuning) tuned.restart()
      mode = "radio"
    }
    else if (m.t === "hold") { target = m; mode = "hold"; fill.duration = m.ms; fill.restart() }
    else if (m.t === "guide") { sections = m.sections; mode = "guide" }
    else if (m.t === "grab") { target = m; mode = "grab" }
    else if (m.t === "close") { mode = ""; fill.stop() }
    else if (m.t === "pad") { connected = m.connected; if (!connected) mode = "" }
  }

  // The song may not change title (same track again), so don't say "tuning" forever.
  Timer { id: tuned; interval: 4000; onTriggered: root.tuning = false }
  // Position only updates when asked for.
  Timer { interval: 500; repeat: true; running: root.mode === "radio" && root.songPlaying; onTriggered: root.player.positionChanged() }

  NumberAnimation { id: fill; target: root; property: "progress"; from: 0; to: 1 }

  Process {
    id: daemon
    running: true
    stdinEnabled: true
    command: ["/usr/bin/python3", "-B", root.script]
    stdout: SplitParser { onRead: function(line) { root.handle(line) } }
    stderr: SplitParser { onRead: function(line) { root.lastError = line; console.info("dualsense: " + line) } }
    onExited: { root.mode = ""; root.connected = false; restart.start() }
  }
  Timer { id: restart; interval: 3000; onTriggered: daemon.running = true }
  Component.onDestruction: { restart.stop(); daemon.running = false }

  IpcHandler {
    target: "controller"
    function status(): string {
      return JSON.stringify({ running: daemon.running, connected: root.connected, mode: root.mode, sel: root.sel, log: root.lastError })
    }
    // Rumble: "done" or "ask". Called by the Claude Code hooks.
    function buzz(kind: string): string {
      if (!daemon.running || (kind !== "done" && kind !== "ask")) return "ignored"
      daemon.write("buzz " + kind + "\n")
      return "ok"
    }
    // Draws an overlay without the pad, for tweaking the look.
    function preview(json: string): string { root.handle(json); return "ok" }
  }

  PanelWindow {
    id: panel
    visible: root.mode !== ""
    screen: {
      var name = Hyprland.focusedMonitor ? Hyprland.focusedMonitor.name : ""
      for (var i = 0; i < Quickshell.screens.length; i++)
        if (Quickshell.screens[i].name === name) return Quickshell.screens[i]
      return Quickshell.screens[0]
    }
    anchors { top: true; bottom: true; left: true; right: true }
    color: root.mode === "wheel" || root.mode === "guide" ? Util.alpha(Commons.Color.background, 0.45) : "transparent"
    WlrLayershell.namespace: "omarchy-dualsense"
    WlrLayershell.layer: WlrLayer.Overlay
    WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
    exclusionMode: ExclusionMode.Ignore
    mask: Region {}

    // --- app wheel
    Item {
      id: wheel
      visible: root.mode === "wheel"
      anchors.centerIn: parent
      width: Math.min(parent.width, parent.height) * 0.68
      height: width
      readonly property real outer: width / 2
      readonly property real inner: outer * 0.46
      readonly property real slice: 2 * Math.PI / Math.max(1, root.items.length)

      Canvas {
        id: ring
        anchors.fill: parent
        property int sel: root.sel
        property int count: root.items.length
        onSelChanged: requestPaint()
        onCountChanged: requestPaint()
        onVisibleChanged: if (visible) requestPaint()
        onPaint: {
          var c = getContext("2d")
          c.reset()
          var mid = width / 2
          if (mid < 20) return
          var gap = 0.018
          for (var i = 0; i < count; i++) {
            var a = i * wheel.slice - Math.PI / 2
            var on = i === sel
            c.beginPath()
            c.arc(mid, mid, wheel.outer - (on ? 2 : 10), a - wheel.slice / 2 + gap, a + wheel.slice / 2 - gap, false)
            c.arc(mid, mid, wheel.inner, a + wheel.slice / 2 - gap * 2, a - wheel.slice / 2 + gap * 2, true)
            c.closePath()
            c.fillStyle = on ? root.accent : Util.alpha(Commons.Color.background, 0.92)
            c.fill()
            c.lineWidth = 1.5
            c.strokeStyle = Util.alpha(on ? root.accent : root.fg, on ? 1 : 0.25)
            c.stroke()
          }
        }
      }

      Repeater {
        model: root.items
        Text {
          required property var modelData
          required property int index
          readonly property real angle: index * wheel.slice - Math.PI / 2
          readonly property real radius: (wheel.outer + wheel.inner) / 2
          x: wheel.width / 2 + Math.cos(angle) * radius - width / 2
          y: wheel.height / 2 + Math.sin(angle) * radius - height / 2
          textFormat: Text.PlainText
          text: modelData.icon
          font.family: Style.font.family
          font.pixelSize: wheel.width * 0.075
          color: index === root.sel ? Commons.Color.background : root.fg
        }
      }

      Column {
        anchors.centerIn: parent
        spacing: Style.space(6)
        Text {
          anchors.horizontalCenter: parent.horizontalCenter
          textFormat: Text.PlainText
          text: root.sel >= 0 && root.items[root.sel] ? root.items[root.sel].name : "Apps"
          font.family: Style.font.family
          font.bold: true
          font.pixelSize: wheel.width * 0.05
          color: root.fg
        }
        Text {
          anchors.horizontalCenter: parent.horizontalCenter
          textFormat: Text.PlainText
          text: root.sel >= 0 ? "release L2 to open" : "aim with right stick"
          font.family: Style.font.family
          font.pixelSize: wheel.width * 0.021
          color: Util.alpha(root.fg, 0.65)
        }
      }
    }

    // --- hold to clear the line, drawn over the window it applies to
    Item {
      visible: root.mode === "hold"
      x: (root.target.x || 0) - (panel.screen ? panel.screen.x : 0)
      y: (root.target.y || 0) - (panel.screen ? panel.screen.y : 0)
      width: root.target.w || 0
      height: root.target.h || 0

      Canvas {
        id: closeRing
        anchors.centerIn: parent
        width: Style.space(120)
        height: width
        property real progress: root.progress
        onProgressChanged: requestPaint()
        onPaint: {
          var c = getContext("2d")
          c.reset()
          var mid = width / 2
          var line = width * 0.08
          if (mid < 20) return
          c.beginPath()
          c.arc(mid, mid, mid - 1, 0, 2 * Math.PI, false)
          c.fillStyle = Util.alpha(Commons.Color.background, 0.9)
          c.fill()
          c.lineWidth = line
          c.beginPath()
          c.arc(mid, mid, mid - line * 1.5, 0, 2 * Math.PI, false)
          c.strokeStyle = Util.alpha(root.fg, 0.2)
          c.stroke()
          c.beginPath()
          c.arc(mid, mid, mid - line * 1.5, -Math.PI / 2, -Math.PI / 2 + 2 * Math.PI * progress, false)
          c.strokeStyle = root.accent
          c.stroke()
        }
        Text {
          anchors.centerIn: parent
          textFormat: Text.PlainText
          text: root.target.label || ""
          font.family: Style.font.family
          font.bold: true
          font.pixelSize: closeRing.width * 0.15
          color: root.fg
        }
      }
    }

    // --- carrying a window between workspaces
    Rectangle {
      visible: root.mode === "grab"
      x: (root.target.x || 0) - (panel.screen ? panel.screen.x : 0)
      y: (root.target.y || 0) - (panel.screen ? panel.screen.y : 0)
      width: root.target.w || 0
      height: root.target.h || 0
      color: Util.alpha(root.accent, 0.08)
      border.color: root.accent
      border.width: Style.space(4)

      Rectangle {
        anchors.centerIn: parent
        width: grabLabel.implicitWidth + Style.space(40)
        height: grabLabel.implicitHeight + Style.space(24)
        radius: height / 2
        color: Util.alpha(Commons.Color.background, 0.92)
        Text {
          id: grabLabel
          anchors.centerIn: parent
          textFormat: Text.PlainText
          horizontalAlignment: Text.AlignHCenter
          text: "L1  \u25c0   Workspace " + (root.target.ws || "") + "   \u25b6  R1\n\u25b3 fullscreen   \u25cb close   stick swaps   D-pad resizes"
          font.family: Style.font.family
          font.bold: true
          font.pixelSize: Style.font.title
          color: root.fg
        }
      }
    }

    // --- button guide
    BorderSurface {
      visible: root.mode === "guide"
      anchors.centerIn: parent
      width: guideFlow.width + Style.space(56)
      height: guideFlow.height + Style.space(56)
      color: Util.alpha(Commons.Color.background, 0.97)
      borderSpec: Border.surfaceSpec("popups", "border", Commons.Color.popups.border, Math.max(1, Style.space(2)))
      radius: Style.cornerRadius

      Row {
        id: guideFlow
        anchors.centerIn: parent
        spacing: Style.space(48)
        Repeater {
          model: [root.sections.slice(0, 2), root.sections.slice(2)]
          Column {
            required property var modelData
            spacing: Style.space(20)
            Repeater {
              model: parent.modelData
              Column {
                required property var modelData
                spacing: Style.space(6)
                Text {
                  textFormat: Text.PlainText
                  text: modelData[0]
                  font.family: Style.font.family
                  font.bold: true
                  font.pixelSize: Style.font.title
                  color: root.accent
                }
                Repeater {
                  model: modelData[1]
                  Row {
                    required property var modelData
                    Text {
                      width: Style.space(170)
                      textFormat: Text.PlainText
                      text: modelData[0]
                      font.family: Style.font.family
                      font.bold: true
                      font.pixelSize: Style.font.title * 0.9
                      color: root.fg
                    }
                    Text {
                      width: Style.space(240)
                      textFormat: Text.PlainText
                      text: modelData[1]
                      font.family: Style.font.family
                      font.pixelSize: Style.font.title * 0.9
                      color: Util.alpha(root.fg, 0.75)
                    }
                  }
                }
              }
            }
          }
        }
      }
    }

    // --- radio: a row of covers, with the station and the live song underneath
    Rectangle {
      id: radio
      visible: root.mode === "radio"
      anchors { left: parent.left; right: parent.right; top: parent.top }
      height: Style.space(500)
      gradient: Gradient {
        GradientStop { position: 0.0; color: Util.alpha(Commons.Color.background, 0.97) }
        GradientStop { position: 0.8; color: Util.alpha(Commons.Color.background, 0.94) }
        GradientStop { position: 1.0; color: Util.alpha(Commons.Color.background, 0) }
      }

      Row {
        id: bandRow
        anchors.horizontalCenter: parent.horizontalCenter
        y: Style.space(44)
        spacing: Style.space(28)
        Text {
          text: "L2"
          font.family: Style.font.family
          font.pixelSize: Style.font.title * 0.85
          color: Util.alpha(root.fg, 0.4)
        }
        Repeater {
          model: root.station.bands || []
          Text {
            required property var modelData
            textFormat: Text.PlainText
            text: modelData
            font.family: Style.font.family
            font.bold: modelData === root.station.band
            font.pixelSize: Style.font.title * 0.85
            color: modelData === root.station.band ? root.accent : Util.alpha(root.fg, 0.5)
          }
        }
        Text {
          text: "R2"
          font.family: Style.font.family
          font.pixelSize: Style.font.title * 0.85
          color: Util.alpha(root.fg, 0.4)
        }
      }

      Item {
        id: covers
        anchors.horizontalCenter: parent.horizontalCenter
        y: Style.space(80)
        width: parent.width
        height: Style.space(150)
        readonly property real gap: Style.space(136)

        Repeater {
          model: root.stations
          Rectangle {
            id: tile
            required property var modelData
            required property int index
            readonly property int count: root.stations.length
            // Shortest way round, so the row loops.
            readonly property int away: {
              var half = Math.floor(count / 2)
              return ((index - (root.station.index || 0) + half) % count + count) % count - half
            }
            readonly property bool on: away === 0
            readonly property real targetX: covers.width / 2 + away * covers.gap - width / 2
            width: Style.space(120)
            height: width
            anchors.verticalCenter: parent.verticalCenter
            x: targetX
            z: on ? 1 : 0
            scale: on ? 1.2 : 0.85
            opacity: on ? 1 : Math.max(0, 0.65 - Math.abs(away) * 0.12)
            color: Commons.Color.background
            border.color: on ? root.accent : Util.alpha(root.fg, 0.2)
            border.width: on ? Style.space(3) : 1
            // A tile wrapping round to the other end jumps instead of crossing the row.
            Behavior on x { enabled: Math.abs(tile.targetX - tile.x) < covers.gap * 1.5; NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }
            Behavior on scale { NumberAnimation { duration: 180; easing.type: Easing.OutCubic } }

            Text {
              anchors.fill: parent
              anchors.margins: Style.space(10)
              visible: art.status !== Image.Ready
              textFormat: Text.PlainText
              text: tile.modelData.name
              wrapMode: Text.Wrap
              horizontalAlignment: Text.AlignHCenter
              verticalAlignment: Text.AlignVCenter
              font.family: Style.font.family
              font.pixelSize: Style.font.title * 0.8
              color: root.fg
            }
            Image {
              id: art
              anchors.fill: parent
              anchors.margins: tile.border.width
              source: tile.modelData.art || ""
              asynchronous: true
              fillMode: Image.PreserveAspectCrop
            }
          }
        }
      }

      Column {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: covers.bottom
        anchors.topMargin: Style.space(16)
        width: Style.space(640)
        spacing: Style.space(5)
        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          textFormat: Text.PlainText
          text: root.station.name || ""
          elide: Text.ElideRight
          font.family: Style.font.family
          font.bold: true
          font.pixelSize: Style.font.title * 1.1
          color: root.accent
        }
        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          textFormat: Text.PlainText
          text: root.tuning ? "Tuning in\u2026" : (root.song || "Nothing playing")
          elide: Text.ElideRight
          font.family: Style.font.family
          font.bold: true
          font.pixelSize: Style.font.title * 1.7
          color: root.fg
        }
        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          textFormat: Text.PlainText
          text: root.tuning ? " " : root.songArtist + (root.song && !root.songPlaying ? "  \u00b7  paused" : "")
          elide: Text.ElideRight
          font.family: Style.font.family
          font.pixelSize: Style.font.title * 1.1
          color: Util.alpha(root.fg, 0.7)
        }
        Item { width: 1; height: Style.space(4) }
        Rectangle {
          anchors.horizontalCenter: parent.horizontalCenter
          width: Style.space(320)
          height: Style.space(3)
          radius: height / 2
          color: Util.alpha(root.fg, 0.2)
          Rectangle {
            height: parent.height
            radius: height / 2
            width: root.tuning || !root.songLength ? 0 : parent.width * Math.min(1, Math.max(0, root.player.position / root.songLength))
            color: root.accent
          }
        }
        Item { width: 1; height: Style.space(4) }
        Text {
          width: parent.width
          horizontalAlignment: Text.AlignHCenter
          textFormat: Text.PlainText
          text: "L1 R1 station     \u2715 play / pause     \u25a1 previous     \u25cb next"
          font.family: Style.font.family
          font.pixelSize: Style.font.title * 0.75
          color: Util.alpha(root.fg, 0.5)
        }
      }
    }
  }
}
