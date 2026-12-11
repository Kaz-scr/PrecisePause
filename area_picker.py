"""
Precise Pause - set the search area yourself.

Opens a see-through layer over the Roblox window with a rectangle you can:
  * drag from inside      -> move it
  * drag an edge          -> make it longer / taller (or shorter)
  * drag a corner         -> both at once
  * drag outside it       -> draw a new rectangle
  Enter / Save  = keep it      Esc / Cancel = no change
  R / Automatic = no rectangle (the add-on searches the top of the window itself)
The rectangle is stored relative to the Roblox window, so it stays put if the
window moves.
"""
from __future__ import annotations

from typing import Callable, Optional, Tuple

Area = Tuple[int, int, int, int]        # x, y, w, h inside the Roblox window
EDGE = 9                                # px around an edge that grabs it
MIN_W, MIN_H = 46, 46                   # big enough for one 38 px buff + margin


class AreaPicker:
    def __init__(self, root, window_rect: Tuple[int, int, int, int], current: Optional[Area],
                 suggested: Area, on_done: Callable[[Optional[Area], bool], None]):
        """window_rect: Roblox client (left, top, width, height) on screen.
        on_done(area, saved): area=None + saved=True means 'automatic'."""
        import tkinter as tk
        self.tk = tk
        self.on_done = on_done
        self.left, self.top, self.W, self.H = window_rect
        x, y, w, h = current or suggested
        self.r = [x, y, x + w, y + h]             # x0, y0, x1, y1 (window coords)
        self.mode = None
        self.start = None

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.geometry(f"{self.W}x{self.H}+{self.left}+{self.top}")
        self.win.attributes("-topmost", True)
        try:
            self.win.attributes("-alpha", 0.45)
        except tk.TclError:
            pass
        self.cv = tk.Canvas(self.win, width=self.W, height=self.H, bg="#000000",
                            highlightthickness=0, cursor="crosshair")
        self.cv.pack()
        self.cv.bind("<ButtonPress-1>", self._press)
        self.cv.bind("<B1-Motion>", self._drag)
        self.cv.bind("<ButtonRelease-1>", self._release)
        self.cv.bind("<Motion>", self._hover)
        self.win.bind("<Return>", lambda e: self._finish(True))
        self.win.bind("<KP_Enter>", lambda e: self._finish(True))
        self.win.bind("<Escape>", lambda e: self._finish(False))
        self.win.bind("<r>", lambda e: self._automatic())
        self.win.bind("<R>", lambda e: self._automatic())
        self._draw()
        self.win.after(50, self._focus)

    def _focus(self):
        try:
            self.win.lift()
            self.win.focus_force()
        except Exception:
            pass

    # ---- drawing --------------------------------------------------------- #
    def _draw(self):
        cv = self.cv
        cv.delete("all")
        x0, y0, x1, y1 = self.r
        # the area itself: bright, everything else stays dark
        # outline only, so you can still see your buff bar through it
        cv.create_rectangle(x0 - 1, y0 - 1, x1 + 1, y1 + 1, outline="#000000", width=5)
        cv.create_rectangle(x0, y0, x1, y1, outline="#ffd34d", width=3)
        for hx, hy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1),
                       ((x0 + x1) // 2, y0), ((x0 + x1) // 2, y1), (x0, (y0 + y1) // 2), (x1, (y0 + y1) // 2)):
            cv.create_rectangle(hx - 5, hy - 5, hx + 5, hy + 5, fill="#ffd34d", outline="#000000")
        size = f"{x1 - x0} x {y1 - y0} px"
        ty = y1 + 16 if y1 + 30 < self.H else y0 - 16
        cv.create_text(x0 + 6, ty, text=size, anchor="w", fill="#ffffff", font=("Segoe UI", 11, "bold"))

        # instructions + buttons, centred lower on the screen (away from the buff bar)
        cx, cy = self.W // 2, max(int(self.H * 0.45), y1 + 90)
        cy = min(cy, self.H - 120)
        cv.create_rectangle(cx - 390, cy - 58, cx + 390, cy + 70, fill="#000000", outline="#ffd34d")
        cv.create_text(cx, cy - 36, text="Precise Pause - search area", fill="#ffd34d",
                       font=("Segoe UI", 14, "bold"))
        cv.create_text(cx, cy - 8, fill="#ffffff", font=("Segoe UI", 11),
                       text="Drag inside to MOVE  -  drag an edge or corner to RESIZE  -  drag outside to draw a new one")
        cv.create_text(cx, cy + 14, fill="#cfcfcf", font=("Segoe UI", 10),
                       text="Put the yellow box over your buff bar (where the Precision buff shows up).")
        self.buttons = []
        for i, (label, fn, col) in enumerate((("Save  (Enter)", lambda: self._finish(True), "#2ea043"),
                                             ("Cancel  (Esc)", lambda: self._finish(False), "#6e7681"),
                                             ("Automatic  (R)", self._automatic, "#1f6feb"))):
            bx = cx - 225 + i * 150
            by = cy + 44
            cv.create_rectangle(bx, by - 15, bx + 140, by + 15, fill=col, outline="")
            cv.create_text(bx + 70, by, text=label, fill="#ffffff", font=("Segoe UI", 10, "bold"))
            self.buttons.append(((bx, by - 15, bx + 140, by + 15), fn))

    # ---- mouse ----------------------------------------------------------- #
    def _hit(self, x, y) -> Optional[str]:
        x0, y0, x1, y1 = self.r
        near_l, near_r = abs(x - x0) <= EDGE, abs(x - x1) <= EDGE
        near_t, near_b = abs(y - y0) <= EDGE, abs(y - y1) <= EDGE
        inside_x, inside_y = x0 - EDGE <= x <= x1 + EDGE, y0 - EDGE <= y <= y1 + EDGE
        edges = ""
        if near_t and inside_x:
            edges += "n"
        if near_b and inside_x:
            edges += "s"
        if near_l and inside_y:
            edges += "w"
        if near_r and inside_y:
            edges += "e"
        if edges:
            return edges
        if x0 < x < x1 and y0 < y < y1:
            return "move"
        return None

    def _hover(self, e):
        h = self._hit(e.x, e.y)
        cur = {"move": "fleur", "n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
               "w": "sb_h_double_arrow", "e": "sb_h_double_arrow",
               "nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw"}.get(h or "", "crosshair")
        try:
            self.cv.configure(cursor=cur)
        except self.tk.TclError:
            self.cv.configure(cursor="crosshair")

    def _press(self, e):
        for (bx0, by0, bx1, by1), fn in self.buttons:
            if bx0 <= e.x <= bx1 and by0 <= e.y <= by1:
                fn()
                return
        self.mode = self._hit(e.x, e.y) or "new"
        self.start = (e.x, e.y, list(self.r))
        if self.mode == "new":
            self.r = [e.x, e.y, e.x, e.y]

    def _drag(self, e):
        if not self.mode or not self.start:
            return
        sx, sy, r0 = self.start
        dx, dy = e.x - sx, e.y - sy
        x0, y0, x1, y1 = r0
        if self.mode == "move":
            w, h = x1 - x0, y1 - y0
            nx0 = min(max(0, x0 + dx), self.W - w)
            ny0 = min(max(0, y0 + dy), self.H - h)
            self.r = [nx0, ny0, nx0 + w, ny0 + h]
        elif self.mode == "new":
            self.r = [min(sx, e.x), min(sy, e.y), max(sx, e.x), max(sy, e.y)]
        else:
            if "w" in self.mode:
                x0 = min(x0 + dx, x1 - MIN_W)
            if "e" in self.mode:
                x1 = max(x1 + dx, x0 + MIN_W)
            if "n" in self.mode:
                y0 = min(y0 + dy, y1 - MIN_H)
            if "s" in self.mode:
                y1 = max(y1 + dy, y0 + MIN_H)
            self.r = [x0, y0, x1, y1]
        self._clamp()
        self._draw()

    def _release(self, _e):
        if self.mode == "new":
            x0, y0, x1, y1 = self.r
            if x1 - x0 < MIN_W or y1 - y0 < MIN_H:   # too small: grow it to the minimum
                self.r = [x0, y0, x0 + max(MIN_W, x1 - x0), y0 + max(MIN_H, y1 - y0)]
                self._clamp()
        self.mode = None
        self.start = None
        self._draw()

    def _clamp(self):
        x0, y0, x1, y1 = self.r
        x0, y0 = max(0, x0), max(0, y0)
        x1, y1 = min(self.W, x1), min(self.H, y1)
        self.r = [int(x0), int(y0), int(x1), int(y1)]

    # ---- finish ---------------------------------------------------------- #
    def _finish(self, save: bool):
        x0, y0, x1, y1 = self.r
        area = (x0, y0, x1 - x0, y1 - y0)
        self.win.destroy()
        self.on_done(area if save else None, save)

    def _automatic(self):
        self.win.destroy()
        self.on_done(None, True)
