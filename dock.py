"""
Precise Pause - the toggle button that docks onto Revolution's window.

The button is a tiny borderless window *owned* by Revolution's window, so it
sits on top of Revolution, moves with it, disappears when Revolution is
minimised and never floats over Roblox.

  left-click       turn Precise Pause on/off (same as F7)
  drag             move it somewhere else on Revolution (remembered)
  right-click      menu: on/off, Settings, Set search area, icon help, Quit
"""
from __future__ import annotations

import time
from typing import Callable, Optional

import platform_io as pio

REV_EXE = "RevolutionMacro.exe"

ON_BG, OFF_BG, WARN_BG, PAUSE_BG = "#2ea043", "#3a3f47", "#9e6a03", "#1f6feb"


class Dock:
    def __init__(self, root, engine, settings, open_settings: Callable[[], None],
                 quit_app: Callable[[], None], quit_with_revolution: bool,
                 locate: Optional[Callable[[], Optional[int]]] = None,
                 open_area: Optional[Callable[[], None]] = None,
                 state_of: Optional[Callable[[int], Optional[tuple]]] = None):
        import tkinter as tk
        self.tk = tk
        self.root, self.engine, self.s = root, engine, settings
        self.open_settings, self.quit_app = open_settings, quit_app
        self.quit_with_revolution = quit_with_revolution
        self.locate = locate or (lambda: pio.find_app_window(REV_EXE))
        self.state_of = state_of or pio.window_state

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.withdraw()
        self.btn = tk.Label(self.win, font=("Segoe UI", 9, "bold"), fg="white",
                            padx=10, pady=4, cursor="hand2", bd=0)
        self.btn.pack()
        self.btn.bind("<ButtonPress-1>", self._press)
        self.btn.bind("<B1-Motion>", self._drag)
        self.btn.bind("<ButtonRelease-1>", self._release)
        self.btn.bind("<Button-3>", self._menu)

        self.menu = tk.Menu(self.win, tearoff=0)
        self.menu.add_command(label="Turn on / off", command=self.engine.toggle)
        self.menu.add_command(label="Settings…", command=self.open_settings)
        if open_area:
            self.menu.add_command(label="Set search area…", command=open_area)
        self.menu.add_command(label="Do I need to teach it the icon?", command=self._learn_help)
        self.menu.add_separator()
        self.menu.add_command(label="Quit Precise Pause", command=self.quit_app)

        self.rev_hwnd: Optional[int] = None
        self.owned_by: Optional[int] = None
        self.seen_rev = False
        self.missing_since: Optional[float] = None
        self._drag_start = None
        self._moved = False
        self.paint()
        self._tick()

    # ---- appearance ------------------------------------------------------- #
    def paint(self) -> None:
        e = self.engine
        if e.enabled and not e.watcher.ready:
            text, bg = f"🎯 Precise Pause: learn icon ({self.s.learn_hotkey.upper()})", WARN_BG
        elif e.enabled and not e.armed and not getattr(e, "paused", True) \
                and getattr(e, "quiet_until", 0) > time.time():
            left = int(e.quiet_until - time.time() + 0.99)
            text, bg = f"🎯 Precise Pause: quiet {left}s", ON_BG
        elif e.enabled and not e.armed:
            text, bg = "🎯 Precise Pause: pausing…", PAUSE_BG
        elif e.enabled:
            text, bg = f"🎯 Precise Pause: ON  ({self.s.toggle_hotkey.upper()})", ON_BG
        else:
            text, bg = f"🎯 Precise Pause: OFF  ({self.s.toggle_hotkey.upper()})", OFF_BG
        if (text, bg) == getattr(self, "_painted", None):
            return                                  # nothing changed: don't redraw
        self._painted = (text, bg)
        self.btn.configure(text=text, bg=bg)
        self.win.configure(bg=bg)

    # ---- mouse ------------------------------------------------------------ #
    def _press(self, ev):
        self._drag_start = (ev.x_root, ev.y_root, self.s.dock_dx, self.s.dock_dy)
        self._moved = False

    def _drag(self, ev):
        if not self._drag_start:
            return
        x0, y0, dx0, dy0 = self._drag_start
        if abs(ev.x_root - x0) + abs(ev.y_root - y0) > 4:
            self._moved = True
        if self._moved:
            self.s.dock_dx = dx0 + (ev.x_root - x0)
            self.s.dock_dy = dy0 + (ev.y_root - y0)
            self._place(force=True)

    def _release(self, _ev):
        if self._moved:
            self.s.save()
        else:
            self.engine.toggle()
        self._drag_start = None
        self._moved = False

    def _menu(self, ev):
        try:
            self.menu.tk_popup(ev.x_root, ev.y_root)
        finally:
            self.menu.grab_release()

    def _learn_help(self):
        from tkinter import messagebox
        messagebox.showinfo(
            "Do I need to teach it the icon?",
            "No. The Precision buff icon is built in.\n\n"
            f"If the buff is ever missed, press {self.s.area_hotkey.upper()} (or right-click > "
            "Set search area) and draw a box around your buff bar.\n\n"
            f"{self.s.learn_hotkey.upper()} (learn icon) is only used by the older advanced "
            "detector, which is off by default.")

    # ---- following Revolution -------------------------------------------- #
    def _place(self, force=False):
        st = self.state_of(self.rev_hwnd) if self.rev_hwnd else None
        if not st:
            return
        left, top, right, _bottom, _mini = st
        self.win.update_idletasks()
        w = self.win.winfo_reqwidth()
        # dock_dx is measured from Revolution's top-RIGHT corner
        x = right + int(self.s.dock_dx) - w
        y = top + int(self.s.dock_dy)
        x = max(left, min(x, right - w))
        self.win.geometry(f"+{x}+{y}")

    def _tick(self):
        try:
            self.paint()
            hwnd = self.rev_hwnd
            st = self.state_of(hwnd) if hwnd else None
            if st is None:
                hwnd = self.locate()
                st = self.state_of(hwnd) if hwnd else None
                self.rev_hwnd = hwnd
            if st is None:
                self.win.withdraw()
                if self.seen_rev and self.quit_with_revolution:
                    self.missing_since = self.missing_since or time.time()
                    if time.time() - self.missing_since > 3.0:
                        self.quit_app()       # Revolution was closed -> close with it
                        return
            else:
                self.seen_rev = True
                self.missing_since = None
                if st[4]:                      # minimised
                    self.win.withdraw()
                else:
                    if self.win.state() == "withdrawn":
                        self.win.deiconify()
                    if self.owned_by != self.rev_hwnd:
                        try:
                            pio.set_owner(int(self.win.wm_frame(), 16), self.rev_hwnd)
                            self.owned_by = self.rev_hwnd
                        except Exception:
                            pass
                    if not self._moved and st[:4] != getattr(self, "_placed_for", None):
                        self._place()             # only when Revolution moved / resized
                        self._placed_for = st[:4]
        except Exception:
            pass
        self.root.after(150, self._tick)
