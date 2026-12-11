"""
Precise Pause - an add-on for Revolution Macro (Bee Swarm Simulator, red hive).

When Revolution walks over all 3 Precise Bee targets ("target success") you get
the Precision buff.  Precise Pause sees that instantly, presses Revolution's
Pause button so you stand still while the Precise shot converts your pollen,
waits a couple of seconds, then presses the same button again to carry on.

Toggle it with F7.  Nothing to teach: the Precision buff icon is built in.
If detection ever struggles, press F10 and draw a box around the buff bar.
"""
from __future__ import annotations

import base64
import json
import logging
import queue
import sys
import threading
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import platform_io as pio  # noqa: E402
from debuglog import DebugLog  # noqa: E402
from detector import MarkWatcher, learn_icon, looks_faded  # noqa: E402
from simple_detector import SimpleWatcher  # noqa: E402
from revolution_buttons import RevolutionButtons  # noqa: E402

VERSION = "3.8.0"
CONFIG_PATH = HERE / "precise_pause_settings.json"
ICON_PATH = HERE / "precise_mark_icon.png"          # your own (F8) copy, if any
DEFAULT_ICON_PATH = HERE / "default_icon.png"       # built in, from a real screenshot
LOG_PATH = HERE / "precise_pause.log"
SNAP_DIR = HERE / "snapshots"
DEBUG_DIR = HERE / "debug"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()],
)
log = logging.getLogger("precise_pause")


def _new_mss():
    import mss
    factory = getattr(mss, "MSS", None) or mss.mss   # mss>=10 renamed the class
    return factory()


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
@dataclass
class Settings:
    enabled_on_launch: bool = True      # remembers your last on/off choice
    revolution_exe: str = ""            # full path to RevolutionMacro.exe
    dock_dx: int = -170                 # dock button position, from Revolution's top-right corner
    dock_dy: int = 6
    shortcut_made: bool = False
    toggle_hotkey: str = "f7"           # turn Precise Pause on/off
    learn_hotkey: str = "f8"            # hover the Precision buff, press to learn it
    record_hotkey: str = "f9"           # record a 10 s annotated debug clip
    area_hotkey: str = "f10"            # set the search area (rectangle) yourself
    search_area: Optional[list] = None  # [x, y, w, h] inside the Roblox window; None = automatic
    debug_log: bool = True              # save a before/after picture + log line for every pause
    pause_hotkey: str = "f2"            # Revolution: Settings > Macro > Hotkeys > Pause Macro
    start_hotkey: str = "f1"            # Revolution: Start Macro (also resumes)
    stand_seconds: float = 2.0          # how long to stay paused after a success
    quiet_seconds: float = 7.0          # after a pause, ignore buff changes this long (0 = off)
    pause_min_backpack: int = 30        # only pause if the backpack is at least this % full (0 = always)
    micro_key: str = ""                 # hotbar key of your Micro-Converters ("" = don't use them)
    micro_at: int = 100                 # use a Micro-Converter when the backpack reaches this %
    backpack_bar: Optional[list] = None       # [x, y, w, h] set by you (None = found automatically)
    backpack_bar_win: Optional[list] = None   # game window size when you set it
    trigger_on_appear: bool = True      # first success (mark appears)
    trigger_on_refresh: bool = True     # later successes (mark stacks x2, x3 / timer refills)
    match_strictness: int = 80          # % template match needed to "see" the icon
    refill_sensitivity: int = 5        # % of the icon (in rows) that must turn solid again at once
    beep_on_trigger: bool = True
    always_on_top: bool = True
    scan_fps: int = 144                 # max checks per second (identical frames are skipped)
    band_height_pct: int = 28           # top part of the Roblox window to scan
    icon_row: Optional[int] = None      # learned y of the buff row (pixels from window top)
    icon_phase: Optional[int] = None    # learned x offset of the buff slot grid
    icon_size: Optional[int] = None     # learned buff icon size (px) ...
    icon_size_h: Optional[int] = None   # ... for this game-window height
    settings_version: int = 5
    detector_mode: str = "simple"       # "simple" (purple-pixel jump) or "advanced"
    pause_method: str = "auto"          # "auto" = press Revolution's button, else hotkey; "keys"; "button"
    button_method: str = ""             # learned: "click" (background click) or "invoke" (UI Automation)
    search_area_win: Optional[list] = None  # game-window [w, h] when the rectangle was set

    @classmethod
    def load(cls) -> "Settings":
        s = cls()
        if CONFIG_PATH.exists():
            try:
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                names = {f.name for f in fields(cls)}
                for k, v in data.items():
                    if k in names:
                        setattr(s, k, v)
                if int(data.get("settings_version", 1)) < 4:
                    # v3 detector: new sensitivity scale, re-learn the buff row
                    s.refill_sensitivity = cls.refill_sensitivity
                    s.icon_row = None
                    s.icon_phase = None
                    s.icon_size = s.icon_size_h = None
                    s.settings_version = 4
                if int(data.get("settings_version", 1)) < 5:
                    # v3.5: faster checking (cheap now that only your rectangle is read)
                    s.scan_fps = max(int(s.scan_fps or 0), cls.scan_fps)
                    s.settings_version = 5
            except Exception as e:
                log.warning("Could not read settings (%s); using defaults", e)
        return s

    def save(self) -> None:
        CONFIG_PATH.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


def _read_png(path: Path) -> Optional[np.ndarray]:
    if not path.exists():
        return None
    bgr = cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)
    return None if bgr is None else bgr[:, :, ::-1].copy()


def load_icon() -> Optional[np.ndarray]:
    """Your learned icon if you made one with F8, otherwise the built-in one."""
    return _read_png(ICON_PATH) if ICON_PATH.exists() else _read_png(DEFAULT_ICON_PATH)


def save_icon(rgb: np.ndarray) -> None:
    ok, buf = cv2.imencode(".png", np.ascontiguousarray(rgb[:, :, ::-1]))
    if ok:
        buf.tofile(str(ICON_PATH))


# --------------------------------------------------------------------------- #
# Engine (background thread)
# --------------------------------------------------------------------------- #
class Engine:
    def __init__(self, settings: Settings, ui_q: "queue.Queue"):
        self.s = settings
        self.ui_q = ui_q
        self.enabled = settings.enabled_on_launch
        self.armed = True
        self.count = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._resume_timer: Optional[threading.Timer] = None
        self._ignore_keys_until = 0.0
        self._rearm_timer: Optional[threading.Timer] = None
        self.paused = False               # we paused Revolution and haven't resumed yet
        # backpack (Pollen bar) reading, ~30 times a second
        self.backpack: Optional[float] = None     # 0.0-1.0, None = can't see the bar
        self._bp_rect = None              # bar in window coords
        self._bp_for = None               # window size it was found for
        self._bp_t = 0.0
        self._bp_ui_t = 0.0
        self._bp_bad = 0
        self._bp_search_t = 0.0
        self._bp_noted = None
        self._micro_armed = True
        self._micro_used_at = 0.0
        self._micro_retry = False
        self.quiet_until = 0.0            # time.time() until which buff changes are ignored
        self._snapshot_req = False
        self.suspended = False
        self.icon = load_icon()
        self.watcher = self._new_watcher()
        self.debug = DebugLog(DEBUG_DIR, enabled=settings.debug_log)
        self.revbtn = RevolutionButtons(lambda: pio.cached_app_window("RevolutionMacro.exe"), self._note,
                                        method=settings.button_method,
                                        save_method=self._save_button_method,
                                        game_hwnd=getattr(pio, "_roblox_hwnd_cached", lambda: None))
        threading.Timer(4.0, self._startup_checks).start()
        from collections import deque as _dq
        self._prev = _dq(maxlen=4)   # last few (strip, box) frames, for "before" pictures
        self._was_present = False
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _new_watcher(self) -> MarkWatcher:
        w = self._make_watcher()
        a = self._area()
        if a:
            w.set_area(a[1], a[1] + a[3])
        return w

    def _size_hint(self):
        """BSS scales buff icons with the game window's height (38 px at ~1008)."""
        rect = pio.get_roblox_rect()
        if rect is None:
            return self.s.icon_size
        h = rect[3]
        if self.s.icon_size and self.s.icon_size_h == h:
            return self.s.icon_size                     # learned for exactly this window size
        return max(20, int(round(38 * h / 1008)))

    def _make_watcher(self):
        if self.s.detector_mode != "advanced":
            return SimpleWatcher(jump_frac=max(0.04, self.s.refill_sensitivity * 2 / 100.0),
                                 trigger_appear=self.s.trigger_on_appear,
                                 trigger_refresh=self.s.trigger_on_refresh)
        return MarkWatcher(self.icon, match=self.s.match_strictness / 100.0,
                           jump=self.s.refill_sensitivity / 100.0,
                           trigger_appear=self.s.trigger_on_appear,
                           trigger_refresh=self.s.trigger_on_refresh,
                           trigger_stack=self.s.trigger_on_refresh,
                           row=self.s.icon_row, phase=self.s.icon_phase,
                           size_hint=self._size_hint())

    def apply_settings(self) -> None:
        with self._lock:
            self.watcher = self._new_watcher()

    def _scaled_user_area(self):
        """Your rectangle, scaled if the game window changed size since you set
        it (Revolution may resize Roblox when the macro starts)."""
        a = self.s.search_area
        if not (a and len(a) == 4 and a[2] > 0 and a[3] > 0):
            return None
        x, y, w, h = [int(v) for v in a]
        ws = self.s.search_area_win
        rect = pio.get_roblox_rect()
        if ws and rect and len(ws) == 2 and (rect[2], rect[3]) != (ws[0], ws[1]) and ws[0] > 0 and ws[1] > 0:
            fx, fy = rect[2] / ws[0], rect[3] / ws[1]
            f = fy                      # BSS scales its UI with the window height
            x, y, w, h = int(round(x * f)), int(round(y * f)), int(round(w * fx)), int(round(h * f))
            if getattr(self, "_last_scale_note", None) != (rect[2], rect[3]):
                self._last_scale_note = (rect[2], rect[3])
                self.debug.text(f"game window is now {rect[2]}x{rect[3]} (rectangle was set at "
                                f"{ws[0]}x{ws[1]}) -> rectangle scaled to {[x, y, w, h]}")
        return [x, y, w, h]

    def _area(self):
        """The area to look at.  Simple mode: exactly your rectangle.  Advanced:
        grown by one icon so any icon it touches is seen whole."""
        ua = self._scaled_user_area()
        if ua and self.s.detector_mode != "advanced":
            return ua
        a = self.s.search_area
        if a and len(a) == 4 and a[2] > 0 and a[3] > 0:
            x, y, w, h = [int(v) for v in a]
            pad = int(self.s.icon_size or 40) + 4
            x0, y0 = max(0, x - pad), max(0, y - pad)
            return [x0, y0, (x + w + pad) - x0, (y + h + pad) - y0]
        return None

    def _user_area(self):
        a = self.s.search_area
        return [int(v) for v in a] if (a and len(a) == 4) else None

    def set_area(self, area) -> None:
        """Save the user's search rectangle (None = automatic) and start fresh."""
        self.s.search_area = list(area) if area else None
        rect = pio.get_roblox_rect()
        self.s.search_area_win = [rect[2], rect[3]] if (area and rect) else None
        self.s.icon_row = self.s.icon_phase = None        # re-learn inside the new area
        self.s.save()
        self.apply_settings()
        self.debug.text(f"search area set to {self.s.search_area or 'automatic'}")
        log.info("Search area: %s", self.s.search_area or "automatic")

    def suspend(self, on: bool) -> None:
        """Stop looking while the area picker covers the game."""
        self.suspended = on
        if not on:
            with self._lock:
                self.watcher.reset()

    def _mask(self, img_rgb, y_off: int):
        """Black out everything outside the user's search area."""
        a = self._area()
        if not a:
            return img_rgb
        ax, ay, aw, ah = a
        out = np.zeros_like(img_rgb)
        r0, r1 = max(0, ay - y_off), min(img_rgb.shape[0], ay + ah - y_off)
        c0, c1 = max(0, ax), min(img_rgb.shape[1], ax + aw)
        if r1 > r0 and c1 > c0:
            out[r0:r1, c0:c1] = img_rgb[r0:r1, c0:c1]
        return out

    def set_icon(self, rgb: np.ndarray, row: Optional[int]) -> None:
        self.icon = rgb
        self.s.icon_row = row
        self.s.save()
        save_icon(rgb)
        self.apply_settings()

    def status(self, **kw) -> None:
        self.ui_q.put(kw)

    # -- on/off ------------------------------------------------------------- #
    def set_enabled(self, on: bool) -> None:
        self._cancel_resume()
        self._cancel_rearm()
        with self._lock:
            self.enabled = on
            self.armed = True
            self.paused = False
            self.quiet_until = 0.0
            self.watcher.reset()
        log.info("Precise Pause %s", "ON" if on else "OFF")
        self.s.enabled_on_launch = on
        try:
            self.s.save()
        except Exception:
            pass
        self.status(enabled=on, armed=True)

    def toggle(self) -> None:
        self.set_enabled(not self.enabled)

    def _rearm(self, why: str) -> None:
        self._rearm_timer = None
        with self._lock:
            if not self.enabled:
                return
            self.armed = True
            self.watcher.rebaseline()     # keep tracking; what's on screen now is the new normal
        log.info("Re-armed (%s)", why)
        self.status(armed=True)

    def on_start_key(self) -> None:
        """You pressed Revolution's Start key yourself (e.g. stand time = 0)."""
        if time.time() < self._ignore_keys_until or self.armed:
            return
        self._cancel_resume()
        self.paused = False
        self._schedule_rearm("you resumed")

    # -- keys --------------------------------------------------------------- #
    def press(self, combo: str, label: str) -> bool:
        try:
            self._ignore_keys_until = time.time() + 0.5
            pio.send_combo(combo)
            log.info("Pressed %s (%s)", label, combo.upper())
            return True
        except Exception as e:
            log.error("Could not press %s '%s': %s", label, combo, e)
            self.status(error=f"Could not press {combo}: {e}")
            return False

    def _note(self, msg: str) -> None:
        log.info(msg)
        self.debug.text(msg)

    def _startup_checks(self) -> None:
        """Log things that decide whether pausing can work."""
        hwnd = pio.find_app_window("RevolutionMacro.exe")
        me = pio.is_admin()
        if not hwnd:
            self._note(f"Revolution window not found yet (Precise Pause admin={me})")
            return
        rev = pio.window_elevated(hwnd)
        self._note(f"Precise Pause runs as admin: {me};  Revolution runs as admin: "
                   f"{'unknown (probably yes)' if rev is None else rev}")
        if (rev is None or rev) and not me:
            self._note("WARNING: Revolution seems to run as administrator but Precise Pause doesn't - "
                       "Windows then blocks Precise Pause's keys/buttons from reaching Revolution.")
            self.status(error="Revolution runs as admin - start Precise Pause as admin too "
                              "(right-click the shortcut > Run as administrator).")
        self.revbtn.warm_up()

    def _save_button_method(self, m: str) -> None:
        self.s.button_method = m
        try:
            self.s.save()
        except Exception:
            pass

    def act(self, kind: str) -> bool:
        """Pause ('pause') or resume ('start') Revolution: its own button first
        (on a background thread, so the screen watcher never waits), the
        hotkey if that's not possible."""
        m = self.s.pause_method
        combo = self.s.pause_hotkey if kind == "pause" else self.s.start_hotkey
        label = "Pause" if kind == "pause" else "Start/resume"
        if m in ("auto", "button"):
            if m == "auto":
                fallback = lambda: self.press(combo, label)      # noqa: E731
            else:
                fallback = lambda: self._note(f"couldn't press Revolution's {kind} button")  # noqa: E731
            if self.revbtn.press(kind, fallback):
                return True
            if m == "button":
                self._note(f"couldn't press Revolution's {kind} button")
                return False
        return self.press(combo, label)

    def test_pause(self) -> None:
        def run():
            self.act("pause")
            time.sleep(2.0)
            self.act("start")
        threading.Thread(target=run, daemon=True).start()

    def _schedule_rearm(self, why: str) -> None:
        """Watch again 0.3 s after resuming - or, if the quiet period after the
        pause is longer, when that ends (buff changes until then are ignored)."""
        self._cancel_rearm()
        delay = max(0.3, self.quiet_until - time.time())
        if delay > 0.31:
            log.info("Quiet period: ignoring buff changes for %.1f s", delay)
            why = f"{why}; quiet period over"
        t = threading.Timer(delay, lambda: self._rearm(why))
        t.daemon = True
        self._rearm_timer = t
        t.start()

    def _cancel_rearm(self) -> None:
        if self._rearm_timer:
            self._rearm_timer.cancel()
            self._rearm_timer = None

    def _cancel_resume(self) -> None:
        if self._resume_timer:
            self._resume_timer.cancel()
            self._resume_timer = None

    def _resume(self) -> None:
        self._resume_timer = None
        if not self.enabled:
            return
        self.act("start")
        self.paused = False
        left = self.quiet_until - time.time()
        if left > 0.3:
            self.status(info=f"Resumed after {self.s.stand_seconds:g}s pause - "
                             f"ignoring buff changes for {left:.0f} more s")
        else:
            self.status(info=f"Resumed after {self.s.stand_seconds:g}s pause")
        self._schedule_rearm("resumed")

    def _trigger(self, ev, t_cap: float = 0.0) -> float:
        with self._lock:
            if not self.armed:
                return 0.0
            self.armed = False
            self.paused = True
            self.quiet_until = time.time() + max(0.0, float(self.s.quiet_seconds or 0))
        latency = (time.perf_counter() - t_cap) * 1000 if t_cap else 0.0
        self.act("pause")                                 # first: pause as fast as possible
        self.count += 1
        stamp = f"{datetime.now():%H:%M:%S}  {ev.describe()}"
        log.info("TARGET SUCCESS: %s (match %.2f, %.1f ms after capture)", ev.describe(), ev.score, latency)
        if self.s.beep_on_trigger:
            pio.beep()
        self.status(triggered=stamp, count=self.count, armed=False)
        if self.s.stand_seconds > 0:
            self._resume_timer = threading.Timer(self.s.stand_seconds, self._resume)
            self._resume_timer.daemon = True
            self._resume_timer.start()
        return latency

    def _after_update(self, frame_rgb, events, seen, armed: bool, t_cap: float, bgr=None) -> None:
        """Pause if needed, then hand everything to the debug logger."""
        w_ = self.watcher
        if events and armed and not self._backpack_allows(events[0]):
            armed = False                            # skipped: backpack not full enough
            events = []
        if events and armed:
            lat = self._trigger(events[0], t_cap)
        if bgr is None:
            bgr = np.ascontiguousarray(frame_rgb[:, :, ::-1])
        if seen.present != self._was_present:
            self._was_present = seen.present
            self.debug.text("TRACKING the Precision buff at x=%s y=%s" % (w_.dbg.get("x"), w_.dbg.get("y"))
                            if seen.present else "lost the Precision buff (expired or hidden)")
        if events:
            info = dict(w_.dbg)
            if self.backpack is not None:
                info["backpack"] = f"{self.backpack:.0%}"
            if armed:
                info["latency_ms"] = round(lat, 1)
                # a change is confirmed on its 2nd frame, so show the frame from
                # just BEFORE it started (3 frames back)
                before, bbox = self._prev[0] if self._prev else (None, None)
                info["before_box"] = bbox
                self.debug.event(events[0].kind, before, bgr, seen.box, info, getattr(w_, "pitch", 38))
            elif self.paused:
                self.debug.text(f"seen while already paused: {events[0].kind}  {info}")
            else:
                self.debug.text(f"ignored (quiet period after a pause): {events[0].kind}  {info}")
        self.debug.clip_frame(bgr, seen.box, dict(w_.dbg), getattr(w_, "pitch", 38))
        self._prev.append((bgr, seen.box))
        # remember where the buff row / slot grid is, so next launch is fast from frame 1
        if w_.row is not None and w_.size_locked and (
                w_.row != self.s.icon_row or w_.phase != self.s.icon_phase or w_.size != self.s.icon_size):
            self.s.icon_row, self.s.icon_phase, self.s.icon_size = w_.row, w_.phase, w_.size
            rect = pio.get_roblox_rect()
            self.s.icon_size_h = rect[3] if rect else None
            try:
                self.s.save()
                self.debug.text(f"learned: buff icon {w_.size}px, row y={w_.row}, slot grid x-offset={w_.phase}")
            except Exception:
                pass

    def start_clip(self) -> None:
        d = self.debug.start_clip(10.0)
        log.info("Recording a 10 s debug clip to %s", d)
        self.status(info=f"Recording 10 s debug clip -> debug\\{d.name}")

    def request_snapshot(self) -> None:
        self._snapshot_req = True

    # -- main loop ---------------------------------------------------------- #
    def _run(self) -> None:
        sct = _new_mss()   # created in-thread: mss handles are per-thread
        last_ui = 0.0
        while not self._stop.is_set():
            t0 = time.time()
            try:
                if self._tick(sct, t0 - last_ui > 0.25):
                    last_ui = t0
            except Exception as e:
                log.exception("scan error: %s", e)
                self.status(error=str(e))
                time.sleep(1.0)
            time.sleep(max(0.0, 1.0 / max(1, self.s.scan_fps) - (time.time() - t0)))

    def grab_band(self, sct):
        self._bgr = None
        rect = pio.get_roblox_rect()
        if rect is None:
            return None, None, 1.0
        left, top, w, h = rect
        if getattr(self, "_last_win", None) != (w, h):
            self.debug.text(f"game window size: {w}x{h}")
            log.info("Game window size: %dx%d", w, h)
            self._last_win = (w, h)
        a = self._area()
        if a and self.s.detector_mode != "advanced":
            # simple mode: capture ONLY your rectangle (fast: a few KB per frame)
            x0 = max(0, min(a[0], w - 1))
            y0 = max(0, min(a[1], h - 1))
            cw = max(1, min(a[2], w - x0))
            band_h = max(1, min(a[3], h - y0))
            shot = sct.grab({"left": left + x0, "top": top + y0, "width": cw, "height": band_h})
            self._band_y0 = y0
            # one fast C conversion to the BGR the detector and logger use
            bgr = cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)
            self._bgr = bgr
            return bgr[:, :, ::-1], shot, (shot.width / float(cw) if cw else 1.0)
        if a:                                   # just the rows of your search area
            y0 = max(0, min(a[1], h - 1))
            band_h = max(1, min(a[3], h - y0))
        elif self.s.detector_mode != "advanced":
            # no rectangle: just the strip where the buff bar is, LEFT half only
            y0, band_h = int(h * 0.06), max(30, int(h * 0.05))   # measured: bar at 0.066h-0.104h
            cw = max(1, w // 2)
            shot = sct.grab({"left": left, "top": top + y0, "width": cw, "height": band_h})
            self._band_y0 = y0
            bgr = cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)
            self._bgr = bgr
            return bgr[:, :, ::-1], shot, (shot.width / float(cw) if cw else 1.0)
        else:
            y0, band_h = 0, max(100, int(h * self.s.band_height_pct / 100))
        shot = sct.grab({"left": left, "top": top + y0, "width": w, "height": band_h})
        band = np.asarray(shot)[:, :, :3][:, :, ::-1]          # BGRA -> RGB
        self._band_y0 = y0
        return self._mask(band, y0), shot, (shot.width / float(w) if w else 1.0)

    # -- backpack ---------------------------------------------------------- #
    def _bar_rect(self, sct, rect):
        """Where the Pollen bar is (window coords): yours if you set it, else
        found automatically (again whenever the game window changes size)."""
        W, H = rect[2], rect[3]
        mine = self.s.backpack_bar
        if mine and len(mine) == 4 and mine[2] > 0 and mine[3] > 0:
            x, y, w, h = [int(v) for v in mine]
            ws = self.s.backpack_bar_win
            if ws and len(ws) == 2 and ws[0] > 0 and ws[1] > 0 and (W, H) != tuple(ws):
                f = H / ws[1]                     # the UI scales with the height, centred
                cx = (x + w / 2 - ws[0] / 2) * f + W / 2
                w, h, y = int(round(w * f)), int(round(h * f)), int(round(y * f))
                x = int(round(cx - w / 2))
            return (x, y, w, h)
        if self._bp_rect is not None and self._bp_for == (W, H) and self._bp_bad < 30:
            return self._bp_rect
        now = time.time()
        if now - self._bp_search_t < 2.0:        # look again at most every 2 s
            return None
        self._bp_search_t = now
        import backpack as BP
        top_h = max(20, int(H * 0.12))
        shot = sct.grab({"left": rect[0], "top": rect[1], "width": W, "height": top_h})
        top = cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR)
        r = BP.locate(top, W, H)
        self._bp_rect, self._bp_for, self._bp_bad = r, (W, H), 0
        if r is not None and self._bp_noted != r:
            self._bp_noted = r
            self._note(f"found the backpack (Pollen) bar at {list(r)}")
        elif r is None and self._bp_noted != "missing":
            self._bp_noted = "missing"
            self._note("can't find the backpack (Pollen) bar yet - backpack % unknown "
                       "(pauses aren't held back until it's found)")
        return r

    def _read_backpack(self, sct, force: bool = False) -> None:
        """~30 times a second: how full the backpack is, and use a Micro-
        Converter when it gets full (if you set its key)."""
        now = time.perf_counter()
        if not force and now - self._bp_t < 1 / 30:
            return
        self._bp_t = now
        if self.s.pause_min_backpack <= 0 and not self.s.micro_key.strip():
            self.backpack = None                 # nothing uses it: don't spend the time
            return
        rect = pio.get_roblox_rect()
        if rect is None:
            self.backpack = None
            return
        br = self._bar_rect(sct, rect)
        if br is None:
            self.backpack = None
            return
        import backpack as BP
        x, y, w, h = br
        x, y = max(0, x), max(0, y)
        w, h = max(1, min(w, rect[2] - x)), max(1, min(h, rect[3] - y))
        shot = sct.grab({"left": rect[0] + x, "top": rect[1] + y, "width": w, "height": h})
        v = BP.read(cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2BGR))
        if v is None:
            self._bp_bad += 1                     # covered by a menu, or the bar moved
        else:
            self._bp_bad = 0
        self.backpack = v
        if now - self._bp_ui_t > 0.25:
            self._bp_ui_t = now
            self.status(backpack=v)
        if v is not None:
            self._micro_check(v)

    def _micro_check(self, v: float) -> None:
        key = (self.s.micro_key or "").strip()
        if not key or not self.enabled:
            return
        at = max(0.05, min(1.0, self.s.micro_at / 100.0))
        now = time.time()
        if not self._micro_armed:
            if v < at - 0.15:                     # it was emptied: ready for next time
                self._micro_armed = True
            elif self._micro_retry and v >= at and now - self._micro_used_at > 4.0:
                self._micro_retry = False         # didn't empty: try the key once more
                self._use_micro(key, v, again=True)
            return
        if v >= at:
            self._use_micro(key, v)

    def _use_micro(self, key: str, v: float, again: bool = False) -> None:
        game = pio._roblox_hwnd_cached() if hasattr(pio, "_roblox_hwnd_cached") else None
        fg = pio.foreground()
        if game and fg and pio.root_of(fg) != pio.root_of(game):
            return                                # Roblox isn't in front: the key would go elsewhere
        try:
            pio.parse_combo(key)
        except Exception as e:
            self._note(f"Micro-Converter key '{key}' isn't a key I can press: {e}")
            self._micro_armed = False
            return

        def press():                              # off the screen-watching thread
            try:
                pio.send_combo(key, hold_ms=40)
            except Exception as e:
                self._note(f"couldn't press the Micro-Converter key '{key}': {e}")
        threading.Thread(target=press, daemon=True).start()
        if not again:
            self._micro_armed = False
            self._micro_retry = True
        self._micro_used_at = time.time()
        msg = f"backpack {v:.0%}: pressed Micro-Converter key {key.upper()}" + (" (again)" if again else "")
        log.info(msg)
        self.debug.text(msg)
        self.status(info=msg)

    def _backpack_allows(self, ev) -> bool:
        """Only pause when the backpack is full enough to be worth it."""
        need = self.s.pause_min_backpack
        if need <= 0:
            return True
        v = self.backpack
        if v is not None and v * 100 < need and getattr(self, "_sct", None) is not None:
            try:                                  # about to skip: make sure with a fresh look
                self._read_backpack(self._sct, force=True)
                v = self.backpack
            except Exception:
                pass
        if v is None:
            return True                           # can't see it: don't hold back
        if v * 100 >= need:
            return True
        msg = f"skipped {ev.kind}: backpack {v:.0%} < {need}%"
        log.info(msg)
        self.debug.text(msg)
        return False

    def _tick(self, sct, ui_due: bool) -> bool:
        if self.suspended:
            time.sleep(0.1)
            return ui_due
        if not self.enabled and not self._snapshot_req:
            if ui_due:
                self.status(roblox=None)
            time.sleep(0.15)
            return ui_due
        self._sct = sct
        try:
            self._read_backpack(sct)
        except Exception as e:                       # never let this stop the buff watcher
            if self._bp_noted != "error":
                self._bp_noted = "error"
                self._note(f"backpack reading error: {e}")

        # Fast path, advanced detector only (the simple detector never sets a
        # buff row): once the row is known, grab only a thin strip around it.
        w_ = self.watcher
        self._n_full = getattr(self, "_n_full", 0) + 1
        if (self.enabled and not self._snapshot_req and w_.ready and w_.row is not None
                and self._n_full < 30):
            rect = pio.get_roblox_rect()
            if rect is None:
                if ui_due:
                    self.status(roblox=False)
                time.sleep(0.4)
                return ui_due
            left, top, w, _h = rect
            th = w_.tpl.shape[0]
            y_off = max(0, w_.row - 14)
            shot = sct.grab({"left": left, "top": top + y_off, "width": w, "height": th + 28})
            t_cap = time.perf_counter()
            strip = self._mask(np.asarray(shot)[:, :, :3][:, :, ::-1], y_off)
            with self._lock:
                events, seen = w_.update(strip, y_offset=y_off)
                armed = self.armed
            if not seen.present and w_.absent_run > 60:
                self._n_full = 30          # gone for a while: re-check the whole band
            self._after_update(strip, events, seen, armed, t_cap)
            if ui_due:
                self.status(roblox=True, ready=True, present=seen.present, fresh=seen.fresh)
            return ui_due

        band, shot, _ = self.grab_band(sct)
        t_cap = time.perf_counter()
        if band is None:
            if ui_due:
                self.status(roblox=False)
            time.sleep(0.4)
            return ui_due
        # we check faster than the game draws: skip a frame the game hasn't
        # changed yet (costs ~nothing; the next new frame is seen within ~7 ms)
        bgr = self._bgr                          # set when only your rectangle was captured
        cur = bgr if bgr is not None else band
        last = getattr(self, "_last_band", None)
        if not self._snapshot_req and last is not None and last.shape == cur.shape:
            same = (cv2.norm(last, cur, cv2.NORM_INF) == 0) if bgr is not None else np.array_equal(last, cur)
            if same:
                return ui_due
        self._last_band = cur if bgr is not None else np.array(cur)   # bgr is a fresh array already

        if self._snapshot_req:
            self._snapshot_req = False
            import mss.tools
            SNAP_DIR.mkdir(exist_ok=True)
            p = SNAP_DIR / f"buffbar_{datetime.now():%Y%m%d_%H%M%S}.png"
            mss.tools.to_png(shot.rgb, shot.size, output=str(p))
            log.info("Saved snapshot %s", p)
            self.status(info=f"Snapshot saved: snapshots\\{p.name}")
        if not self.enabled:
            return ui_due

        with self._lock:
            if bgr is not None and isinstance(self.watcher, SimpleWatcher):
                events, seen = self.watcher.update(band, y_offset=self._band_y0, full=True, bgr=bgr)
            else:
                events, seen = self.watcher.update(band, y_offset=self._band_y0, full=True)
            armed = self.armed
        self._n_full = 0
        if ui_due:
            self.status(roblox=True, ready=self.watcher.ready,
                        present=seen.present, fresh=seen.fresh,
                        px=self.watcher.dbg.get("purple_px"), need=self.watcher.dbg.get("need"))
        self._after_update(band, events, seen, armed, t_cap, bgr=bgr)
        return ui_due

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._cancel_resume()


# --------------------------------------------------------------------------- #
# Learning the Precision buff icon (F8)
# --------------------------------------------------------------------------- #
def learn_under_mouse(engine: Engine) -> str:
    from pynput.mouse import Controller
    mx, my = Controller().position
    rect = pio.get_roblox_rect()
    P = 72  # capture box around the pointer
    with _new_mss() as sct:
        shot = sct.grab({"left": int(mx - P // 2), "top": int(my - P // 2), "width": P, "height": P})
    patch = np.asarray(shot)[:, :, :3][:, :, ::-1]
    scale = shot.width / float(P)
    icon, (x0, y0) = learn_icon(np.ascontiguousarray(patch), scale)
    row = None
    if rect is not None:
        icon_top_screen = (my - P // 2) + y0 / scale
        row = int(round((icon_top_screen - rect[1]) * scale))
        if row < 0:
            row = None
    engine.set_icon(icon, row)
    log.info("Learned Precision buff icon %dx%d (buff row y=%s)", icon.shape[1], icon.shape[0], row)
    if looks_faded(icon):
        return ("Learned, but the icon looked partly faded. For best results press "
                f"{engine.s.learn_hotkey.upper()} again right after a fresh target success.")
    return "Precision buff icon learned ✓"


# --------------------------------------------------------------------------- #
# Hotkeys
# --------------------------------------------------------------------------- #
class Hotkeys:
    def __init__(self, engine: Engine, settings: Settings, on_learn):
        self.engine, self.s, self.on_learn = engine, settings, on_learn
        self.listener = None

    def start(self) -> None:
        from pynput import keyboard
        self.stop()
        mapping = {}
        try:
            mapping[pio.to_pynput(self.s.toggle_hotkey)] = self.engine.toggle
            mapping[pio.to_pynput(self.s.learn_hotkey)] = self.on_learn
            mapping[pio.to_pynput(self.s.record_hotkey)] = self.engine.start_clip
            mapping[pio.to_pynput(self.s.area_hotkey)] = lambda: self.engine.ui_q.put({"open_area": True})
            mapping[pio.to_pynput(self.s.start_hotkey)] = self.engine.on_start_key
        except ValueError as e:
            log.error("Bad hotkey setting: %s", e)
        self.listener = keyboard.GlobalHotKeys(mapping)
        self.listener.daemon = True
        self.listener.start()

    def stop(self) -> None:
        if self.listener:
            self.listener.stop()
            self.listener = None


# --------------------------------------------------------------------------- #
# GUI
# --------------------------------------------------------------------------- #
def run_gui(with_revolution: bool = False) -> None:
    import tkinter as tk
    from tkinter import messagebox, ttk

    s = Settings.load()
    ui_q: "queue.Queue" = queue.Queue()
    engine = Engine(s, ui_q)

    root = tk.Tk()
    root.title(f"Precise Pause {VERSION} — Revolution add-on")
    root.resizable(False, False)
    root.attributes("-topmost", bool(s.always_on_top))
    if with_revolution:
        root.withdraw()          # settings window opens from the dock button

    BG, FG, ON, OFF, MUTED, WARN = "#1e1f24", "#e8e8ea", "#3fb950", "#6e7681", "#9aa0a6", "#d29922"
    root.configure(bg=BG)
    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass
    for w in ("TFrame", "TLabelframe"):
        style.configure(w, background=BG)
    style.configure("TLabelframe.Label", background=BG, foreground=FG)
    style.configure("TLabel", background=BG, foreground=FG)
    style.configure("Muted.TLabel", background=BG, foreground=MUTED)
    style.configure("Warn.TLabel", background=BG, foreground=WARN)
    style.configure("TCheckbutton", background=BG, foreground=FG)
    style.map("TCheckbutton", background=[("active", BG)])

    pad = {"padx": 8, "pady": 3}
    main = ttk.Frame(root, padding=10)
    main.grid(sticky="nsew")

    toggle_btn = tk.Button(main, font=("Segoe UI", 14, "bold"), width=28, height=2, relief="flat",
                           fg="white", cursor="hand2", command=lambda: engine.toggle())
    toggle_btn.grid(row=0, column=0, columnspan=2, pady=(0, 8))

    # --- learned icon ------------------------------------------------------ #
    icon_row = ttk.Frame(main)
    icon_row.grid(row=1, column=0, columnspan=2, sticky="w", **pad)
    icon_img = tk.Label(icon_row, bg=BG)
    icon_img.pack(side="left")
    icon_txt = ttk.Label(icon_row, wraplength=330)
    icon_txt.pack(side="left", padx=8)
    photo_ref = {}

    def show_icon():
        if engine.icon is None:
            icon_img.configure(image="", text="?", fg=WARN, font=("Segoe UI", 20, "bold"), width=3)
            icon_txt.configure(style="Warn.TLabel", text=(
                "The built-in Precision buff icon (default_icon.png) is missing - "
                "please reinstall Precise Pause."))
            return
        ok, buf = cv2.imencode(".png", np.ascontiguousarray(engine.icon[:, :, ::-1]))
        ph = tk.PhotoImage(data=base64.b64encode(buf.tobytes()).decode()).zoom(2)
        photo_ref["p"] = ph
        icon_img.configure(image=ph, text="", width=0)
        src = "your own copy (F8)" if ICON_PATH.exists() else "built-in"
        icon_txt.configure(style="TLabel", text=(
            f"Watching for this buff ({src}) - nothing to teach. If it's ever missed, press "
            f"{s.area_hotkey.upper()} and draw a box around your buff bar."))
    show_icon()

    status_var, live_var = tk.StringVar(), tk.StringVar()
    last_var, count_var = tk.StringVar(value="No target successes yet"), tk.StringVar(value="0")
    ttk.Label(main, textvariable=status_var).grid(row=2, column=0, columnspan=2, sticky="w", **pad)
    ttk.Label(main, textvariable=live_var, style="Muted.TLabel").grid(row=3, column=0, columnspan=2, sticky="w", **pad)
    cr = ttk.Frame(main)
    cr.grid(row=4, column=0, columnspan=2, sticky="w", **pad)
    ttk.Label(cr, text="Pauses this session:").pack(side="left")
    ttk.Label(cr, textvariable=count_var, font=("Segoe UI", 10, "bold")).pack(side="left", padx=4)
    bp_var = tk.StringVar(value="")
    ttk.Label(cr, textvariable=bp_var, style="Muted.TLabel").pack(side="left", padx=(14, 0))
    ttk.Label(main, textvariable=last_var, style="Muted.TLabel", wraplength=400).grid(row=5, column=0, columnspan=2, sticky="w", **pad)

    # --- settings ---------------------------------------------------------- #
    box = ttk.LabelFrame(main, text=" Settings ", padding=8)
    box.grid(row=6, column=0, columnspan=2, sticky="we", pady=(8, 0))
    v = {
        "toggle_hotkey": tk.StringVar(value=s.toggle_hotkey),
        "learn_hotkey": tk.StringVar(value=s.learn_hotkey),
        "record_hotkey": tk.StringVar(value=s.record_hotkey),
        "area_hotkey": tk.StringVar(value=s.area_hotkey),
        "debug_log": tk.BooleanVar(value=s.debug_log),
        "pause_hotkey": tk.StringVar(value=s.pause_hotkey),
        "start_hotkey": tk.StringVar(value=s.start_hotkey),
        "stand_seconds": tk.DoubleVar(value=s.stand_seconds),
        "quiet_seconds": tk.DoubleVar(value=s.quiet_seconds),
        "pause_min_backpack": tk.DoubleVar(value=s.pause_min_backpack),
        "micro_key": tk.StringVar(value=s.micro_key),
        "micro_at": tk.DoubleVar(value=s.micro_at),
        "trigger_on_appear": tk.BooleanVar(value=s.trigger_on_appear),
        "trigger_on_refresh": tk.BooleanVar(value=s.trigger_on_refresh),
        "match_strictness": tk.IntVar(value=s.match_strictness),
        "refill_sensitivity": tk.IntVar(value=s.refill_sensitivity),
        "beep_on_trigger": tk.BooleanVar(value=s.beep_on_trigger),
        "always_on_top": tk.BooleanVar(value=s.always_on_top),
    }
    r = 0

    def row_entry(label, key, hint="", width=8, spin=False, hi=60, step=0.5):
        nonlocal r
        ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", pady=2)
        if spin:
            w = ttk.Spinbox(box, from_=0, to=hi, increment=step, textvariable=v[key], width=width)
        else:
            w = ttk.Entry(box, textvariable=v[key], width=width)
        w.grid(row=r, column=1, sticky="w", pady=2)
        if hint:
            ttk.Label(box, text=hint, style="Muted.TLabel").grid(row=r, column=2, sticky="w", padx=6)
        r += 1

    row_entry("Pause for", "stand_seconds", "seconds, then resume (0 = stay paused)", spin=True)
    row_entry("Then ignore changes for", "quiet_seconds",
              "seconds after each pause (stacks/renewals don't pause; 0 = off)", spin=True, hi=300, step=1)
    row_entry("Only pause if backpack is", "pause_min_backpack", "% full or more (0 = always pause)",
              spin=True, hi=100, step=5)
    row_entry("Micro-Converter key", "micro_key", "its hotbar key, e.g. 3 (blank = don't use)")
    row_entry("Use a Micro-Converter at", "micro_at", "% backpack (once per fill)", spin=True, hi=100, step=5)

    bar_row = ttk.Frame(box)
    bar_row.grid(row=r, column=0, columnspan=3, sticky="w", pady=(2, 2))

    def open_bar_picker():
        if hk_holder.get("picker_open"):
            return
        rect = pio.get_roblox_rect()
        if rect is None:
            messagebox.showinfo("Precise Pause", "Open Bee Swarm Simulator first - the backpack bar "
                                                 "is marked on top of the game window.")
            return
        from area_picker import AreaPicker
        cur = engine._bp_rect if s.backpack_bar is None else tuple(s.backpack_bar)
        sug = (int(rect[2] * 0.53), int(rect[3] * 0.035), int(rect[3] * 0.22), int(rect[3] * 0.03))

        def done(area, saved):
            hk_holder["picker_open"] = False
            engine.suspend(False)
            if saved:
                s.backpack_bar = list(area) if area else None
                s.backpack_bar_win = [rect[2], rect[3]] if area else None
                engine._bp_rect, engine._bp_search_t = None, 0.0
                try:
                    s.save()
                except Exception:
                    pass
                last_var.set("Backpack bar saved." if area else "Backpack bar: found automatically.")
            else:
                last_var.set("Backpack bar unchanged.")

        hk_holder["picker_open"] = True
        engine.suspend(True)
        AreaPicker(root, rect, cur, sug, done)

    def auto_bar():
        s.backpack_bar = None
        s.backpack_bar_win = None
        engine._bp_rect, engine._bp_search_t, engine._bp_noted = None, 0.0, None
        try:
            s.save()
        except Exception:
            pass
        last_var.set("Looking for the backpack bar automatically…")

    ttk.Button(bar_row, text="Mark backpack bar…", command=open_bar_picker).pack(side="left")
    ttk.Button(bar_row, text="Find it automatically", command=auto_bar).pack(side="left", padx=(6, 0))
    ttk.Label(bar_row, text="(the Pollen bar, top-middle; normally found by itself)",
              style="Muted.TLabel").pack(side="left", padx=6)
    r += 1
    row_entry("Revolution Pause key", "pause_hotkey", "must match Revolution")
    row_entry("Revolution Start key", "start_hotkey", "used to resume")
    row_entry("On/off hotkey", "toggle_hotkey")
    row_entry("Learn-icon hotkey", "learn_hotkey", "only for the advanced detector (not needed)")
    row_entry("Debug-clip hotkey", "record_hotkey", "records the buff bar for 10 s")
    row_entry("Search-area hotkey", "area_hotkey", "opens the search-area rectangle")

    # --- search area ------------------------------------------------------- #
    ttk.Label(box, text="Search area").grid(row=r, column=0, sticky="w", pady=(6, 2))
    area_row = ttk.Frame(box)
    area_row.grid(row=r, column=1, columnspan=2, sticky="w", pady=(6, 2))
    area_lbl = ttk.Label(area_row, style="Muted.TLabel")
    area_lbl.pack(side="left")

    def show_area():
        a = engine._user_area()
        area_lbl.configure(text=(f"your rectangle: x {a[0]}, y {a[1]},  {a[2]} x {a[3]} px   " if a
                                 else "automatic (top of the game window)   "))
    show_area()

    def open_area():
        if hk_holder.get("picker_open"):
            return
        rect = pio.get_roblox_rect()
        if rect is None:
            messagebox.showinfo("Precise Pause", "Open Bee Swarm Simulator first - the search area "
                                                 "is drawn on top of the game window.")
            return
        from area_picker import AreaPicker
        th = engine.watcher.tpl.shape[0] if engine.watcher.ready else 38
        cur = engine._scaled_user_area()
        if s.icon_row is not None:
            sug = (0, max(0, s.icon_row - 15), min(rect[2], 760), th + 30)
        else:
            sug = (0, 40, min(rect[2], 760), 110)

        def done(area, saved):
            hk_holder["picker_open"] = False
            engine.suspend(False)
            if saved:
                engine.set_area(area)
                show_area()
                last_var.set("Search area saved." if area else "Search area: automatic.")
            else:
                last_var.set("Search area unchanged.")

        hk_holder["picker_open"] = True
        engine.suspend(True)
        AreaPicker(root, rect, cur, sug, done)

    ttk.Button(area_row, text=f"Set search area… ({s.area_hotkey.upper()})", command=open_area).pack(side="left")
    r += 1

    ttk.Label(box, text="Pause on").grid(row=r, column=0, sticky="nw", pady=(6, 2))
    tf = ttk.Frame(box)
    tf.grid(row=r, column=1, columnspan=2, sticky="w", pady=(6, 2))
    ttk.Checkbutton(tf, text="first success (Precision buff appears)", variable=v["trigger_on_appear"]).pack(anchor="w")
    ttk.Checkbutton(tf, text="every later success (buff stacks / timer renews)", variable=v["trigger_on_refresh"]).pack(anchor="w")
    r += 1

    def slider(label, key, lo, hi, hint):
        nonlocal r
        ttk.Label(box, text=label).grid(row=r, column=0, sticky="w", pady=2)
        f = ttk.Frame(box)
        f.grid(row=r, column=1, columnspan=2, sticky="w")
        lbl = ttk.Label(f, width=5)
        def upd(_=None):
            v[key].set(int(float(v[key].get())))
            lbl.configure(text=f"{v[key].get()}%")
        ttk.Scale(f, from_=lo, to=hi, variable=v[key], orient="horizontal", length=150, command=upd).pack(side="left")
        lbl.pack(side="left", padx=6)
        ttk.Label(f, text=hint, style="Muted.TLabel").pack(side="left")
        upd()
        r += 1

    slider("Icon match", "match_strictness", 60, 95, "lower if the buff isn't seen")
    slider("Refill sensitivity", "refill_sensitivity", 1, 20, "lower = catches smaller refills")

    misc = ttk.Frame(box)
    misc.grid(row=r, column=0, columnspan=3, sticky="w", pady=(6, 0))
    ttk.Checkbutton(misc, text="Beep", variable=v["beep_on_trigger"]).pack(side="left", padx=(0, 8))
    ttk.Checkbutton(misc, text="Always on top", variable=v["always_on_top"]).pack(side="left", padx=(0, 8))
    ttk.Checkbutton(misc, text="Save a picture of every pause (debug)", variable=v["debug_log"]).pack(side="left")

    # --- buttons ----------------------------------------------------------- #
    btns = ttk.Frame(main)
    btns.grid(row=7, column=0, columnspan=2, sticky="we", pady=(10, 0))
    hk_holder = {}

    def save_settings():
        try:
            for k in ("toggle_hotkey", "learn_hotkey", "record_hotkey", "area_hotkey", "pause_hotkey", "start_hotkey"):
                val = v[k].get().strip().lower()
                pio.parse_combo(val)
                setattr(s, k, val)
            keys = [s.toggle_hotkey, s.learn_hotkey, s.record_hotkey, s.area_hotkey, s.pause_hotkey, s.start_hotkey]
            if len(set(keys)) != len(keys):
                raise ValueError("Each hotkey must be different.")
            mk = v["micro_key"].get().strip().lower()
            if mk:
                pio.parse_combo(mk)
                if mk in keys:
                    raise ValueError("The Micro-Converter key must differ from the other hotkeys.")
            s.micro_key = mk
            s.pause_min_backpack = int(max(0, min(100, float(v["pause_min_backpack"].get()))))
            s.micro_at = int(max(5, min(100, float(v["micro_at"].get()))))
            s.stand_seconds = max(0.0, float(v["stand_seconds"].get()))
            s.quiet_seconds = max(0.0, float(v["quiet_seconds"].get()))
            s.trigger_on_appear = v["trigger_on_appear"].get()
            s.trigger_on_refresh = v["trigger_on_refresh"].get()
            s.match_strictness = int(float(v["match_strictness"].get()))
            s.refill_sensitivity = int(float(v["refill_sensitivity"].get()))
            s.beep_on_trigger = v["beep_on_trigger"].get()
            s.always_on_top = v["always_on_top"].get()
            s.debug_log = v["debug_log"].get()
            engine.debug.enabled = s.debug_log
        except (ValueError, tk.TclError) as e:
            messagebox.showerror("Precise Pause", f"Check your settings:\n{e}")
            return
        s.save()
        engine.apply_settings()
        root.attributes("-topmost", bool(s.always_on_top))
        hk_holder["hk"].start()
        paint_toggle()
        show_icon()
        last_var.set("Settings saved.")

    def on_learn():
        try:
            msg = learn_under_mouse(engine)
        except Exception as e:
            log.exception("learn failed")
            msg = f"Couldn't learn the icon: {e}"
        ui_q.put({"info": msg, "icon": True})

    ttk.Button(btns, text="Save settings", command=save_settings).pack(side="left")
    ttk.Button(btns, text="Test pause + resume", command=engine.test_pause).pack(side="left", padx=6)
    ttk.Button(btns, text="Save buff-bar snapshot", command=engine.request_snapshot).pack(side="left")
    btns2 = ttk.Frame(main)
    btns2.grid(row=8, column=0, columnspan=2, sticky="we", pady=(6, 0))

    def open_debug():
        DEBUG_DIR.mkdir(exist_ok=True)
        try:
            import os
            os.startfile(str(DEBUG_DIR))           # Windows: opens the folder
        except Exception:
            last_var.set(f"Debug folder: {DEBUG_DIR}")

    ttk.Button(btns2, text=f"Record 10 s debug clip ({s.record_hotkey.upper()})",
               command=engine.start_clip).pack(side="left")
    ttk.Button(btns2, text="Open debug folder", command=open_debug).pack(side="left", padx=6)

    hk = Hotkeys(engine, s, on_learn)
    hk_holder["hk"] = hk

    def paint_toggle():
        k = s.toggle_hotkey.upper()
        if engine.enabled:
            toggle_btn.configure(text=f"Precise Pause: ON   ({k})", bg=ON, activebackground=ON)
        else:
            toggle_btn.configure(text=f"Precise Pause: OFF   ({k})", bg=OFF, activebackground=OFF)

    state = {"armed": True}

    def poll():
        try:
            while True:
                m = ui_q.get_nowait()
                if "enabled" in m:
                    paint_toggle()
                if "armed" in m:
                    state["armed"] = m["armed"]
                if "roblox" in m:
                    if not engine.enabled or m["roblox"] is None:
                        live_var.set("")
                    elif m["roblox"] is False:
                        live_var.set("Roblox window not found — open Bee Swarm Simulator.")
                    elif not m.get("ready"):
                        live_var.set("Waiting for you to teach the Precision buff icon (see above).")
                    elif m.get("px") is not None:
                        live_var.set(f"Precision purple in your area: {m['px']} px   "
                                     f"(a jump of {m.get('need', 0)}+ px = pause)")
                    elif m.get("present"):
                        live_var.set(f"Precision buff on screen — timer about {m.get('fresh', 0):.0%}")
                    else:
                        live_var.set("Precision buff not active")
                if "triggered" in m:
                    last_var.set("Last pause: " + m["triggered"])
                    count_var.set(str(m.get("count", 0)))
                if "info" in m:
                    last_var.set(m["info"])
                if "backpack" in m:
                    b = m["backpack"]
                    bp_var.set("Backpack: " + ("?" if b is None else f"{b:.0%}"))
                if "open_area" in m:
                    open_area()
                if "icon" in m:
                    show_icon()
                if "error" in m:
                    last_var.set("⚠ " + m["error"])
        except queue.Empty:
            pass
        if not engine.enabled:
            txt = "Off — Revolution runs normally."
        elif state["armed"]:
            txt = "Watching for Precise target success…"
        elif not engine.paused and engine.quiet_until > time.time():
            txt = (f"Running — ignoring buff changes for "
                   f"{max(0, engine.quiet_until - time.time()):.0f} s (quiet period)…")
        elif s.stand_seconds > 0:
            txt = f"Paused — resuming in {s.stand_seconds:g}s…"
        else:
            txt = f"Paused — press {s.start_hotkey.upper()} to resume Revolution."
        if status_var.get() != txt:          # only redraw when it changes
            status_var.set(txt)
        root.after(120, poll)

    def quit_app():
        engine.stop()
        hk.stop()
        log.info("Precise Pause closed")
        root.destroy()

    def open_settings():
        root.deiconify()
        root.lift()
        root.focus_force()

    if with_revolution:
        root.protocol("WM_DELETE_WINDOW", root.withdraw)   # closing settings just hides it
        from dock import Dock
        dock = Dock(root, engine, s, open_settings, quit_app, quit_with_revolution=True,
                    open_area=open_area)
        hk_holder["dock"] = dock
        if engine.icon is None or not s.revolution_exe:
            root.after(1500, open_settings)    # first run: show the one-time setup
    else:
        root.protocol("WM_DELETE_WINDOW", quit_app)

    paint_toggle()
    engine.start()
    hk.start()
    log.info("Precise Pause %s started (%s)", VERSION, sys.platform)
    poll()
    root.mainloop()


# --------------------------------------------------------------------------- #
# Starting together with Revolution
# --------------------------------------------------------------------------- #
REV_EXE = "RevolutionMacro.exe"
SHORTCUT_NAME = "Revolution Macro + Precise Pause.lnk"
_LOCK = None


def single_instance() -> bool:
    """Only one Precise Pause at a time (a second launch just exits)."""
    import socket
    global _LOCK
    _LOCK = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _LOCK.bind(("127.0.0.1", 47653))
        return True
    except OSError:
        return False


def find_revolution(s: Settings) -> Optional[Path]:
    if s.revolution_exe and Path(s.revolution_exe).is_file():
        return Path(s.revolution_exe)
    if pio.IS_WIN:      # already running? take the path from the process
        hwnd = pio.find_app_window(REV_EXE)
        if hwnd:
            try:
                p = Path(pio._exe_of(hwnd))
                if p.is_file():
                    return p
            except Exception:
                pass
    home = Path.home()
    for c in (HERE.parent / REV_EXE, HERE / REV_EXE, Path("C:/RevolutionMacro") / REV_EXE,
              Path(pio.desktop_dir()) / REV_EXE, home / "Desktop" / REV_EXE,
              home / "Downloads" / REV_EXE):
        if c.is_file():
            return c
    return None


def ask_for_revolution() -> Optional[Path]:
    import tkinter as tk
    from tkinter import filedialog, messagebox
    r = tk.Tk()
    r.withdraw()
    messagebox.showinfo("Precise Pause",
                        "Where is Revolution? Pick your RevolutionMacro.exe "
                        "(you only need to do this once).")
    f = filedialog.askopenfilename(title="Find RevolutionMacro.exe",
                                   filetypes=[("Revolution Macro", "RevolutionMacro.exe"),
                                              ("Programs", "*.exe")])
    r.destroy()
    return Path(f) if f else None


def ensure_shortcut(s: Settings, rev: Optional[Path]) -> Optional[str]:
    if not pio.IS_WIN:
        return None
    lnk = Path(pio.desktop_dir()) / SHORTCUT_NAME
    if lnk.exists() and s.shortcut_made:
        return None
    pyw = Path(sys.executable)
    if pyw.name.lower() == "python.exe" and (pyw.parent / "pythonw.exe").exists():
        pyw = pyw.parent / "pythonw.exe"
    ok = pio.make_shortcut(str(lnk), str(pyw), f'"{HERE / "precise_pause.py"}" --with-revolution',
                           str(HERE), str(rev) if rev else str(pyw))
    if ok:
        s.shortcut_made = True
        s.save()
        log.info("Created desktop shortcut %s", lnk)
        return str(lnk)
    log.warning("Could not create the desktop shortcut")
    return None


def launch_with_revolution() -> None:
    if not pio.IS_WIN:                     # docking is Windows-only
        run_gui(with_revolution=False)
        return
    s = Settings.load()
    rev = find_revolution(s)
    if rev is None and pio.IS_WIN:
        rev = ask_for_revolution()
    if rev is not None and str(rev) != s.revolution_exe:
        s.revolution_exe = str(rev)
        s.save()

    first_shortcut = ensure_shortcut(s, rev)

    if not single_instance():
        # Precise Pause is already running; just make sure Revolution is open
        if rev is not None and pio.IS_WIN and not pio.app_running(REV_EXE):
            import subprocess
            subprocess.Popen([str(rev)], cwd=str(rev.parent))
        return

    if rev is not None and pio.IS_WIN and not pio.app_running(REV_EXE):
        import subprocess
        log.info("Starting Revolution: %s", rev)
        subprocess.Popen([str(rev)], cwd=str(rev.parent))

    if first_shortcut:
        import tkinter as tk
        from tkinter import messagebox
        r = tk.Tk()
        r.withdraw()
        messagebox.showinfo("Precise Pause",
                            "Added \"Revolution Macro + Precise Pause\" to your Desktop.\n\n"
                            "From now on open Revolution with that shortcut. Precise Pause "
                            "appears as a small 🎯 button on the Revolution window:\n"
                            "  • click it to turn it on/off (or press F7)\n"
                            "  • drag it to move it\n"
                            "  • right-click it for settings\n"
                            "It closes by itself when you close Revolution.")
        r.destroy()

    run_gui(with_revolution=True)


if __name__ == "__main__":
    if "--settings-window" in sys.argv:
        run_gui(with_revolution=False)     # old-style standalone window
    else:
        launch_with_revolution()
