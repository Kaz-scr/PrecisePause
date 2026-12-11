"""
Precise Pause - press Revolution's own Pause / Start buttons, cleanly.

While the macro runs, Revolution ignores *simulated* key presses (so its own
keys never trigger its hotkeys), so Precise Pause presses the buttons in
Revolution's window instead.  Three ways, cleanest first:

  1. "click"  - post a mouse click straight to the button's window.  No real
                mouse movement, no focus change, Revolution stays behind Roblox.
  2. "invoke" - Windows UI Automation (what screen readers use).  This works,
                but Revolution's web-based window jumps to the front, so focus
                is handed straight back to Roblox afterwards.
  3. the hotkey (F2/F1), done by the caller if both fail.

Which one works is learned on the first pause (by checking that the button
changed, e.g. Pause -> Resume) and remembered.

Lightweight: the buttons are looked up ONCE with a single UI Automation query
(instead of walking Revolution's whole window, which caused a lag spike) and
remembered.  Everything runs on one background thread so the screen watcher
never waits for it.
"""
from __future__ import annotations

import queue
import re
import threading
import time
from typing import Callable, List, Optional

import platform_io as pio

PAUSE_RE = re.compile(r"\bpause\b", re.I)
START_RE = re.compile(r"\b(start|resume|unpause|play|continue)\b", re.I)
RESUME_RE = re.compile(r"\b(resume|unpause|continue)\b", re.I)
AVOID_RE = re.compile(r"\b(stop|settings|hotkey|key|bind|shortcut)\b", re.I)


class RevolutionButtons:
    def __init__(self, find_hwnd: Callable[[], Optional[int]], log: Callable[[str], None],
                 method: str = "", save_method: Optional[Callable[[str], None]] = None,
                 game_hwnd: Optional[Callable[[], Optional[int]]] = None):
        self.find_hwnd = find_hwnd
        self.log = log
        self.method = method if method in ("click", "invoke") else ""   # learned
        self.save_method = save_method or (lambda m: None)
        self.game_hwnd = game_hwnd or (lambda: None)
        self.q: "queue.Queue" = queue.Queue()
        self.available = False
        self._buttons: List[dict] = []      # [{name, el, cx, cy, w}]
        self._found_at = 0.0
        self._win_rect = None
        self._kind: dict = {}               # 'pause'/'start' -> remembered button
        self._last_press = 0.0
        self._logged = False
        threading.Thread(target=self._worker, daemon=True, name="rev-buttons").start()

    # ---- called from any thread ------------------------------------------ #
    def press(self, kind: str, fallback: Callable[[], None]) -> bool:
        """Queue a press of Revolution's 'pause' or 'start' button and return
        at once.  `fallback` (the hotkey) runs if no button could be pressed.
        Returns False if button pressing isn't possible at all."""
        if not self.available:
            return False
        self.q.put((kind, fallback))
        return True

    def warm_up(self) -> None:
        self.q.put(("warm", None))

    # ---- worker ------------------------------------------------------------ #
    def _worker(self) -> None:
        try:
            import uiautomation as auto
        except Exception as e:                       # not installed / not Windows
            self.log(f"button pressing unavailable ({e}); using the hotkeys")
            return
        try:
            self._uia_init = auto.UIAutomationInitializerInThread()
        except Exception:
            pass
        self.auto = auto
        self.available = True
        while True:
            kind, fallback = self.q.get()
            try:
                if kind == "warm":
                    self._refresh()
                elif not self._press(kind):
                    if fallback:
                        fallback()
            except Exception as e:
                self.log(f"button press error: {e}")
                if fallback:
                    try:
                        fallback()
                    except Exception:
                        pass

    # ---- finding the buttons (one quick query, remembered) ---------------- #
    def _refresh(self) -> List[dict]:
        hwnd = self.find_hwnd()
        if not hwnd:
            self._buttons = []
            return []
        auto = self.auto
        t0 = time.perf_counter()
        out: List[dict] = []
        try:
            win = auto.ControlFromHandle(hwnd)
            ia = auto._AutomationClient.instance().IUIAutomation
            cond = ia.CreateOrCondition(
                ia.CreatePropertyCondition(auto.PropertyId.ControlTypeProperty, auto.ControlType.ButtonControl),
                ia.CreatePropertyCondition(auto.PropertyId.ControlTypeProperty, auto.ControlType.HyperlinkControl))
            arr = win.Element.FindAll(auto.TreeScope.Descendants, cond)   # ONE cross-process call
            for i in range(arr.Length if arr else 0):
                el = arr.GetElement(i)
                try:
                    name = (el.CurrentName or "").strip()
                    r = el.CurrentBoundingRectangle
                    out.append({"name": name, "el": el,
                                "cx": (r.left + r.right) // 2, "cy": (r.top + r.bottom) // 2,
                                "w": r.right - r.left})
                except Exception:
                    continue
        except Exception as e:
            self.log(f"couldn't list Revolution's buttons ({e})")
        self._buttons = out
        self._found_at = time.time()
        st = pio.window_state(hwnd)
        self._win_rect = st[:4] if st else None
        for k in ("pause", "start"):          # remember each button where it is
            b = self._pick(k)
            if b is not None and st:
                b = dict(b, rx=b["cx"] - st[0], ry=b["cy"] - st[1])
                self._kind[k] = b
        if not self._logged:
            self._logged = True
            names = [b["name"] for b in out if b["name"]]
            self.log(f"Revolution buttons ({(time.perf_counter() - t0) * 1000:.0f} ms): " +
                     (", ".join(names[:60]) if names else "(none - its window may not expose them, "
                      "or it runs as administrator)"))
        return out

    def _pick(self, kind: str) -> Optional[dict]:
        best, rank = None, 9
        for b in self._buttons:
            n = b["name"]
            if not n or AVOID_RE.search(n):
                continue
            if kind == "pause" and PAUSE_RE.search(n) and not RESUME_RE.search(n):
                r = 0
            elif kind == "start" and START_RE.search(n):
                r = 0 if RESUME_RE.search(n) else 1
            else:
                continue
            if r < rank:
                best, rank = b, r
        return best

    @staticmethod
    def _current_name(b: Optional[dict]) -> str:
        try:
            return (b["el"].CurrentName or "").strip() if b else ""
        except Exception:
            return ""

    @staticmethod
    def _still_there(b: dict) -> bool:
        """Quick check (one call) that the remembered button still exists and
        is still a Pause/Start/Resume button."""
        try:
            n = (b["el"].CurrentName or "").strip()
        except Exception:
            return False
        return bool(n) and not AVOID_RE.search(n) and bool(PAUSE_RE.search(n) or START_RE.search(n))

    def _names(self) -> List[str]:
        """Current button names (re-read live; cheap)."""
        out = []
        for b in self._buttons:
            try:
                out.append((b["el"].CurrentName or "").strip())
            except Exception:
                out.append("?")
        return out

    def _changed(self, before: List[str], wait: float = 0.35) -> bool:
        end = time.time() + wait
        while time.time() < end:
            time.sleep(0.05)
            now = self._names()
            if now != before:
                return True
            # the buttons may have been re-created (e.g. Pause replaced by Resume)
            if "?" in now:
                return True
        fresh = [b["name"] for b in self._refresh()]
        return fresh != before

    # ---- pressing ----------------------------------------------------------- #
    def _press(self, kind: str) -> bool:
        self._last_press = time.time()
        hwnd = self.find_hwnd()
        st = pio.window_state(hwnd) if hwnd else None
        b = self._kind.get(kind)
        if kind == "start":
            # Revolution's Pause button is a toggle: once it reads Resume /
            # Start / Play, pressing that SAME button unpauses - so use it
            # rather than a separate Start button.
            t = self._kind.get("pause")
            tn = self._current_name(t) if t is not None else ""
            if tn and START_RE.search(tn) and not AVOID_RE.search(tn) and not PAUSE_RE.search(tn):
                b = dict(t, name=tn)
        resized = bool(st and self._win_rect and
                       (st[2] - st[0], st[3] - st[1]) != (self._win_rect[2] - self._win_rect[0],
                                                          self._win_rect[3] - self._win_rect[1]))
        if b is not None and not resized and not self._still_there(b):
            b = None              # Revolution's page changed: don't click blindly
        if b is None or resized:
            # only when nothing is remembered yet (or the layout changed): look now
            self._refresh()
            b = self._kind.get(kind)
        if b is None:
            return False
        if st:                                 # Revolution may have been moved
            b = dict(b, cx=st[0] + b["rx"], cy=st[1] + b["ry"])
        before = self._names()
        label = self._current_name(b) or b["name"]
        minimized = bool(st and st[4])     # a minimised window can't be clicked

        if self.method in ("", "click") and not minimized:
            if pio.post_click(hwnd, b["cx"], b["cy"]):
                if self.method == "click":
                    self.log(f"clicked Revolution's '{label}' button (in the background)")
                    return True
                if self._changed(before):
                    self.method = "click"
                    self.save_method("click")
                    self.log(f"clicked Revolution's '{label}' button in the background - it worked, "
                             "using that from now on (no window pop-up)")
                    return True
                self.log("a background click didn't reach Revolution's button; trying UI Automation")

        ok = self._invoke_quietly(b)
        if ok:
            if self.method == "":
                if self._changed(before):
                    self.method = "invoke"
                    self.save_method("invoke")
                    self.log("using UI Automation for Revolution's buttons (focus is handed back to Roblox)")
            self.log(f"pressed Revolution's '{label}' button")
        return ok

    def _invoke_quietly(self, b: dict) -> bool:
        """UI Automation press; then give focus straight back to the game if
        Revolution's window grabbed it."""
        prev = pio.foreground()
        ok = False
        try:
            ctrl = self.auto.Control.CreateControlFromElement(b["el"])
        except Exception:
            return False
        try:
            ctrl.GetInvokePattern().Invoke()
            ok = True
        except Exception:
            try:
                ctrl.GetLegacyIAccessiblePattern().DoDefaultAction()
                ok = True
            except Exception:
                ok = False
        if ok:
            threading.Thread(target=self._guard_focus, args=(prev,), daemon=True).start()
        return ok

    def _guard_focus(self, prev: int) -> None:
        """For ~0.8 s: if Revolution comes to the front, put the game back."""
        game = self.game_hwnd() or prev
        if not game:
            return
        rev = self.find_hwnd()
        end = time.time() + 0.8
        while time.time() < end:
            fg = pio.foreground()
            if fg and fg != game and (pio.root_of(fg) == rev or pio.exe_name_of(fg) == "revolutionmacro.exe"):
                pio.give_focus_back(game)
                self.log("Revolution's window jumped to the front - gave focus back to Roblox")
                return
            time.sleep(0.02)
