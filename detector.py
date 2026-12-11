"""
Precise Pause - Precision buff detector (v3).

Walking over all 3 Precise Bee targets ("target success") gives, stacks or
renews the **Precision** buff: a purple square with a dark arrow in BSS's buff
bar (top-left).  Each success is reported as one of:

  APPEAR  - the buff shows up (it wasn't there before)
  STACK   - new white digits appear in its corner (x1 -> x2 ... -> x10)
  REFRESH - its timer refills (rows of the icon turn fresh-purple again)

How it stays reliable (all measured from real in-game screenshots):
  * Buff icons are 38 px squares, edge to edge, in one row near the top of
    the window.  The add-on learns that row and the slot grid from the first
    real buff it sees, then only ever looks at those slots - so a Precision
    *token* floating in the 3D world can't trigger it.
  * As the timer runs down, BSS tints the icon from the top (seen as dark
    and as blue-purple in different screenshots).  So the buff is tracked by
    its arrow SHAPE (dark arrow on a lighter square), which survives any
    tint, and "timer left" is measured as the share of rows that still look
    like a fresh icon - no assumption about the tint colour.
  * The stack-number corner is ignored for matching and watched on its own.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np

PRECISE_PURPLE_RGB = (0x8F, 0x4E, 0xB4)   # Precision buff background (fresh)
MARK_BG_RGB = (0x3D, 0x71, 0x3B)          # green buff-icon background, also accepted when F8 cuts out an icon

ICON_PX = 38                  # buff square size (measured)
ROW_MIN, ROW_MAX = 20, 170    # the buff row lies in this band from the window top
GRID_TOL = 3                  # px tolerance on the learned slot grid
# stack number ("x2".."x10") corner: measured x 12-34, y 23-35 -> with margin
DIGIT_BOX = (10 / 38, 21 / 38, 1.0, 1.0)


@dataclass
class Event:
    kind: str            # "APPEAR" | "STACK" | "REFRESH"
    score: float
    before: float = 0.0
    after: float = 0.0

    def describe(self) -> str:
        return {"APPEAR": "Precision buff appeared (target success)",
                "STACK": "Precision buff stacked (target success)",
                "REFRESH": "Precision buff renewed (target success)"}[self.kind]


@dataclass
class Seen:
    present: bool
    score: float
    box: Optional[Tuple[int, int, int, int]]   # x, y, w, h in band coords
    fresh: float                               # share of the timer left (0..1)


# --------------------------------------------------------------------------- #
# Learning the icon from your own screen (F8)
# --------------------------------------------------------------------------- #
def _near(rgb_img: np.ndarray, rgb, tol: float) -> np.ndarray:
    a = rgb_img.astype(np.float32)
    c = np.asarray(rgb, np.float32)
    s = (a @ c) / float(c @ c)
    resid = np.linalg.norm(a - s[..., None] * c, axis=2)
    return (resid <= tol * np.maximum(s, 0.35)) & (s >= 0.3) & (s <= 1.25)


def learn_icon(patch_rgb: np.ndarray, scale: float = 1.0) -> Tuple[np.ndarray, Tuple[int, int]]:
    """Cut the buff square under the pointer out of a screen patch.
    Returns (icon, (x0, y0) inside the patch)."""
    h, w = patch_rgb.shape[:2]
    cy, cx = h // 2, w // 2
    side_guess = int(round(ICON_PX * scale))
    best_box, best_side = None, 0
    for colour in (PRECISE_PURPLE_RGB, MARK_BG_RGB):
        m = _near(patch_rgb, colour, 22.0).astype(np.uint8)
        if m.sum() < 40 * scale * scale:
            continue
        n, _lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
        for i in range(1, n):
            x, y, ww, hh, area = stats[i]
            side = max(ww, hh)
            if area < 40 * scale * scale or not (18 * scale <= side <= 70 * scale):
                continue
            if not (x <= cx < x + ww and y <= cy < y + hh):
                continue
            if side > best_side:
                best_box, best_side = (int(x), int(y), int(ww), int(hh)), side
    if best_box is not None:
        x, y, ww, hh = best_box
        return patch_rgb[y:y + hh, x:x + ww].copy(), (x, y)
    half = side_guess // 2
    y0, x0 = max(0, cy - half), max(0, cx - half)
    return patch_rgb[y0:cy + half, x0:cx + half].copy(), (x0, y0)


def looks_faded(icon_rgb: np.ndarray) -> bool:
    """True if the icon's top rows don't look like its bottom rows' colour."""
    a = icon_rgb.astype(np.float32)
    h = a.shape[0]
    top = a[: max(1, h // 4)].reshape(-1, 3).mean(axis=0)
    bot = a[-max(1, h // 4):].reshape(-1, 3).mean(axis=0)
    return float(np.abs(top - bot).mean()) > 25


# --------------------------------------------------------------------------- #
# Watching for it
# --------------------------------------------------------------------------- #
class MarkWatcher:
    def __init__(self, template_rgb: Optional[np.ndarray], match: float = 0.80,
                 jump: float = 0.05, trigger_appear: bool = True,
                 trigger_refresh: bool = True, row: Optional[int] = None,
                 confirm_frames: int = 1, max_rmse: float = 45.0,
                 trigger_stack: bool = True, grid: bool = True,
                 phase: Optional[int] = None, ident: float = 0.6,
                 size_hint: Optional[int] = None):
        self.match = match
        self.jump = jump
        self.trigger_appear = trigger_appear
        self.trigger_refresh = trigger_refresh
        self.trigger_stack = trigger_stack
        self.confirm = max(1, confirm_frames)
        self.max_rmse = max_rmse
        self.use_grid = grid
        self.ident_min = ident
        self.min_rows = max(1, int(round(jump * ICON_PX)))   # rows that must turn fresh at once
        self.row_min, self.row_bottom = ROW_MIN, None
        self.row = row          # y of the buff row (window coords), learned
        self.phase = phase      # x of slot starts modulo the pitch, learned
        self.base_rgb = None if template_rgb is None else template_rgb.copy()
        self.size_locked = False
        self.set_template(template_rgb)
        if template_rgb is not None and size_hint and size_hint != template_rgb.shape[1]:
            self.set_size(size_hint, keep_geometry=True)
        self.reset()

    # ---- template -------------------------------------------------------- #
    def set_template(self, template_rgb: Optional[np.ndarray]) -> None:
        self.tpl = None
        if template_rgb is None or template_rgb.size == 0:
            return
        t = np.ascontiguousarray(template_rgb[:, :, ::-1])     # RGB -> BGR
        self.tpl = t
        th, tw = t.shape[:2]
        self.pitch = tw
        dx0, dy0, dx1, dy1 = DIGIT_BOX
        self.dbox = (int(dx0 * tw), int(dy0 * th), int(dx1 * tw), int(dy1 * th))
        x0, y0, x1, y1 = self.dbox
        m = np.full((th, tw), 255, np.uint8)
        m[y0:y1, x0:x1] = 0                       # ignore the stack-number corner
        self.mask = m > 0
        self.mask3 = cv2.merge([m, m, m])
        self.mask_n = float(self.mask.sum() * 3)
        # shape signature: each row normalised on its own (so a tint that
        # darkens/colours whole rows cancels out), digits removed
        self.shape_vec = self._shape_signature(t)
        # quick pre-check colour (the fresh purple)
        px = t.reshape(-1, 3)
        vals, counts = np.unique(px // 8, axis=0, return_counts=True)
        self.key_bgr = (vals[np.argmax(counts)] * 8 + 4).astype(np.int32)
        near = np.all(np.abs(px.astype(np.int32) - self.key_bgr) <= 18, axis=1).sum()
        self.key_min = max(30, int(near * 0.4))
        self.fresh_ref = t.astype(np.float32)     # the clean built-in icon

    def reset(self) -> None:
        """Whatever is on screen now becomes the baseline (no event for it)."""
        self.frames = 0
        self.present = False
        self.track: Optional[Tuple[int, int]] = None   # (x, y) window coords
        self.lost = 0
        self.absent_run = 99
        self.hist: deque = deque(maxlen=20)
        self.refresh_streak = 0
        self.refresh_low = 0.0
        self._digits: deque = deque(maxlen=3)
        self._last_x: Optional[int] = None
        self._last_pos: Optional[Tuple[int, int]] = None
        self._stable_n = 0
        self._hold = 0
        self._stack_cand = None
        self._prev_on_grid = False
        self._acquire: Optional[Tuple[int, int]] = None
        self._acquire_n = 0
        self.last_x: Optional[int] = None
        self.dbg: dict = {}               # numbers from the last frame, for the debug log

    @property
    def row_max(self) -> int:
        if self.row_bottom is None:
            return ROW_MAX
        th = self.tpl.shape[0] if self.tpl is not None else ICON_PX
        return self.row_bottom - th

    @property
    def size(self) -> int:
        return self.tpl.shape[1] if self.tpl is not None else ICON_PX

    def set_size(self, px: int, keep_geometry: bool = False) -> None:
        """Use the icon at `px` x `px` (BSS scales buff icons with the window)."""
        if self.base_rgb is None or px == self.size:
            return
        interp = cv2.INTER_AREA if px < self.base_rgb.shape[1] else cv2.INTER_LINEAR
        self.set_template(cv2.resize(self.base_rgb, (px, px), interpolation=interp))
        if not keep_geometry:
            self.row = self.phase = None
            self.track = None

    def _try_sizes(self, region: np.ndarray, x_off: int, y_off: int):
        """The buff may be a different size than expected: try nearby sizes.
        Returns (score, pos, size) of the best FRESH match, or (0, None, None)."""
        if self.base_rgb is None:
            return 0.0, None, None
        cur = self.size
        saved = (self.tpl, self.dbox, self.mask, self.mask3, self.mask_n, self.shape_vec,
                 self.key_bgr, self.key_min, self.fresh_ref, self.pitch)
        best = (0.0, None, None)
        for px in sorted(set(range(max(24, cur - 4), cur + 5)) - {cur}, key=lambda v: abs(v - cur)):
            interp = cv2.INTER_AREA if px < self.base_rgb.shape[1] else cv2.INTER_LINEAR
            self.set_template(cv2.resize(self.base_rgb, (px, px), interpolation=interp))
            sc, p = self._fresh_search(region, x_off, y_off)
            if p is not None and sc > best[0]:
                best = (sc, p, px)
        (self.tpl, self.dbox, self.mask, self.mask3, self.mask_n, self.shape_vec,
         self.key_bgr, self.key_min, self.fresh_ref, self.pitch) = saved
        return best

    def rebaseline(self) -> None:
        """After a pause.  The detector keeps watching while Revolution is
        paused (those events are just not acted on), so its history already
        shows the buff as it is now - nothing to forget, and a stack that
        lands right as Revolution resumes is still caught."""
        self.refresh_streak = 0
        self._acquire, self._acquire_n = None, 0

    @property
    def ready(self) -> bool:
        return self.tpl is not None

    # ---- measurements ---------------------------------------------------- #
    def _shape_signature(self, img_bgr: np.ndarray) -> np.ndarray:
        g = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        g = np.where(self.mask, g, np.nan)
        mu = np.nanmean(g, axis=1, keepdims=True)
        sd = np.nanstd(g, axis=1, keepdims=True)
        z = (g - mu) / np.maximum(sd, 6.0)
        v = np.nan_to_num(z[self.mask])
        v = v - v.mean()
        return v / (np.linalg.norm(v) + 1e-6)

    def _shape(self, crop: np.ndarray) -> float:
        """How much `crop` has the Precision arrow shape (-1..1), any tint."""
        if crop.shape[:2] != self.tpl.shape[:2]:
            return -1.0
        return float(self.shape_vec @ self._shape_signature(crop))

    def _stale_rows(self, crop: np.ndarray) -> float:
        """How many rows of the icon are covered by the timer tint, as a smooth
        number (a half-tinted row counts 0.5).  Fading only ever increases it,
        so any clear drop means the timer was renewed."""
        d = ((crop.astype(np.float32) - self.fresh_ref) ** 2).sum(axis=2) / 3.0
        d = np.where(self.mask, d, np.nan)
        rmse = np.sqrt(np.nanmean(d, axis=1))
        return float(np.clip((rmse - 12.0) / 30.0, 0.0, 1.0).sum())

    def _fresh_count(self, crop: np.ndarray) -> int:
        """Rows that are EXACTLY the fresh icon (solid, opaque).  The fading
        part of a buff is see-through, so the game world shows in it - but a
        see-through row can't match the exact solid colours, whatever is
        behind it.  So this number only goes UP when the timer is renewed."""
        d = ((crop.astype(np.float32) - self.fresh_ref) ** 2).sum(axis=2) / 3.0
        d = np.where(self.mask, d, np.nan)
        rmse = np.sqrt(np.nanmean(d, axis=1))
        return int((rmse <= 16.0).sum())

    def _digit_mask(self, crop: np.ndarray) -> np.ndarray:
        """White stack-number pixels.  BSS draws the number white with a black
        outline, so only white pixels next to dark ones count - bright clouds
        or flowers showing through a faded corner don't."""
        x0, y0, x1, y1 = self.dbox
        c = crop[y0:y1, x0:x1]
        white = c.min(axis=2) > 190
        dark = (c.max(axis=2) < 70).astype(np.uint8)
        near_dark = cv2.dilate(dark, np.ones((5, 5), np.uint8)) > 0
        return white & near_dark

    @staticmethod
    def _digit_change(a: np.ndarray, b: np.ndarray) -> int:
        """Pixels that differ between two stack-number masks, at the best
        1 px alignment (so a tiny wobble isn't a change, but x3 -> x4 is)."""
        h, w = a.shape
        best = None
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                aa = a[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)]
                bb = b[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
                n = int((aa ^ bb).sum())
                best = n if best is None else min(best, n)
        return best or 0

    def _has_key_colour(self, band_bgr: np.ndarray) -> bool:
        lo = np.clip(self.key_bgr - 18, 0, 255).astype(np.uint8)
        hi = np.clip(self.key_bgr + 18, 0, 255).astype(np.uint8)
        return cv2.countNonZero(cv2.inRange(band_bgr, lo, hi)) >= self.key_min

    def _grid_ok(self, xs: np.ndarray) -> np.ndarray:
        if not self.use_grid or self.phase is None:
            return np.ones(xs.shape, bool)
        ph = (xs - self.phase) % self.pitch
        return np.minimum(ph, self.pitch - ph) <= GRID_TOL

    def _fresh_search(self, region: np.ndarray, x_off: int, y_off: int):
        """Find a FRESH Precision icon (exact colours + shape) in `region`."""
        th, tw = self.tpl.shape[:2]
        if region.shape[0] < th or region.shape[1] < tw or not self._has_key_colour(region):
            return 0.0, None
        cc = np.nan_to_num(cv2.matchTemplate(region, self.tpl, cv2.TM_CCOEFF_NORMED, mask=self.mask3))
        sq = cv2.matchTemplate(region, self.tpl, cv2.TM_SQDIFF, mask=self.mask3)
        ok = np.sqrt(np.maximum(sq, 0) / self.mask_n) <= self.max_rmse
        ys = np.arange(cc.shape[0]) + y_off
        xs = np.arange(cc.shape[1]) + x_off
        if self.row is not None:
            ok &= (np.abs(ys - self.row) <= 2)[:, None]
        else:
            ok &= ((ys >= self.row_min) & (ys <= self.row_max))[:, None]
        ok &= self._grid_ok(xs)[None, :]
        cc = np.where(ok, cc, -1.0)
        _, sc, _, p = cv2.minMaxLoc(cc)
        if sc < self.match:
            return float(sc), None
        return float(sc), (p[0] + x_off, p[1] + y_off)

    def _shape_search(self, region: np.ndarray, x_off: int, y_off: int):
        """Find the Precision arrow shape in any tint (used at start, to pick
        up a buff that's already faded).  A quick grey match shortlists spots,
        then the tint-proof row-normalised shape check confirms them."""
        th, tw = self.tpl.shape[:2]
        if region.shape[0] < th or region.shape[1] < tw:
            return 0.0, None
        g = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
        tg = cv2.cvtColor(self.tpl, cv2.COLOR_BGR2GRAY)
        cc = np.nan_to_num(cv2.matchTemplate(g, tg, cv2.TM_CCOEFF_NORMED))
        ys = np.arange(cc.shape[0]) + y_off
        cc[~((ys >= self.row_min) & (ys <= self.row_max)), :] = -1
        best = (0.0, None)
        for _ in range(12):                                # top spots, non-max suppressed
            _, v, _, p = cv2.minMaxLoc(cc)
            if v < 0.2:
                break
            x, y = p
            sc = self._shape(region[y:y + th, x:x + tw])
            if sc > best[0]:
                best = (sc, (x + x_off, y + y_off))
            cc[max(0, y - th // 2):y + th // 2 + 1, max(0, x - tw // 2):x + tw // 2 + 1] = -1
        return best

    def _bottom_search(self, region: np.ndarray, x_off: int, y_off: int):
        """Find a buff whose top is faded (see-through): its BOTTOM rows are
        still solid.  Checks, for the bottom rows of each possible slot:
        most pixels equal the fresh icon (the stack number may differ), and
        the solid block is exactly one icon wide.  Returns (score, icon pos)."""
        th, tw = self.tpl.shape[:2]
        H, W = region.shape[:2]
        key = np.clip(self.key_bgr, 0, 255)
        purple = cv2.inRange(region, np.clip(key - 22, 0, 255).astype(np.uint8),
                             np.clip(key + 22, 0, 255).astype(np.uint8))
        if cv2.countNonZero(purple) < 30:
            return 0.0, None
        pur = (purple > 0).astype(np.float32)
        best = (0.0, None)
        for frac in (0.3, 0.2):
            k = max(8, int(round(th * frac)))
            if H < k or W < tw:
                continue
            frac_map = cv2.boxFilter(pur, -1, (tw, k), normalize=True, anchor=(0, 0),
                                     borderType=cv2.BORDER_CONSTANT)[:H - k + 1, :W - tw + 1]
            ys, xs = np.where(frac_map >= 0.45)
            if ys.size == 0:
                continue
            order = np.argsort(-frac_map[ys, xs])[:40]
            tb = self.tpl[th - k:].astype(np.int16)
            for i in order:
                yy, xx = int(ys[i]), int(xs[i])
                top = yy + y_off - (th - k)
                if self.row is not None and abs(top - self.row) > 2:
                    continue
                if self.row is None and not (self.row_min <= top <= self.row_max):
                    continue
                if not self._grid_ok(np.array([xx + x_off]))[0]:
                    continue
                cb = region[yy:yy + k, xx:xx + tw].astype(np.int16)
                same = (np.abs(cb - tb).max(axis=2) <= 24)
                left = same[:, :self.dbox[0]].mean()            # left of the stack number: must match
                allm = same.mean()
                # exactly one icon wide: no purple right outside both sides
                lx, rx = xx - 2, xx + tw + 1
                edge_out = 0.0
                if lx >= 0:
                    edge_out += pur[yy:yy + k, lx].mean()
                if rx < W:
                    edge_out += pur[yy:yy + k, rx].mean()
                # ... and this really is the icon's bottom edge (checked left of
                # the stack number, which never reaches there)
                below_ok = True
                if yy + k < H:
                    below_ok = pur[yy + k, xx:xx + self.dbox[0]].mean() <= 0.2
                if below_ok and left >= 0.9 and allm >= 0.6 and edge_out <= 0.5:
                    sc = float(0.5 * left + 0.5 * allm)
                    if sc > best[0]:
                        best = (sc, (xx + x_off, top))
        return best

    def _has_key_colour_n(self, band_bgr: np.ndarray, n: int) -> bool:
        lo = np.clip(self.key_bgr - 18, 0, 255).astype(np.uint8)
        hi = np.clip(self.key_bgr + 18, 0, 255).astype(np.uint8)
        return cv2.countNonZero(cv2.inRange(band_bgr, lo, hi)) >= max(10, n)

    def _learn_geometry(self, x: int, y: int) -> None:
        """Remember the buff row / slot grid.  Once known, a 1-2 px different
        reading must repeat for a while before it's believed (a real window
        change), so a jittery match can't make the buff look like it moved."""
        if self.row is None or abs(y - self.row) > 2:
            self._learn_geometry_now(x, y)
            return
        if y != self.row:
            self._row_votes = getattr(self, "_row_votes", 0) + 1
            if self._row_votes >= 30:
                self._row_votes = 0
                self._learn_geometry_now(x, y)
        else:
            self._row_votes = 0

    def _learn_geometry_now(self, x: int, y: int) -> None:
        self.row = y
        self.phase = x % self.pitch

    # ---- per frame ------------------------------------------------------- #

    def set_area(self, top: Optional[int], bottom: Optional[int]) -> None:
        """Limit the search to rows top..bottom of the window (None = default
        band near the top)."""
        self.row_min = ROW_MIN if top is None else int(top)
        self.row_bottom = None if bottom is None else int(bottom)
        if self.row is not None and not (self.row_min <= self.row <= self.row_max):
            self.row, self.phase, self.track = None, None, None

    def update(self, band_rgb: np.ndarray, y_offset: int = 0, full: Optional[bool] = None) -> Tuple[List[Event], Seen]:
        """band_rgb: a strip of the game window whose top is `y_offset` px
        below the window top and whose left edge is the window's left edge."""
        if self.tpl is None:
            return [], Seen(False, 0.0, None, 0.0)
        if full is None:
            full = (y_offset == 0)          # does this band cover the whole search area?
        band = np.ascontiguousarray(band_rgb[:, :, ::-1])
        H, W = band.shape[:2]
        baseline = self.frames < 3
        self.frames += 1
        events: List[Event] = []

        def region_rows():
            if self.row is not None and 0 <= self.row - y_offset < H:
                r = self.row - y_offset
                return max(0, r - 3), min(H, r + self.size + 3)
            if full:
                return max(0, self.row_min - y_offset), min(H, self.row_max + self.size + 3 - y_offset)
            return None

        # --- 1. look for a FRESH icon (a new buff, or a renewal) ---------- #
        f_score, f_pos = 0.0, None
        rr = region_rows()
        if rr is not None:
            ry0, ry1 = rr
            if self.track is not None:              # renewal of the tracked buff: look around it
                cx0 = max(0, self.track[0] - 3 * self.pitch - 3)
                cx1 = min(W, self.track[0] + 4 * self.pitch + 3)
                f_score, f_pos = self._fresh_search(band[ry0:ry1, cx0:cx1], cx0, ry0 + y_offset)
            else:
                f_score, f_pos = self._fresh_search(band[ry0:ry1], 0, ry0 + y_offset)
                # nothing at the expected size: the window size may differ - try others
                if f_pos is None and not self.size_locked and (self.frames % 6 == 1):
                    sc, p, px = self._try_sizes(band[ry0:ry1], 0, ry0 + y_offset)
                    if p is not None:
                        self.set_size(px, keep_geometry=True)
                        rr = region_rows()
                        f_score, f_pos = sc, p
        th, tw = self.tpl.shape[:2]

        # --- 2. follow the tracked buff (any tint) ------------------------ #
        pos, score = None, 0.0
        if self.track is not None:
            tx, ty = self.track
            by = ty - y_offset
            best = (-1.0, None)
            if 0 <= by and by + th <= H and 0 <= tx and tx + tw <= W:
                same = self._shape(band[by:by + th, tx:tx + tw])
                if same >= 0.9:
                    best = (same, tx)                         # still in its slot (usual case)
            if best[1] is None and 0 <= by and by + th <= H:
                for d in range(-3, 4):                       # it can slide a few slots
                    for fine in (-2, -1, 0, 1, 2):
                        x = tx + d * self.pitch + fine
                        if x < 0 or x + tw > W:
                            continue
                        sc = self._shape(band[by:by + th, x:x + tw])
                        if sc > best[0]:
                            best = (sc, x)
            if best[1] is not None and best[0] >= self.ident_min:
                pos, score = (best[1], ty), best[0]
            if f_pos is not None and abs(f_pos[1] - ty) <= 2 and abs(f_pos[0] - tx) <= 3 * self.pitch:
                pos, score = f_pos, f_score

        # --- 3. no buff tracked yet: confirm a new one before trusting it --- #
        new_track = False
        appear = False
        if self.track is None:
            cand, csc = None, 0.0
            if f_pos is not None:
                cand, csc = f_pos, f_score
            elif self.frames % 6 == 1 or self._acquire is not None:
                rr2 = region_rows()
                if rr2 is not None:
                    by0 = rr2[0]
                    by1 = min(H, rr2[1] + th)
                    sc, p = self._bottom_search(band[by0:by1], 0, by0 + y_offset)
                    if p is not None and 0 <= p[1] - y_offset and p[1] - y_offset + th <= H:
                        cand, csc = p, sc
                if cand is not None:
                    pass
                elif self.row is None and full:
                    # first start: pick up a buff that is already faded (no event)
                    r0 = max(0, self.row_min - y_offset)
                    r1 = min(H, self.row_max + th + 3 - y_offset)
                    sc, p = self._shape_search(band[r0:r1], 0, r0 + y_offset)
                    if sc >= 0.8:
                        cand, csc = p, sc
                elif self.row is not None:
                    by = self.row - y_offset
                    if 0 <= by and by + th <= H:
                        ph = self.phase if self.phase is not None else 0
                        best = (0.0, None)
                        for x in range(ph % self.pitch, W - tw + 1, self.pitch):
                            for fine in (-1, 0, 1):
                                xx = x + fine
                                if 0 <= xx <= W - tw:
                                    sc = self._shape(band[by:by + th, xx:xx + tw])
                                    if sc > best[0]:
                                        best = (sc, xx)
                        if best[1] is not None and best[0] >= 0.85:
                            cand, csc = (best[1], self.row), best[0]
            if cand is not None and self._acquire is not None \
                    and abs(cand[0] - self._acquire[0]) <= 1 and abs(cand[1] - self._acquire[1]) <= 1:
                self._acquire_n += 1
            else:
                self._acquire, self._acquire_n = cand, (1 if cand is not None else 0)
            need = 2 if cand is not None and cand == f_pos else 3      # a real buff holds still
            if cand is not None and self._acquire_n >= need:
                pos, score = cand, csc
                new_track = True
                if cand == f_pos:
                    if not self.size_locked:
                        # a close size also matches 'well enough' - pick the BEST size
                        cx, cy = cand
                        ry0 = max(0, cy - y_offset - 4)
                        ry1 = min(H, cy - y_offset + th + 8)
                        rx0 = max(0, cx - 6)
                        rx1 = min(W, cx + tw + 10)
                        sc2, p2, px2 = self._try_sizes(band[ry0:ry1, rx0:rx1], rx0, ry0 + y_offset)
                        if p2 is not None and sc2 > csc + 0.01:
                            self.set_size(px2, keep_geometry=True)
                            cand, csc = p2, sc2
                            th, tw = self.tpl.shape[:2]
                            pos, score = cand, csc
                    self.size_locked = True            # this size is right for this window
                    cx, cy = cand
                    fc = self._fresh_count(band[cy - y_offset:cy - y_offset + th, cx:cx + tw])
                    appear = (not baseline and self.absent_run >= 5 and fc >= th - 6)
                self._acquire, self._acquire_n = None, 0

        # --- 4. lost? ------------------------------------------------------ #
        if pos is None:
            if self.track is not None:
                self.lost += 1
                if self.lost >= 6:
                    self.track = None
                    self.present = False
                    self._digits.clear()
                    self.hist.clear()
                    self._stable_n = 0
            if self.track is None:
                self.absent_run += 1
            return events, Seen(self.track is not None, 0.0, None, 0.0)

        # snap to the slot grid: buffs sit in fixed slots, so off-grid = moving
        x, y = pos
        if self.row is not None and abs(y - self.row) <= 2:
            y = self.row
        on_grid = self.phase is None
        if self.phase is not None:
            k = round((x - self.phase) / self.pitch)
            gx = self.phase + k * self.pitch
            if abs(gx - x) <= 1 and 0 <= gx <= W - tw:
                x = gx
                on_grid = True
        crop = band[y - y_offset:y - y_offset + th, x:x + tw]
        fc = self._fresh_count(crop)
        fresh = fc / th
        digits = self._digit_mask(crop)
        is_fresh_hit = f_pos is not None and pos == f_pos

        # still in the same place as the last frames? (sliding/animating = not)
        if self._last_pos == (x, y):
            self._stable_n += 1
        else:
            self._stable_n = 1
        stable = self._stable_n >= 3
        # the stack number can be compared whenever the icon sits exactly in a
        # slot - even a different slot (the bar shifted) - but never mid-slide
        if not on_grid:
            self._digits.clear()
            self._stack_cand = None
        shape_now = self._shape(crop)

        if new_track or is_fresh_hit:
            self._learn_geometry(x, y)

        dchg = 0
        if len(self._digits) >= 2:
            dchg = self._digit_change(self._digits[0], digits)
        self.dbg = {"score": round(score, 3), "shape": round(shape_now, 3), "fresh": round(fresh, 3),
                    "fresh_rows": fc, "digits": dchg, "x": x, "y": y, "size": tw,
                    "still": self._stable_n}
        fired = False
        if new_track:
            self.hist.clear()
            self._digits.clear()
            if appear and self.trigger_appear:
                events.append(Event("APPEAR", score, 0.0, fresh))
                fired = True
        if not new_track and on_grid and self._prev_on_grid:
            # STACK: the stack number changed (x1->x2 ... x9->x10).  After one,
            # wait for the pop animation to settle before counting another.
            stack_now = False
            if self._hold > 0:
                self._hold -= 1
                self._stack_cand = None
            elif len(self._digits) >= 2 and dchg >= 30:
                # big change (new number / pop): act now.  Real BSS stack
                # numbers differ by ~100 px from each other; edge flicker ~5.
                stack_now = True
            elif self._stack_cand is not None:
                new_pat, old_pat, tries = self._stack_cand
                d_new = self._digit_change(new_pat, digits)
                d_old = self._digit_change(old_pat, digits)
                if d_old >= 12 and d_new <= max(3, d_old // 3):
                    stack_now = True                  # the new number HELD: a real stack
                elif tries >= 3 or d_old < 12:
                    self._stack_cand = None           # it went back: just flicker
                else:
                    self._stack_cand = (new_pat, old_pat, tries + 1)
            elif len(self._digits) >= 2 and dchg >= 12:
                self._stack_cand = (digits, self._digits[0], 1)   # confirm over the next frames
            if stack_now:
                self._stack_cand = None
                if self.trigger_stack and not baseline:
                    events.append(Event("STACK", score, 0.0, fresh))
                    fired = True
                self._digits.clear()
                self.hist.clear()
                self._hold = 20
        if not new_track and stable:
            # REFRESH: more rows are solid fresh purple than at any time recently.
            # Fading only ever removes fresh rows, and see-through rows can't
            # match exactly, so a clear increase = the timer was renewed.
            if len(self.hist) >= 3 or self.refresh_streak:
                hi = self.refresh_low if self.refresh_streak else max(self.hist)
                if fc >= hi + self.min_rows:
                    if self.refresh_streak == 0:
                        self.refresh_low = hi
                    self.refresh_streak += 1
                    if self.refresh_streak >= 2:
                        if self.trigger_refresh and not baseline and not fired:
                            events.append(Event("REFRESH", score, hi / th, fresh))
                            fired = True
                        self.hist.clear()
                        self.refresh_streak = 0
                        self._hold = max(self._hold, 20)
                else:
                    self.refresh_streak = 0
        if not stable:
            self.refresh_streak = 0
        if on_grid:
            self._digits.append(digits)
        self._prev_on_grid = on_grid
        if stable and shape_now >= 0.9:          # only steady, clear views count
            self.hist.append(fc)

        self.track = (x, y)
        self._last_pos = (x, y)
        self.lost = 0
        self.absent_run = 0
        self.present = True
        self._last_x = x
        self.last_x = x
        return events, Seen(True, score, (x, y - y_offset, tw, th), fresh)
