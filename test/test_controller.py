import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import controller as c
EXAMPLE = c.HERE / "config.example.json"

class Fake:
    def __init__(self): self.calls, self.lock, self.win, self.cls = [], False, 'a', 'foot'
    def window(self): return self.win and dict(address=self.win, x=0, y=0, w=9, h=9)
    def locked(self): return self.lock
    def app(self): return self.cls
    def __getattr__(self, n): return lambda *a, **k: self.calls.append((n, *a, *([k] if k else [])))

class T(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.o = Fake()
        self.p = c.Controller(self.o, c.load_config(EXAMPLE), clock=lambda: self.now)
        self.p.last_poke = self.now
    def press(self, b): self.p.event(1, b, 1)
    def rel(self, b): self.p.event(1, b, 0)
    def adv(self, s): self.now += s; self.p.tick(0.016)
    def named(self, n): return [x for x in self.o.calls if x[0] == n]
    def ui(self): return [x[1]["t"] for x in self.named("ui")]

    def test_workspaces(self):
        self.press(c.L1); self.press(c.R1)
        self.assertEqual([x[1] for x in self.named("dispatch")],
                         ['hl.dsp.focus({ workspace = "e-1" })', 'hl.dsp.focus({ workspace = "e+1" })'])
    def test_cross_is_one_tap_and_guarded(self):
        self.press(c.R1); self.press(c.CROSS)
        self.assertEqual(self.named("key"), [])
        self.now += .5; self.press(c.CROSS)
        self.assertEqual(self.named("key"), [("key", 28, 1), ("key", 28, 0)])
    def test_wheel_launch_and_cancel(self):
        self.press(c.L2); self.p.event(3, c.RX, 255); self.p.event(3, c.RX, 128); self.rel(c.L2)
        self.assertEqual(self.named("run"), [("run", self.p.cfg["wheel"][2]["run"])])
        self.press(c.L2); self.rel(c.L2)  # no aim, no launch
        self.press(c.L2); self.p.event(3, c.RY, 0); self.press(c.CIRCLE); self.rel(c.L2)
        self.assertEqual(len(self.named("run")), 1)
        self.assertEqual(self.named("key"), [])
    def test_dpad_left_tap_vs_radio(self):
        self.p.event(3, c.HATX, -1); self.adv(.1); self.p.event(3, c.HATX, 0)
        self.assertEqual(self.named("key"), [("key", 105, 1), ("key", 105, 0)])
        self.p.event(3, c.HATX, -1); self.adv(.35)
        self.assertTrue(self.p.radio)
        self.press(c.R1); self.press(c.R1); self.assertEqual(self.named("player"), [])
        self.adv(.5)
        self.assertEqual(self.named("play"), [("play", self.p.cfg["radio"][0]["stations"][2]["uri"], True)])
        self.p.event(3, c.HATX, 0)
        self.assertEqual(self.ui()[-1], "close")
        self.assertEqual(self.named("dispatch"), [])
        self.assertEqual(len(self.named("key")), 2)
    def test_browsing_radio_without_changing_plays_nothing(self):
        self.p.event(3, c.HATX, -1); self.adv(.4); self.p.event(3, c.HATX, 0); self.adv(1)
        self.assertEqual(self.named("player"), [])
    def test_locked_and_paused_do_nothing(self):
        for state in ("lock", "pause"):
            self.o.lock = state == "lock"
            if state == "pause": self.press(c.PS); self.adv(.9); self.rel(c.PS)
            self.o.calls.clear()
            for b in (c.CROSS, c.CIRCLE, c.SQUARE, c.TRIANGLE, c.L1, c.R1, c.L2, c.R2, c.CREATE):
                self.press(b); self.rel(b)
            for h in (c.HATX, c.HATY):
                for v in (-1, 0, 1, 0): self.p.event(3, h, v)
            self.p.event(3, c.RY, 255); self.p.event(3, c.LX, 255); self.adv(.5)
            self.assertEqual(self.o.calls, [], state)
    def test_held_key_released_on_disconnect(self):
        self.p.event(3, c.HATY, -1); self.p.reset()
        self.assertEqual(self.named("key"), [("key", 103, 1), ("key", 103, 0)])
    def test_scroll_and_focus(self):
        self.p.event(3, c.RY, 255); self.adv(.016)
        self.assertLess(self.named("scroll")[0][2], 0)
        self.p.event(3, c.LX, 255); self.adv(.016); self.adv(.016)
        self.assertEqual(len(self.named("dispatch")), 1)
    def test_circle_backspace_then_clear(self):
        self.o.terminal = lambda: True
        k = lambda: [x[1:] for x in self.named("key")]
        self.press(c.CIRCLE); self.assertEqual(k(), [(14, 1), (14, 0)])  # immediate, not on release
        self.adv(.2); self.rel(c.CIRCLE); self.assertEqual(self.ui(), [])
        self.press(c.CIRCLE); self.adv(.3); self.adv(.6); self.adv(2); self.rel(c.CIRCLE)
        self.assertEqual(k()[4:], [(29, 1), (22, 1), (22, 0), (29, 0)])
        self.assertEqual(self.ui(), ["hold", "close"]); self.assertEqual(self.named("dispatch"), [])
    def test_options_is_escape(self):
        self.press(c.OPTIONS); self.rel(c.OPTIONS)
        self.assertEqual(self.named("key"), [("key", 1, 1), ("key", 1, 0)])
    def test_circle_hold_in_wheel_or_locked_never_clears(self):
        self.press(c.L2); self.press(c.CIRCLE); self.adv(1); self.rel(c.CIRCLE); self.rel(c.L2)
        self.assertEqual(self.named("key"), [])
        self.press(c.CIRCLE); self.o.lock = True; self.adv(1); self.rel(c.CIRCLE)
        self.assertEqual(self.named("key"), [("key", 14, 1), ("key", 14, 0)])
    def test_create_screenshots(self):
        self.press(c.CREATE); self.adv(.1); self.rel(c.CREATE); self.press(c.CREATE); self.adv(.6); self.rel(c.CREATE)
        self.assertEqual([x[1] for x in self.named("run")], ["omarchy-capture-screenshot fullscreen", "omarchy-capture-screenshot"])
        self.assertEqual(self.named("key"), [])
    def test_ring_cancel_and_focus_change(self):
        self.press(c.CIRCLE); self.adv(.3); self.assertEqual(self.ui(), ["hold"])
        self.rel(c.CIRCLE); self.assertEqual(self.ui(), ["hold", "close"])
        self.press(c.CIRCLE); self.adv(.3); self.o.win = 'b'; self.adv(.6); self.rel(c.CIRCLE)
        self.o.win = None
        self.press(c.CIRCLE); self.adv(.3); self.adv(.6); self.rel(c.CIRCLE)
        self.assertEqual(self.ui(), ["hold", "close"] * 2)
        self.assertEqual(self.named("dispatch"), [])
        self.assertEqual({x[1] for x in self.named("key")}, {14}); self.assertEqual(len(self.named("key")), 6)
    def test_tuning_keeps_spotify_in_background(self):
        self.p.event(3, c.HATX, -1); self.adv(.4); self.press(c.R1); self.p.event(3, c.HATX, 0)
        order = [x[0] for x in self.o.calls if x[0] in ("quiet_spotify", "play")]
        self.assertEqual(order, ["quiet_spotify", "play"])
        self.adv(1); self.assertEqual(self.named("quiet_spotify"), [("quiet_spotify", True)])
        self.adv(3); self.assertEqual(self.named("quiet_spotify")[-1], ("quiet_spotify", False))
    def moves(self): return [x[1] for x in self.named("dispatch")]
    def test_app_remap(self):
        k = lambda: [x[1:] for x in self.named("key")]
        self.o.cls = "com.t3tools.T3Code"
        self.p.event(3, c.HATY, 1); self.adv(.1); self.assertEqual(k(), []); self.p.event(3, c.HATY, 0); self.adv(1)
        self.assertEqual(k(), [(29, 1), (42, 1), (27, 1), (27, 0), (42, 0), (29, 0)]); self.o.calls.clear()
        self.p.event(3, c.HATY, -1); self.p.event(3, c.HATY, 0)
        self.assertEqual(k()[2], (26, 1)); self.o.calls.clear()
        self.p.event(3, c.HATY, -1); self.adv(.35); self.p.event(3, c.HATY, 0)  # held: the real arrow
        self.assertEqual(k(), [(103, 1), (103, 0)]); self.o.calls.clear()
        self.p.event(3, c.HATY, 1); self.press(c.R2); self.p.event(3, c.HATY, 0)  # became a resize
        self.p.event(3, c.HATY, 0); self.adv(1); self.rel(c.R2); self.assertEqual(k(), []); self.o.calls.clear()
        self.p.event(3, c.HATY, 1); self.o.lock = True; self.p.event(3, c.HATY, 0); self.o.lock = False
        self.assertEqual(k(), [])
        self.o.cls = ""; self.p.event(3, c.HATY, 1); self.p.event(3, c.HATY, 0)  # a menu is open on top
        self.assertEqual(k(), [(108, 1), (108, 0)])
    def test_chords(self):
        self.assertEqual(c.chord("Ctrl+Shift+["), [29, 42, 26])
        self.assertEqual([c.chord(x)[0] for x in "z/;`\\0m"] + c.chord("f12"), [44, 53, 39, 41, 43, 11, 50, 88])
        err, c.log = c.log, lambda m: None
        try: self.assertIsNone(c.chord("ctrl+nope"))
        finally: c.log = err
    def test_menu_over_app(self):
        o = c.Output.__new__(c.Output)
        for ns, want in (("omarchy-bar", "T3Code"), ("omarchy-dualsense", "T3Code"), ("omarchy-menu", "")):
            o.hypr = lambda q: c.json.dumps({"x": {"levels": {"3": [{"namespace": ns}]}}} if "layers" in q else {"class": "T3Code"})
            self.assertEqual(o.app(), want)
    def test_down_is_a_plain_arrow(self):
        self.p.event(3, c.HATY, 1); self.adv(1); self.p.event(3, c.HATY, 0)
        self.assertEqual(self.named("key"), [("key", 108, 1), ("key", 108, 0)])
    def test_r2_tap_is_tab_hold_is_not(self):
        self.press(c.R2); self.adv(.1); self.rel(c.R2)
        self.assertEqual(self.named("key"), [("key", 15, 1), ("key", 15, 0)])
        self.press(c.R2); self.adv(.4); self.assertEqual(self.ui(), ["grab"]); self.rel(c.R2)
        self.assertEqual(self.ui(), ["grab", "close"]); self.assertEqual(len(self.named("key")), 2)
    def test_super_layer(self):
        self.press(c.R2)
        for b in (c.R1, c.L1, c.TRIANGLE): self.press(b); self.rel(b)
        for b in (c.CROSS, c.L2, c.OPTIONS, c.R3): self.press(b); self.rel(b)
        self.p.event(3, c.LX, 255); self.adv(.016); self.p.event(3, c.LX, 128); self.p.event(3, c.RY, 255); self.adv(.016)
        self.rel(c.R2)
        self.assertEqual(self.moves(), ['hl.dsp.window.move({ workspace = "r+1" })', 'hl.dsp.window.move({ workspace = "r-1" })',
            'hl.dsp.window.fullscreen({ mode = "fullscreen" })', 'hl.dsp.window.swap({ direction = "r" })'])
        self.assertEqual(self.named("key") + self.named("run") + self.named("dictate") + self.named("scroll"), [])
        self.press(c.L1); self.assertEqual(self.moves()[-1], 'hl.dsp.focus({ workspace = "e-1" })')
    def test_layer_resize_repeats_and_stops(self):
        self.press(c.R2); self.p.event(3, c.HATX, 1); self.adv(.016); self.adv(.1); self.adv(.25); self.adv(.05)
        self.p.event(3, c.HATX, 0); self.adv(1)
        self.p.event(3, c.HATY, 1); self.adv(.016); self.rel(c.R2); self.adv(1); self.p.event(3, c.HATY, 0)
        self.assertEqual(self.named("resize"), [("resize", 0, 60), ("resize", 0, 30), ("resize", 0, 30), ("resize", 1, -60)])
        self.assertEqual(self.named("key"), []); self.assertFalse(self.p.radio)
        self.press(c.R2); self.p.event(3, c.HATX, -1); self.adv(.4); self.rel(c.R2); self.p.event(3, c.HATX, 0)
        self.assertFalse(self.p.radio); self.assertEqual(self.named("key"), [])
    def test_layer_circle_closes_once(self):
        self.press(c.R2); self.press(c.CIRCLE); self.adv(2); self.rel(c.CIRCLE); self.press(c.CREATE); self.rel(c.CREATE); self.rel(c.R2)
        self.assertEqual(self.moves(), ["hl.dsp.window.close()"])
        self.assertEqual(self.named("key") + self.named("run"), [])
    def test_ps_tap_guide_hold_pause(self):
        self.press(c.PS); self.adv(.1); self.rel(c.PS); self.assertTrue(self.p.guide)
        self.press(c.CROSS); self.rel(c.CROSS)
        self.assertFalse(self.p.guide); self.assertEqual(self.named("key"), [])
        self.press(c.PS); self.adv(.9); self.rel(c.PS)
        self.assertTrue(self.p.paused); self.assertFalse(self.p.guide)
        self.press(c.PS); self.rel(c.PS); self.assertFalse(self.p.paused)
    def test_bands_remember_place(self):
        r = self.p.cfg["radio"]
        self.p.event(3, c.HATX, -1); self.adv(.4)
        self.press(c.R1); self.press(c.R2); self.rel(c.R2); self.adv(.5)
        self.assertEqual(self.named("play"), [("play", r[1]["stations"][0]["uri"], r[1]["shuffle"])])
        self.press(c.L2); self.rel(c.L2); self.adv(.5)
        self.assertEqual(self.named("play")[-1], ("play", r[0]["stations"][1]["uri"], True))
        self.p.event(3, c.HATX, 0); self.assertEqual(self.named("key") + self.named("run"), [])
    def test_square_and_layer_square(self):
        self.press(c.SQUARE); self.press(c.R2); self.press(c.SQUARE); self.rel(c.R2); self.press(c.L3)
        self.assertEqual([x for x in self.o.calls if "dictat" in x[0]], [("dictate",), ("dictate", {"send": True}), ("cancel_dictation",)])
        self.assertEqual(self.named("key"), [])
    def dictation(self, send, new_text=True, moved=False, cancel=False, output="clipboard", native=""):
        """Run a whole fake dictation; returns the key codes it pressed."""
        class Out(c.Output):
            def __init__(s):
                s.cfg = {**c.load_config(EXAMPLE), "dictate_output": output, "dictate": "true", "dictate_send": native, "dictate_cancel": "cancel"}
                s.session, s.send, s.keys, s.state, s.win, s.clip = None, False, [], "idle", "a", b"old"
                s.ran = []
            def voice(s): return s.state
            def clipboard(s): return s.clip
            def music(s, *a): return ""
            def window(s): return {"address": s.win}
            def locked(s): return False
            def toast(s, *a): pass
            def key(s, code, down): s.keys.append(code) if down else None
            def run(s, cmd):
                s.ran.append(cmd)
                if "cancel" in cmd: s.state = "idle"
                elif s.state == "idle": s.state = "hot"
                else: s.state = "busy"
        o = Out()
        real, c.time.sleep = c.time.sleep, lambda n: real(min(n, .002))
        try:
            o.dictate(send=send); wait = lambda f: [real(.002) for _ in range(500) if not f()]
            wait(lambda: o.state == "hot"); real(.02)
            o.cancel_dictation() if cancel else o.dictate()
            real(.02)
            if moved: o.win = "b"
            if new_text and not cancel: o.clip = b"new"
            o.state = "idle"; o.session.join(3); self.assertFalse(o.session.is_alive())
        finally:
            c.time.sleep = real
        self.ran = o.ran
        return o.keys
    def test_send_pastes_then_returns(self):
        self.assertEqual(self.dictation(True), [125, 47, 28])
        self.assertEqual(self.dictation(True, output="types"), [28])
    def test_tool_that_sends_for_itself(self):
        self.assertEqual(self.dictation(True, output="types", native="true --auto-submit"), [])
        self.assertEqual(self.ran, ["true --auto-submit"] * 2)
        self.dictation(False, output="types", native="true --auto-submit"); self.assertEqual(self.ran, ["true"] * 2)
    def test_missing_dictation_tool_says_so(self):
        o = c.Output.__new__(c.Output); o.cfg = {"dictate": "no-such-tool toggle"}; o.said = []
        o.toast = lambda icon, text: o.said.append(text)
        o.dictate(); self.assertIn("voxtype install", o.said[0])
    def test_send_refuses_when_unsure(self):
        self.assertEqual(self.dictation(False), [])
        self.assertEqual(self.dictation(True, new_text=False), [])
        self.assertEqual(self.dictation(True, moved=True), [])
        self.assertEqual(self.dictation(True, cancel=True), [])
    def test_paste(self):
        self.press(c.R3)
        self.assertEqual(self.named("key"), [("key", 125, 1), ("key", 47, 1), ("key", 47, 0), ("key", 125, 0)])
    def test_no_context_links(self):
        for b in self.p.cfg["radio"]:
            for s in b["stations"]: self.assertRegex(s["uri"], r"^spotify:(album|playlist):\w{22}$")

unittest.main()
