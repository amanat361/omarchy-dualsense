#!/usr/bin/python3
"""DualSense -> Omarchy. Standard library only.

Reads the pad from /dev/input, types through /dev/uinput, talks to Hyprland
over its socket, and prints one JSON line per overlay change for Service.qml.
Started and stopped by the plugin; nothing here persists outside this process.
"""
import fcntl, json, math, os, re, select, shlex, shutil, signal, socket, struct, subprocess, sys, threading, time
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNTIME = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
EVENT = struct.Struct("llHHi")
EV_SYN, EV_KEY, EV_REL, EV_ABS, EV_FF = 0, 1, 2, 3, 21

CROSS, CIRCLE, TRIANGLE, SQUARE = 304, 305, 307, 308
L1, R1, L2, R2 = 310, 311, 312, 313
CREATE, OPTIONS, PS, L3, R3 = 314, 315, 316, 317, 318
LX, LY, RX, RY, HATX, HATY = 0, 1, 3, 4, 16, 17

KEY_ESC, KEY_TAB, KEY_ENTER, KEY_SHIFT = 1, 15, 28, 42
KEY_V, KEY_SUPER = 47, 125
KEY_BACKSPACE, KEY_U, KEY_CTRL, KEY_HOME = 14, 22, 29, 102
KEY_UP, KEY_LEFT, KEY_RIGHT, KEY_DOWN = 103, 105, 106, 108
# Names usable in a config chord such as "ctrl+shift+[".
CHORD = {"ctrl": KEY_CTRL, "shift": KEY_SHIFT, "alt": 56, "super": KEY_SUPER, "esc": KEY_ESC, "tab": KEY_TAB,
         "enter": KEY_ENTER, "space": 57, "backspace": KEY_BACKSPACE, "delete": 111, "home": KEY_HOME, "end": 107,
         "pageup": 104, "pagedown": 109, "up": KEY_UP, "down": KEY_DOWN, "left": KEY_LEFT, "right": KEY_RIGHT}
for first, row in ((2, "1234567890-="), (16, "qwertyuiop[]"), (30, "asdfghjkl;'`"), (43, "\\zxcvbnm,./")):
    CHORD.update({name: first + i for i, name in enumerate(row)})
CHORD.update({f"f{i}": 58 + i for i in range(1, 11)}, f11=87, f12=88)
KEYS = sorted(set(CHORD.values()))
# Layers that never take the keyboard; any other open layer is a menu or prompt.
PASSIVE = re.compile(r"omarchy-(background|bar.*|osd|notifications|dualsense)")
REL_HWHEEL, REL_WHEEL, REL_WHEEL_HI, REL_HWHEEL_HI = 6, 8, 11, 12

HOLD = 0.30         # D-pad left becomes the radio, R2 shows the Super layer, after this long
PAUSE = 0.80        # hold PS this long to pause the controller
CLEAR = 0.75        # hold Circle this long to clear the line
RING = 0.25         # show the ring after this, so taps don't flash it
PICK = 0.50         # hold Create this long to pick what to screenshot
TUNE = 0.45         # settle time before a station actually starts
CROSS_GUARD = 0.30  # ignore Return right after the screen changed under you
QUIET = 3.0         # how long Spotify may not grab focus after a station change
TICK = 0.016

MPRIS = ["busctl", "--user", "--timeout=3"]
PLAYER = ["org.mpris.MediaPlayer2.spotify", "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player"]


GUIDE = [
    ["Move around", [["L1 / R1", "previous / next workspace"], ["Left stick", "focus another window"],
                     ["Right stick", "scroll"], ["D-pad", "arrow keys"], ["L2 + right stick", "app wheel"],
                     ["Triangle", "Omarchy menu"]]],
    ["Type and talk", [["Cross", "Return"], ["Circle", "Backspace"], ["Hold Circle", "clear line"],
                       ["Options", "Escape"], ["Square", "start / stop dictation"],
                       ["R2 + Square", "dictate, then paste and send"],
                       ["Left stick click", "cancel dictation"], ["Right stick click", "paste"],
                       ["R2", "Tab"]]],
    ["Windows", [["R2 + Circle", "close window"], ["R2 + L1 / R1", "carry window to workspace"],
                 ["R2 + left stick", "swap windows"], ["R2 + D-pad", "resize window"],
                 ["R2 + Triangle", "fullscreen"]]],
    ["Radio (hold D-pad left)", [["L1 / R1", "change station"], ["L2 / R2", "mixes, playlists, albums"],
                                 ["Cross", "play / pause"], ["Circle / Square", "next / previous song"]]],
    ["Screenshot", [["Create", "whole screen, then paste it"], ["Hold Create", "pick with the touchpad"]]],
    ["Controller", [["PS", "this guide"], ["Hold PS", "pause / resume controller"]]],
]


class Virtual:
    """A uinput device. Keyboard and wheel are separate so libinput classifies both."""

    def __init__(self, name, keys=(), rels=()):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, 0x40045564, EV_KEY)
        for k in keys:
            fcntl.ioctl(self.fd, 0x40045565, k)
        if rels:
            fcntl.ioctl(self.fd, 0x40045564, EV_REL)
            for r in rels:
                fcntl.ioctl(self.fd, 0x40045566, r)
        fcntl.ioctl(self.fd, 0x405C5503, struct.pack("HHHH80sI", 6, 0x1209, 0xD5E5, 1, name.encode(), 0))
        fcntl.ioctl(self.fd, 0x5501)

    def emit(self, *events):
        data = b"".join(EVENT.pack(0, 0, *e) for e in events) + EVENT.pack(0, 0, EV_SYN, 0, 0)
        os.write(self.fd, data)


class Output:
    """Everything with a side effect lives here, so tests can swap it out."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.kbd = Virtual("omarchy-dualsense-keyboard", keys=KEYS)
        self.mouse = Virtual("omarchy-dualsense-wheel", keys=(272,),
                             rels=(0, 1, REL_HWHEEL, REL_WHEEL, REL_WHEEL_HI, REL_HWHEEL_HI))
        self.acc = [0.0, 0.0]
        self.children = []
        self.session = None  # the running dictation
        self.send = False
        self._locked = (0.0, False)

    def key(self, code, down):
        self.kbd.emit((EV_KEY, code, int(down)))

    def scroll(self, dx, dy):
        """dx/dy in 1/120ths of a wheel notch."""
        ev = []
        for i, (d, lo, hi) in enumerate(((dx, REL_HWHEEL, REL_HWHEEL_HI), (dy, REL_WHEEL, REL_WHEEL_HI))):
            if not d:
                continue
            ev.append((EV_REL, hi, d))
            self.acc[i] += d
            notches = int(self.acc[i] / 120)
            if notches:
                self.acc[i] -= notches * 120
                ev.append((EV_REL, lo, notches))
        if ev:
            self.mouse.emit(*ev)

    def hypr(self, command):
        sig = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE", "")
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(0.5)
                s.connect(f"{RUNTIME}/hypr/{sig}/.socket.sock")
                s.sendall(command.encode())
                return b"".join(iter(lambda: s.recv(8192), b"")).decode(errors="replace")
        except OSError as e:
            log(f"hyprland: {e}")
            return ""

    def dispatch(self, lua):
        reply = self.hypr("dispatch " + lua).strip()
        if reply != "ok":
            log(f"dispatch {lua}: {reply}")

    def locked(self):
        now = time.monotonic()
        if now - self._locked[0] > 0.3:
            # No answer counts as locked: never type blind.
            self._locked = (now, self.hypr("locked").strip() != "false")
        return self._locked[1]

    def window(self):
        """The focused window, or None on an empty workspace."""
        try:
            w = json.loads(self.hypr("j/activewindow"))
            return {"address": w["address"], "x": w["at"][0], "y": w["at"][1], "w": w["size"][0], "h": w["size"][1],
                    "ws": w["workspace"]["name"]}
        except (ValueError, KeyError, TypeError, IndexError):
            return None

    def app(self):
        """The class of the app that would receive a key press, or "" while a menu is open over it."""
        try:
            for screen in json.loads(self.hypr("j/layers")).values():
                for layers in screen["levels"].values():
                    if any(not PASSIVE.fullmatch(x["namespace"]) for x in layers):
                        return ""
            return json.loads(self.hypr("j/activewindow")).get("class", "")
        except (ValueError, KeyError, TypeError, AttributeError):
            return ""

    def resize(self, axis, step):
        """Grow (step > 0) or shrink the window, whichever side its movable edge is on."""
        try:
            w = self.window()
            m = next(m for m in json.loads(self.hypr("j/monitors")) if m["focused"])
            size = [m["width"] / m["scale"], m["height"] / m["scale"]]
            if m["transform"] % 2:
                size.reverse()
            left, top, right, bottom = m["reserved"]
            lo, hi = ((m["x"] + left, m["x"] + size[0] - right), (m["y"] + top, m["y"] + size[1] - bottom))[axis]
            start, length = ((w["x"], w["w"]), (w["y"], w["h"]))[axis]
        except (ValueError, KeyError, TypeError, StopIteration):
            return
        # Hyprland moves the split line, so a window against the far edge grows backwards.
        if start + length > hi - 40 and start > lo + 40:
            step = -step
        x, y = (step, 0) if axis == 0 else (0, step)
        self.dispatch("hl.dsp.window.resize({ x = %d, y = %d, relative = true })" % (x, y))

    def terminal(self):
        """Is the focused window a terminal? Decides how a line gets cleared."""
        m = re.search(r"^\s*class: (.*)$", self.hypr("activewindow"), re.M)
        return bool(m and re.search(r"foot|alacritty|kitty|ghostty|org\.omarchy", m[1], re.I))

    def spawn(self, argv):
        self.children = [c for c in self.children if c.poll() is None]
        try:
            self.children.append(subprocess.Popen(argv, start_new_session=True, stdin=subprocess.DEVNULL,
                                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        except OSError as e:
            log(f"spawn {argv[0]}: {e}")

    def run(self, command):
        self.spawn(["sh", "-c", command])

    def ui(self, **msg):
        print(json.dumps(msg), flush=True)

    def toast(self, icon, message):
        self.spawn(["omarchy-shell", "osd", "show", json.dumps({"icon": icon, "message": message})])

    def player(self, method, *args):
        self.spawn([*MPRIS, "call", *PLAYER, method, *args])

    def play(self, uri, shuffle):
        self.playing = uri
        threading.Thread(target=self._play, args=(uri, shuffle), daemon=True).start()

    def _play(self, uri, shuffle):
        """Spotify applies shuffle late and sometimes drops it, so confirm it around the album change."""
        want = "true" if shuffle else "false"

        def bus(*args):
            try:
                return subprocess.run([*MPRIS, *args], capture_output=True, text=True, timeout=4).stdout
            except (OSError, subprocess.TimeoutExpired):
                return ""

        def settled(seconds):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                if want in bus("get-property", *PLAYER, "Shuffle"):
                    return True
                time.sleep(0.05)
            return False

        for _ in range(2):
            if not settled(0.01):
                bus("set-property", *PLAYER, "Shuffle", "b", want)
                settled(1)
            if self.playing != uri:
                return  # already on to another station
            bus("call", *PLAYER, "OpenUri", "s", uri)
            time.sleep(0.8)
            if self.playing != uri or settled(0.01):
                return

    def quiet_spotify(self, on):
        """Spotify raises itself when handed an album; refuse that for a moment."""
        try:
            wins = [w["address"] for w in json.loads(self.hypr("j/clients")) if w["class"].lower() == "spotify"]
        except (ValueError, KeyError):
            wins = []
        for a in wins:
            self.dispatch('hl.dsp.window.set_prop({ window = "address:%s", prop = "focus_on_activate", value = "%s" })'
                          % (a, "0" if on else "unset"))
        return bool(wins)

    # --- dictation
    def ask(self, command, binary=False):
        try:
            out = subprocess.run(shlex.split(command), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=3).stdout
        except (OSError, subprocess.TimeoutExpired):
            out = b""
        return out if binary else out.decode(errors="replace")

    def voice(self):
        """"hot" while the mic is open, "busy" while the text is on its way, else "idle"."""
        status = self.ask(self.cfg["dictate_status"])
        if re.search(self.cfg["dictate_hot"], status):
            return "hot"
        return "busy" if re.search(self.cfg["dictate_busy"], status) else "idle"

    def clipboard(self):
        return self.ask("wl-paste --no-newline", binary=True)

    def music(self, *args):
        return self.ask(shlex.join([*MPRIS, args[0], *PLAYER, *args[1:]]))

    def dictate(self, send=False):
        """Toggle dictation. With send, or if send was asked for at any point
        while talking, the finished text is pasted and submitted."""
        if not shutil.which(shlex.split(self.cfg["dictate"])[0]):
            return self.toast("\uf130", "No dictation: omarchy voxtype install")
        running = self.session and self.session.is_alive()
        self.send = send or (running and self.send)
        if send:
            self.toast("\uf130", "Dictation will send when you stop")
        if running:
            return self.toggle_voice()
        self.session = threading.Thread(target=self._dictation, daemon=True)
        self.session.start()

    def toggle_voice(self):
        # A tool that can press Return itself gets told to, on both presses.
        self.run(self.cfg["dictate_send"] if self.send and self.cfg["dictate_send"] else self.cfg["dictate"])

    def cancel_dictation(self):
        self.send = False
        self.run(self.cfg["dictate_cancel"])

    def _dictation(self):
        already = self.voice() == "hot"  # started from the keyboard; this press stops it
        before = self.clipboard()
        playing = not already and "Playing" in self.music("get-property", "PlaybackStatus")
        if playing:
            self.music("call", "Pause")
        self.toggle_voice()
        start = time.monotonic()
        while not already and self.voice() != "hot":
            if time.monotonic() - start > 10:  # waking a camera mic takes a while
                self.send = False
                break
            time.sleep(0.1)
        while self.voice() == "hot":
            time.sleep(0.1)
        if playing:
            self.music("call", "Play")
        target = self.window()
        start = time.monotonic()
        while self.voice() == "busy" and time.monotonic() - start < 90:
            time.sleep(0.1)
        if self.send:
            self.send = False
            if not self.cfg["dictate_send"]:
                self.submit(before, target)

    def submit(self, before, target):
        """Paste the new transcript and press Return, but only if that is clearly safe."""
        if self.cfg["dictate_output"] == "clipboard":
            for _ in range(15):
                if self.clipboard() != before:
                    break
                time.sleep(0.1)
            else:  # failed, empty, or the same words again: never send stale text
                return self.toast("\uf130", "Nothing new to send")
        now = self.window()
        if self.locked() or not target or not now or now["address"] != target["address"]:
            return self.toast("\uf130", "Window changed, not sent")
        if self.cfg["dictate_output"] == "clipboard":
            for code, down in ((KEY_SUPER, 1), (KEY_V, 1), (KEY_V, 0), (KEY_SUPER, 0)):
                self.key(code, down)
        time.sleep(0.5)  # let the app take the paste before Return
        self.key(KEY_ENTER, 1)
        self.key(KEY_ENTER, 0)


def chord(text):
    """"ctrl+shift+[" as key codes, the key itself last."""
    try:
        return [CHORD[k] for k in text.lower().split("+")]
    except KeyError as e:
        log(f"config: unknown key {e} in {text!r}")
        return None


def log(msg):
    print(msg, file=sys.stderr, flush=True)


class Controller:
    def __init__(self, out, cfg, clock=time.monotonic):
        self.out, self.cfg, self.clock = out, cfg, clock
        self.paused = False
        self.band = 0
        self.stations = [0] * len(cfg["radio"])  # each band remembers its place
        self.wheel_sel = -1
        self.last_poke = -1e9
        self.quiet_until = None
        self.apps = [(re.compile(name, re.I), {b: keys for b, text in buttons.items() if (keys := chord(text))})
                     for name, buttons in cfg.get("apps", {}).items()]
        self.reset()

    def reset(self):
        for code in getattr(self, "held", ()):
            self.out.key(code, 0)
        if getattr(self, "wheel", False) or getattr(self, "radio", False) or getattr(self, "closing", None) or getattr(self, "grab", None) or getattr(self, "guide", False):
            self.out.ui(t="close")
        self.held = set()
        self.axes = {LX: 0.0, LY: 0.0, RX: 0.0, RY: 0.0}
        self.hat = {HATX: 0, HATY: 0}
        self.wheel = self.radio = False
        self.left_since = None
        self.ps_since = None
        self.guide = False
        self.layer_since = None  # R2 held: it acts as Super
        self.layer_used = False
        self.resizing = None  # (axis, direction) while R2 + D-pad is held
        self.resize_next = 0.0
        self.grab = None  # the window the layer outlines
        self.grab_check = 0.0
        self.circle_since = None
        self.closing = None  # the window the clear-line ring is drawn on
        self.create_since = None
        self.tune_at = None
        self.pending = None  # (arrow, chord, when): D-pad down on a button the app remaps
        self.guard_until = 0.0
        self.focus_dir = None
        self.focus_next = 0.0
        self.scroll_rem = [0.0, 0.0]

    # --- helpers
    def live(self):
        return not self.paused and not self.out.locked()

    def tap(self, code, mod=None):
        mods = mod if isinstance(mod, list) else [mod] if mod else []
        for m in mods:
            self.out.key(m, 1)
        self.out.key(code, 1)
        self.out.key(code, 0)
        for m in reversed(mods):
            self.out.key(m, 0)
        self.last_poke = self.clock()

    def poke(self):
        """A bare Shift tap, so using the pad counts as activity for the idle lock."""
        if self.clock() - self.last_poke > 10:
            self.tap(KEY_SHIFT)

    def hold(self, code, down):
        if down and code not in self.held:
            self.held.add(code)
            self.out.key(code, 1)
            self.last_poke = self.clock()
        elif not down and code in self.held:
            self.held.discard(code)
            self.out.key(code, 0)

    def guard(self):
        self.guard_until = self.clock() + CROSS_GUARD

    # --- input
    def event(self, etype, code, value):
        if etype == EV_KEY and value in (0, 1):
            self.button(code, value == 1)
        elif etype == EV_ABS:
            if code in self.axes:
                v = (value - 127.5) / 127.5
                self.axes[code] = 0.0 if abs(v) < 0.16 else v
                if self.wheel and code in (RX, RY):
                    self.aim()
            elif code in self.hat:
                self.dpad(code, value)

    def button(self, code, down):
        if code == PS:
            if down and not self.out.locked():
                self.ps_since = self.clock()
            elif not down and self.ps_since is not None:
                self.ps_since = None
                if self.paused:
                    self.toggle_pause()
                else:
                    self.show_guide(not self.guide)
            return
        if self.guide:
            if down:
                self.show_guide(False)
            return
        if self.radio and code in (L2, R2):
            if down:
                self.change_band(1 if code == R2 else -1)
            return
        if code == L2:
            return self.open_wheel() if down else self.close_wheel(launch=True)
        if code == R2 and not down:
            return self.layer_up()
        if code == CIRCLE and not down:
            return self.circle_up()
        if code == CREATE and not down:
            return self.create_up()
        if not down or not self.live():
            return
        if self.wheel:
            if code == CIRCLE:
                self.close_wheel(launch=False)
            return
        if self.layer_since is not None:
            return self.layer_button(code)
        if self.radio or (self.left_since is not None and code in (L1, R1)):
            return self.radio_button(code)
        if code in (L1, R1):
            self.out.dispatch('hl.dsp.focus({ workspace = "e%s1" })' % ("-" if code == L1 else "+"))
            self.guard()
        elif code == CROSS:
            if self.clock() >= self.guard_until:
                self.tap(KEY_ENTER)
        elif code == CIRCLE:
            self.tap(KEY_BACKSPACE)
            self.circle_since = self.clock()  # keep holding to clear the line
        elif code == R3:
            self.tap(KEY_V, mod=KEY_SUPER)  # Omarchy's universal paste
        elif code == SQUARE:
            self.out.dictate()
        elif code == L3:
            self.out.cancel_dictation()
        elif code == OPTIONS:
            self.tap(KEY_ESC)
        elif code == TRIANGLE:
            self.out.run(self.cfg["menu"])
        elif code == R2:
            self.layer_since = self.clock()  # Tab on release, Super layer while held
            self.layer_used = False
        elif code == CREATE:
            self.create_since = self.clock()  # screenshot on release, picker if held
        else:
            return
        self.poke()

    def dpad(self, axis, value):
        old, self.hat[axis] = self.hat[axis], value
        if axis == HATX and old == -1 and value != -1:
            self.left_up()
        pending, self.pending = self.pending, None
        if pending and not value and self.layer_since is None and not self.wheel and self.live():
            self.tap(pending[1][-1], mod=pending[1][:-1])
        for code, a, v in ((KEY_UP, HATY, -1), (KEY_DOWN, HATY, 1), (KEY_RIGHT, HATX, 1)):
            if a == axis and value != v:
                self.hold(code, False)
        if value and self.guide:
            self.show_guide(False)
            return
        if self.layer_since is not None:
            # Right / up grow, left / down shrink; repeats from tick() while held.
            self.resizing = (0, value) if axis == HATX else (1, -value)
            self.resize_next = 0.0
            if not value:
                self.resizing = None
        if not value or self.wheel or self.radio or self.layer_since is not None or not self.live():
            return
        if axis == HATX and value == -1:
            self.left_since = self.clock()
        else:
            name, code = {(HATY, -1): ("up", KEY_UP), (HATY, 1): ("down", KEY_DOWN), (HATX, 1): ("right", KEY_RIGHT)}[axis, value]
            keys = self.remap(name)
            if keys:
                self.pending = (code, keys, self.clock())  # chord on release, plain arrow if held
            else:
                self.hold(code, True)

    def remap(self, button):
        """The focused app's own chord for a D-pad button, from "apps" in the config."""
        app = self.out.app() if self.apps else ""
        return next((b[button] for name, b in self.apps if app and button in b and name.search(app)), None)

    # --- app wheel
    def open_wheel(self):
        if self.live() and not self.radio and self.layer_since is None and self.cfg["wheel"]:
            self.wheel = True
            self.wheel_sel = -1
            self.out.ui(t="wheel", items=[{"name": i["name"], "icon": i["icon"]} for i in self.cfg["wheel"]])
            self.aim()
            self.poke()

    def aim(self):
        x, y = self.axes[RX], self.axes[RY]
        if math.hypot(x, y) < 0.55:
            return  # keep the last pick, so letting the stick go doesn't lose it
        n = len(self.cfg["wheel"])
        sel = round((math.atan2(x, -y) % math.tau) / (math.tau / n)) % n
        if sel != self.wheel_sel:
            self.wheel_sel = sel
            self.out.ui(t="pick", sel=sel)

    def close_wheel(self, launch):
        if not self.wheel:
            return
        self.wheel = False
        self.out.ui(t="close")
        if launch and self.wheel_sel >= 0 and self.live():
            self.out.run(self.cfg["wheel"][self.wheel_sel]["run"])
            self.guard()

    # --- radio
    def now(self):
        band = self.cfg["radio"][self.band]
        return band, band["stations"][self.stations[self.band]]

    def change_band(self, step):
        self.band = (self.band + step) % len(self.cfg["radio"])
        self.tune_at = self.clock() + TUNE
        self.show_radio()

    def show_radio(self):
        band, s = self.now()
        self.out.ui(t="radio", index=self.stations[self.band], count=len(band["stations"]), band=band["band"],
                    name=s["name"], tuning=self.tune_at is not None,
                    bands=[b["band"] for b in self.cfg["radio"]],
                    stations=[{"name": x["name"], "art": x.get("art", "")} for x in band["stations"]])

    def open_radio(self):
        if self.cfg["radio"]:
            self.radio = True
            self.show_radio()
            self.poke()

    def radio_button(self, code):
        if not self.radio:
            self.open_radio()
        if not self.radio:
            return
        if code in (L1, R1):
            count = len(self.cfg["radio"][self.band]["stations"])
            self.stations[self.band] = (self.stations[self.band] + (1 if code == R1 else -1)) % count
            self.tune_at = self.clock() + TUNE
            self.show_radio()
        elif code == CROSS:
            if self.tune_at is not None:
                self.tune()
            else:
                self.out.player("PlayPause")
        elif code == CIRCLE:
            self.out.player("Next")
        elif code == SQUARE:
            self.out.player("Previous")
        self.poke()

    def tune(self):
        self.tune_at = None
        self.quiet_until = self.clock() + QUIET
        if not self.out.quiet_spotify(True):
            self.out.toast("\uf1bc", "Open Spotify to use the radio")
        # Plain album and playlist links only: Spotify's local controls jam on "?context=" links.
        band, s = self.now()
        self.out.play(s["uri"], band.get("shuffle", False))

    def left_up(self):
        if self.radio:
            self.radio = False
            if self.tune_at is not None:
                self.tune()
            self.out.ui(t="close")
        elif self.left_since is not None and self.live():
            self.tap(KEY_LEFT)
        self.left_since = None

    # --- R2 as Super
    def layer_button(self, code):
        if code == SQUARE:
            self.layer_used = True
            self.out.dictate(send=True)
            return self.poke()
        if code in (L1, R1):
            # r = every workspace number on this monitor, so empty ones are reachable too
            self.out.dispatch('hl.dsp.window.move({ workspace = "r%s1" })' % ("-" if code == L1 else "+"))
        elif code == TRIANGLE:
            self.out.dispatch('hl.dsp.window.fullscreen({ mode = "fullscreen" })')
        elif code == CIRCLE:
            self.out.dispatch("hl.dsp.window.close()")
        else:
            return
        self.layer_used = True
        self.guard()
        self.outline()
        self.poke()

    def outline(self):
        """Outline the window the layer acts on, following it as the layout settles."""
        self.grab_check = self.clock() + 0.15
        w = self.out.window()
        if w != self.grab:
            self.grab = w
            self.out.ui(**({"t": "grab", **w} if w else {"t": "close"}))

    def layer_up(self):
        if self.grab:
            self.out.ui(t="close")
        elif self.layer_since is not None and not self.layer_used and self.clock() - self.layer_since < HOLD and self.live():
            self.tap(KEY_TAB)
        self.layer_since = self.grab = self.resizing = None

    # --- PS button
    def toggle_pause(self):
        self.reset()
        self.paused = not self.paused
        self.out.toast("\uf11b", "Controller paused" if self.paused else "Controller on")

    def show_guide(self, on):
        if on:
            self.reset()
            self.guide = True
            self.out.ui(t="guide", sections=GUIDE)
            self.poke()
        else:
            self.guide = False
            self.out.ui(t="close")

    def circle_up(self):
        self.circle_since = None
        self.end_ring()

    def end_ring(self):
        if self.closing:
            self.closing = None
            self.out.ui(t="close")

    def create_up(self):
        if self.create_since is not None and self.live():
            self.out.run(self.cfg["screenshot"])
        self.create_since = None

    def clear_line(self):
        if self.out.terminal():
            self.tap(KEY_U, mod=KEY_CTRL)
        else:  # Ctrl+U is view-source in browsers, so select and delete instead
            self.tap(KEY_HOME, mod=KEY_SHIFT)
            self.tap(KEY_BACKSPACE)

    # --- time
    def busy(self):
        return self.left_since is not None or self.layer_since is not None or self.ps_since is not None or self.circle_since is not None or self.create_since is not None or self.tune_at is not None or self.pending is not None or any(self.axes.values())

    def tick(self, dt):
        now = self.clock()
        if self.quiet_until is not None and now >= self.quiet_until:
            self.quiet_until = None
            self.out.quiet_spotify(False)
        if self.tune_at is not None and now >= self.tune_at:
            self.tune()
        if self.ps_since is not None and now - self.ps_since >= PAUSE:
            self.toggle_pause()
        if self.layer_since is not None and now >= self.grab_check and self.live():
            if self.grab or now - self.layer_since >= HOLD:
                self.outline()
        if self.pending and now - self.pending[2] >= HOLD:
            code, self.pending = self.pending[0], None
            if self.live() and self.layer_since is None and not self.wheel:
                self.hold(code, True)
        if self.create_since is not None and now - self.create_since >= PICK:
            self.create_since = None
            if self.live():
                self.out.run(self.cfg["screenshot_pick"])
        if self.circle_since is not None and not self.closing and now - self.circle_since >= RING and self.live():
            self.closing = self.out.window()
            if self.closing:
                self.circle_since = now - RING
                self.out.ui(t="hold", label="Clear", ms=round((CLEAR - RING) * 1000), **self.closing)
        if self.circle_since is not None and now - self.circle_since >= CLEAR:
            self.circle_since = None  # once per hold
            target, now_focused = self.closing, self.out.window()
            self.end_ring()
            # Only if the window the ring was on still has focus.
            if target and now_focused and target["address"] == now_focused["address"] and self.live():
                self.clear_line()
        if self.resizing and now >= self.resize_next and self.live():
            first = not self.resize_next
            self.out.resize(self.resizing[0], self.resizing[1] * (60 if first else 30))
            self.resize_next = now + (0.3 if first else 0.05)
            self.layer_used = True
            self.guard()
            self.outline()
            self.poke()
        if self.left_since is not None and self.layer_since is None and not self.radio and now - self.left_since >= HOLD and self.live():
            self.open_radio()
        if self.wheel or self.radio or self.guide or not any(self.axes.values()) or not self.live():
            self.focus_dir = None
            return
        # Left stick: flick to move window focus, hold to keep moving.
        x, y = self.axes[LX], self.axes[LY]
        d = None
        if max(abs(x), abs(y)) > (0.4 if self.focus_dir else 0.7):
            d = ("l" if x < 0 else "r") if abs(x) > abs(y) else ("u" if y < 0 else "d")
        if d and (d != self.focus_dir or now >= self.focus_next):
            if self.layer_since is not None:
                self.out.dispatch('hl.dsp.window.swap({ direction = "%s" })' % d)
                self.layer_used = True
                self.outline()
            else:
                self.out.dispatch('hl.dsp.focus({ direction = "%s" })' % d)
            self.focus_next = now + (0.45 if d != self.focus_dir else 0.25)
            self.guard()
            self.poke()
        self.focus_dir = d
        if self.layer_since is not None:
            return
        # Right stick: smooth scroll, gentle near the centre.
        sign = -1 if self.cfg.get("scroll_invert") else 1
        step = []
        for i, v in enumerate((self.axes[RX], -self.axes[RY])):
            want = self.scroll_rem[i] + v * abs(v) * self.cfg["scroll_speed"] * 120 * dt * sign
            step.append(int(want))
            self.scroll_rem[i] = want - int(want)
        if any(step):
            self.out.scroll(*step)


def find_pad():
    for name in Path("/sys/class/input").glob("event*/device/name"):
        try:
            if re.fullmatch(r"(Sony Interactive Entertainment )?DualSense (Edge )?Wireless Controller", name.read_text().strip()):
                return "/dev/input/" + name.parts[4]
        except OSError:
            pass
    return None


def load_config(path=None):
    """config.json is yours and stays out of git; the example is the fallback."""
    mine = HERE / "config.json"
    cfg = json.loads((path or (mine if mine.exists() else HERE / "config.example.json")).read_text())
    if "dictate" not in cfg:
        cfg["dictate"] = "voxtype record toggle"
        cfg.setdefault("dictate_send", "voxtype record toggle --auto-submit")
    cfg.setdefault("dictate_send", "")  # empty: paste and press Return ourselves
    cfg.setdefault("dictate_cancel", "voxtype record cancel")
    cfg.setdefault("dictate_status", "voxtype status")
    cfg.setdefault("dictate_hot", "recording")
    cfg.setdefault("dictate_busy", "transcribing")
    cfg.setdefault("dictate_output", "types")  # or "clipboard"
    cfg.setdefault("menu", "omarchy-menu")
    cfg.setdefault("wheel", [])
    cfg.setdefault("radio", [])
    cfg.setdefault("screenshot", "omarchy-capture-screenshot fullscreen")
    cfg.setdefault("screenshot_pick", "omarchy-capture-screenshot")
    cfg.setdefault("scroll_speed", 14)
    return cfg


class Rumble:
    """Two canned buzzes: one soft pulse for "done", two firm ones for "needs you"."""

    def __init__(self, fd):
        self.fd, self.ids = fd, {}
        for kind, strong, weak, length, delay, count in (("done", 0x5000, 0x9000, 220, 0, 1),
                                                         ("ask", 0xC000, 0xC000, 160, 130, 2)):
            # struct ff_effect: type=FF_RUMBLE, id=-1 (new), direction, trigger x2, length, delay, magnitudes
            effect = bytearray(struct.pack("HhHHHHH2xHH28x", 0x50, -1, 0, 0, 0, length, delay, strong, weak))
            fcntl.ioctl(fd, 0x40304580, effect, True)
            self.ids[kind] = (struct.unpack_from("h", effect, 2)[0], count)

    def play(self, kind):
        if kind in self.ids:
            effect, count = self.ids[kind]
            os.write(self.fd, EVENT.pack(0, 0, EV_FF, effect, count))


def open_pad(path):
    """Read-write for rumble; read-only still gives working buttons."""
    try:
        return os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except PermissionError:
        return os.open(path, os.O_RDONLY | os.O_NONBLOCK)


def main():
    cfg = load_config()
    lock = open(f"{RUNTIME}/omarchy-dualsense.lock", "w")
    for _ in range(50):  # a hot reload may overlap the old instance briefly
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            time.sleep(0.1)
    else:
        sys.exit("another controller.py is running")
    parent = os.getppid()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    out = Output(cfg)
    pad = Controller(out, cfg)
    fd = rumble = None
    inbox = [0]  # stdin: "buzz done" / "buzz ask" lines from Service.qml
    try:
        while os.getppid() == parent:
            if fd is None:
                path = find_pad()
                try:
                    fd = open_pad(path) if path else None
                except OSError as e:  # udev may not have set permissions yet
                    log(f"open {path}: {e}")
                if fd is None:
                    time.sleep(2)
                    continue
                rumble = None
                if cfg.get("rumble", True):
                    try:
                        rumble = Rumble(fd)
                    except OSError as e:
                        log(f"no rumble: {e}")
                log(f"pad: {path}")
                out.ui(t="pad", connected=True)
                last = time.monotonic()
            ready, _, _ = select.select([fd, *inbox], [], [], TICK if pad.busy() else 2)
            try:
                if 0 in ready:
                    text = os.read(0, 4096).decode(errors="replace")
                    if not text:
                        inbox = []
                    kinds = re.findall(r"^buzz (\w+)$", text, re.M)
                    if kinds and rumble and not pad.paused:
                        rumble.play("ask" if "ask" in kinds else kinds[-1])
                if fd in ready:
                    for _, _, etype, code, value in EVENT.iter_unpack(os.read(fd, EVENT.size * 64)):
                        pad.event(etype, code, value)
            except OSError:
                os.close(fd)
                fd = None
                pad.reset()
                out.ui(t="pad", connected=False)
                continue
            now = time.monotonic()
            pad.tick(min(now - last, 0.05))
            last = now
    finally:
        pad.reset()
        if pad.quiet_until is not None:
            out.quiet_spotify(False)


if __name__ == "__main__":
    main()
