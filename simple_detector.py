"""
Precise Pause - SIMPLE detector (default).

Counts the pixels inside your search rectangle that are exactly the fresh
Precision-buff purple (#8F4EB4):

  no buff                      -> about 0
  buff appears / stacks / renews -> the icon turns solid purple -> count JUMPS up  => PAUSE
  buff fading                  -> the see-through part stops being exact purple -> count slowly DROPS
  buff disappears              -> count drops to 0
  bar slides                   -> same icon, same count

So: pause when the count jumps up quickly and stays up.
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass
from typing import List, Optional, Tuple

import cv2
import numpy as np

PURPLE_BGR = np.array([0xB4, 0x4E, 0x8F], np.int32)   # #8F4EB4 in BGR
TOL = 16


def _load_icon_masks():
    """Purple and dark-arrow masks of the real Precision icon (38 px)."""
    import os
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "default_icon.png")
    img = cv2.imread(p, cv2.IMREAD_COLOR)
    if img is None or img.shape[0] < 20:
        return None
    pur = cv2.inRange(img, np.clip(PURPLE_BGR - TOL, 0, 255).astype(np.uint8),
                      np.clip(PURPLE_BGR + TOL, 0, 255).astype(np.uint8)) > 0
    dark = img.max(axis=2) < 70
    return pur, dark


_ICON = _load_icon_masks()
_icon_cache = {}


def _icon_rows(S: int):
    """The icon's purple/dark masks scaled to S x S (cached)."""
    if _ICON is None:
        return None
    if S not in _icon_cache:
        pur = cv2.resize(_ICON[0].astype(np.uint8), (S, S), interpolation=cv2.INTER_NEAREST) > 0
        dark = cv2.resize(_ICON[1].astype(np.uint8), (S, S), interpolation=cv2.INTER_NEAREST) > 0
        _icon_cache[S] = (pur, dark)
    return _icon_cache[S]


_BEFORE_K = {}


def _any_before(mask: np.ndarray, axis: int, reach: int) -> np.ndarray:
    """True where `mask` has a 1 within `reach` pixels before this pixel
    (to the left for axis=1, above for axis=0), not counting the pixel itself.
    (One OpenCV dilation with a one-sided kernel: very fast.)"""
    key = (axis, reach)
    if key not in _BEFORE_K:
        k = np.ones((1, reach + 1), np.uint8)
        k[0, -1] = 0                                   # not the pixel itself
        _BEFORE_K[key] = (k if axis == 1 else k.T.copy(),
                          (reach, 0) if axis == 1 else (0, reach))
    k, anchor = _BEFORE_K[key]
    out = cv2.dilate(mask.astype(np.uint8), k, anchor=anchor, borderType=cv2.BORDER_CONSTANT, borderValue=0)
    return out > 0


class _Window:
    """Running min / max over the last `secs` seconds in O(1) per sample."""

    def __init__(self, secs: float, is_max: bool = False):
        self.secs, self.is_max = secs, is_max
        self.q: deque = deque()

    def push(self, t: float, v: int) -> None:
        q = self.q
        if self.is_max:
            while q and q[-1][1] <= v:
                q.pop()
        else:
            while q and q[-1][1] >= v:
                q.pop()
        q.append((t, v))

    def get(self, now: float, default: int) -> int:
        q = self.q
        while q and now - q[0][0] > self.secs:
            q.popleft()
        return q[0][1] if q else default

    def clear(self) -> None:
        self.q.clear()


_K3 = np.ones((3, 3), np.uint8)


def _pattern_change(a: np.ndarray, b: np.ndarray) -> int:
    """Pixels that differ between two number patches, at the best 1 px
    alignment (a wobble isn't a change; x8 -> x9 is)."""
    if a.shape != b.shape or np.array_equal(a, b):
        return 0
    h, w = a.shape
    best = None
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            aa = a[max(0, dy):h + min(0, dy), max(0, dx):w + min(0, dx)]
            bb = b[max(0, -dy):h + min(0, -dy), max(0, -dx):w + min(0, -dx)]
            v = int((aa ^ bb).sum())
            best = v if best is None else min(best, v)
    return best or 0


_ref_cache: dict = {}


def _ref_window(ref, H: int, W: int):
    """The icon's masks placed at the bottom of an H x W window, plus their
    1 px-eroded insides (cached: the window rarely changes)."""
    key = (id(ref), H, W)
    hit = _ref_cache.get(key)
    if hit is None:
        rp, rd = ref
        S = rp.shape[0]
        tp = np.zeros((H, W), bool)
        td = np.zeros((H, W), bool)
        h = min(H, S)
        w = min(W, rp.shape[1])
        tp[H - h:, :w] = rp[S - h:, :w]
        td[H - h:, :w] = rd[S - h:, :w]
        tp_in = cv2.erode(tp.astype(np.uint8), _K3) > 0
        td_in = cv2.erode(td.astype(np.uint8), _K3) > 0
        if len(_ref_cache) > 64:
            _ref_cache.clear()
        hit = _ref_cache[key] = (tp, td, tp_in, td_in)
    return hit


def _rows_match(cur_pur, cur_dark, ref, num_patch, num_y: int, num_x: int) -> np.ndarray:
    """Which rows (bottom-aligned) look like the solid icon: most of the
    icon's purple AND most of its dark arrow where the icon has them.  A
    see-through faded row shows the world blended in, which can't copy the
    arrow's shape.  The stack number's corner is ignored."""
    H, W = cur_pur.shape
    tp, td, tp_in_full, td_in_full = _ref_window(ref, H, W)
    # ignore the stack number itself (and its outline), nothing more
    k = _K3
    if num_patch is not None and num_patch.any():
        ign = np.zeros((H, W), bool)
        ys, xs = np.nonzero(num_patch)
        y0_, y1_ = num_y + ys.min() - 3, num_y + ys.max() + 4
        x0_, x1_ = num_x + xs.min() - 3, num_x + xs.max() + 4
        ign[max(0, y0_):max(0, y1_), max(0, x0_):max(0, x1_)] = True
        ign_d = np.zeros((H, W), bool)                   # 1 px bigger, for the eroded masks
        ign_d[max(0, y0_ - 1):max(0, y1_ + 1), max(0, x0_ - 1):max(0, x1_ + 1)] = True
        tp = tp & ~ign
        td = td & ~ign
        tp_in = tp_in_full & ~ign_d
        td_in = td_in_full & ~ign_d
    else:
        tp_in, td_in = tp_in_full, td_in_full
    cp = cv2.dilate(cur_pur.astype(np.uint8), k) > 0     # 1 px slack
    cd = cv2.dilate(cur_dark.astype(np.uint8), k) > 0
    np_ = tp.sum(axis=1)
    nd = td.sum(axis=1)
    hit_p = (cp & tp).sum(axis=1)
    hit_d = (cd & td).sum(axis=1)
    # ...and nothing in the wrong place: no purple on the arrow, no dark on
    # the purple (the real icon is crisp; a blend of the world isn't)
    wrong = (cur_pur & td_in).sum(axis=1) + (cur_dark & tp_in).sum(axis=1)
    # rows with no arrow in them (the icon's very top) carry less proof, so
    # they must be almost perfectly purple and exact (not a 1 px-slack match)
    ok_p = np.where(np_ >= 2, np.where(nd >= 2, hit_p >= 0.75 * np_, hit_p >= 0.85 * np_), True)
    ok_d = np.where(nd >= 2, hit_d >= 0.7 * nd, True)
    ok_w = wrong <= np.maximum(1, 0.1 * (np_ + nd))
    ok_p &= ok_w
    has_any = (np_ >= 2) | (nd >= 2)
    return ok_p & ok_d & has_any


def g_x0(geom) -> int:
    return geom[0]


_PUR_LO = np.clip(PURPLE_BGR - TOL, 0, 255).astype(np.uint8)
_PUR_HI = np.clip(PURPLE_BGR + TOL, 0, 255).astype(np.uint8)
_WHITE_LO, _WHITE_HI = np.array([191, 191, 191], np.uint8), np.array([255, 255, 255], np.uint8)
_DARK_LO, _DARK_HI = np.array([0, 0, 0], np.uint8), np.array([69, 69, 69], np.uint8)
_K5 = np.ones((5, 5), np.uint8)
_K9 = np.ones((9, 9), np.uint8)


def _number_mask(bgr: np.ndarray) -> np.ndarray:
    """White text that has the black outline right next to it (the stack
    number).  The number never fades, and white world/cloud pixels showing
    through a faded icon have no black outline."""
    bgr = np.ascontiguousarray(bgr)
    white = cv2.inRange(bgr, _WHITE_LO, _WHITE_HI) > 0
    near_dark = cv2.dilate(cv2.inRange(bgr, _DARK_LO, _DARK_HI), _K5) > 0
    return white & near_dark


@dataclass
class Event:
    kind: str
    score: float
    before: float = 0.0
    after: float = 0.0

    def describe(self) -> str:
        return {"APPEAR": "Precision buff appeared (target success)",
                "JUMP": "Precision buff stacked/renewed (target success)"}.get(self.kind, self.kind)


@dataclass
class Seen:
    present: bool
    score: float
    box: Optional[Tuple[int, int, int, int]]
    fresh: float


class SimpleWatcher:
    """Same interface the app uses for the advanced detector."""

    def __init__(self, jump_frac: float = 0.10, min_jump: int = 80, window_s: float = 0.35,
                 cooldown_s: float = 1.0, trigger_appear: bool = True, trigger_refresh: bool = True):
        self.jump_frac = jump_frac
        self.min_jump = min_jump
        self.window_s = window_s
        self.cooldown_s = cooldown_s
        self.trigger_appear = trigger_appear
        self.trigger_refresh = trigger_refresh
        # attributes the app reads
        self.tpl = np.zeros((38, 38, 3), np.uint8)
        self.row = None
        self.phase = None
        self.pitch = 38
        self.size = 38
        self.size_locked = False
        self.absent_run = 0
        self.dbg: dict = {}
        self.peak = 0                  # biggest count seen recently (≈ a fresh buff)
        self.reset()

    @property
    def ready(self) -> bool:
        return True

    def reset(self) -> None:
        self._num_hist: deque = deque(maxlen=2)   # (anchor, number pattern) of the last frames
        self._num_pending = None
        self._geom = None
        self._ref_dark = None
        self._fresh_hist: deque = deque()   # (time, solid rows) while the icon stays put
        self._f_pending = None
        self.hist: deque = deque()     # kept for compatibility (unused)
        self._low_n = _Window(self.window_s)
        self._low_d = _Window(self.window_s)
        self._peak = _Window(60.0, is_max=True)
        self.frames = 0
        self.pending = None            # (time, low) waiting for confirmation
        self.cool_until = 0.0

    def rebaseline(self) -> None:
        self.pending = None

    def set_area(self, *_a) -> None:
        pass

    def _still_in_place(self, m: np.ndarray):
        """Cheap check that the icon is exactly where it was: its bottom-left
        corner is still solid purple, with no purple just left of it or just
        below it.  (Fading comes from the top, so this corner never fades.)"""
        g = self._geom
        if g is None:
            return None
        x, bottom, c1 = g[0], g[1], g[5]
        H, W = m.shape
        if bottom < 7 or x + 6 > W:
            return None
        # its first two columns and bottom row are still purple there...
        if cv2.countNonZero(m[bottom - 6:bottom, x:x + 2]) < 10:
            return None
        if cv2.countNonZero(m[bottom - 1:bottom, x:x + 6]) < 5:
            return None
        # ...and nothing purple appeared just below it or just left of it
        if bottom < H and cv2.countNonZero(m[bottom:min(H, bottom + 2), x:c1]) > 0:
            return None
        if x >= 1 and cv2.countNonZero(m[bottom - 6:bottom, max(0, x - 3):x]) > 0:
            return None
        return x, bottom, c1

    def _locate(self, m: np.ndarray):
        """(left x, bottom y, right x) of the Precision icon, or None."""
        fast = self._still_in_place(m)
        if fast is not None:
            return fast
        # the icon's purple is cut into pieces by its dark arrow: join pieces
        # that are close together (dilate), then take the biggest group
        k, _lab, stats, _ = cv2.connectedComponentsWithStats(cv2.dilate(m, _K9), connectivity=8)
        if k <= 1:
            return None
        i = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
        bx, by, bw, bh, _area = stats[i]
        x, right = int(bx) + 4, int(bx + bw) - 4          # undo the dilation margin
        y, h = int(by), int(bh)
        w = right - x
        area = int(cv2.countNonZero(m[y:y + h, x:right])) if w > 0 else 0
        if area < 60 or not 12 <= w <= 80:
            return None
        # bottom of the purple on the icon's LEFT edge: the fade comes from
        # the top and the number sits on the right, so this edge stays put
        rows = np.flatnonzero(m[y:y + h, x:x + 8].any(axis=1))
        bottom = y + (int(rows[-1]) + 1 if rows.size else h)
        # tighten the right edge to real icon columns (3+ purple pixels in
        # its lower part), not stray purple in the world
        colsum = (m[max(y, bottom - 24):bottom, x:right] > 0).sum(axis=0)
        real = np.flatnonzero(colsum >= 3)
        if real.size:
            right = x + int(real[-1]) + 1
        return x, bottom, right

    def update(self, band_rgb: np.ndarray, y_offset: int = 0, full=None, bgr=None):
        now = time.perf_counter()
        band = bgr if bgr is not None else np.ascontiguousarray(band_rgb[:, :, ::-1])
        m = cv2.inRange(band, _PUR_LO, _PUR_HI)
        n = int(cv2.countNonZero(m))
        # the Precision icon's stack number: white text that has the icon's
        # purple to its LEFT and ABOVE it (a neighbour's number doesn't)
        white = cv2.inRange(band, _WHITE_LO, _WHITE_HI)
        pur = m
        has_left = _any_before(pur, axis=1, reach=16)  # purple within 16 px to the left
        has_up = _any_before(pur, axis=0, reach=16)    # purple within 16 px above
        dmask = (white > 0) & has_left & has_up
        dgt = int(dmask.sum())
        self.frames += 1

        # --- stack number SHAPE (x8 -> x9 covers as much purple as before,
        #     but the number looks different).  Anchor on the buff's solid
        #     purple block; only compare while it hasn't moved.
        num_change = 0
        anchor, patch, fresh_rows = None, None, None
        loc = self._locate(m) if n >= 60 else None
        if loc is not None:
            x, bottom, right = loc
            S = right - x
            g = self._geom
            if g is not None and abs(g[0] - x) <= 1 and abs(g[1] - bottom) <= 2:
                r0, r1, c0, c1, fy0 = g[2:]  # icon hasn't moved: same window
            else:
                r0, r1 = max(0, bottom - 21), bottom
                c0, c1 = x + S // 3, right  # the number's corner of the icon
                fy0 = max(0, bottom - S - 1)
                self._geom = (int(x), int(bottom), r0, r1, c0, c1, fy0)
                self._fresh_hist.clear()
                self._ref_dark = None
            anchor = (int(x), int(bottom), r0, r1, c0, c1)
            patch = _number_mask(band[r0:r1, c0:c1])
            # how much of the icon is still solid (not faded): rows with
            # purple, counted up from the bottom.  1 row = ~2.5 % of the
            # buff's time, so even a tiny renewal at x10 shows up.
            # a solid row has BOTH the icon's purple and its dark arrow:
            # a see-through faded row only shows the world blended in,
            # which can't be exact purple and near-black side by side
            gx = g_x0(self._geom)
            icon_bgr = band[fy0:r1, gx:c1]
            cur_dark = cv2.inRange(icon_bgr, _DARK_LO, _DARK_HI) > 0
            dark_n = cur_dark.sum(axis=1)
            ref = _icon_rows(c1 - gx)
            # (rows where the icon itself has no dark - its very top and
            # bottom - only need the purple)
            if self._ref_dark is None or self._ref_dark.shape != dark_n.shape:
                self._ref_dark = dark_n.copy()
            else:
                np.maximum(self._ref_dark, dark_n, out=self._ref_dark)
            cur_pur = m[fy0:r1, gx:c1] > 0
            if ref is not None and cur_pur.shape[0] >= 8:
                rows_ok = _rows_match(cur_pur, cur_dark, ref, patch, r0 - fy0, c0 - gx)
            else:
                rows_ok = (cur_pur.sum(axis=1) >= 3) & ((dark_n >= 2) | (self._ref_dark < 2))
            bad = np.flatnonzero(~rows_ok[::-1])
            fresh_rows = int(bad[0]) if bad.size else int(rows_ok.size)
        if anchor is not None and self._num_hist:
            old_anchor, old_patch = self._num_hist[0]
            if old_anchor[2:] == anchor[2:] and old_patch.shape == patch.shape:
                num_change = _pattern_change(old_patch, patch)
        if anchor is None:
            self._num_hist.clear()
            self._geom = None
            self._fresh_hist.clear()
            self._f_pending = None
        else:
            self._num_hist.append((anchor, patch))

        low = self._low_n.get(now, n)
        low_d = self._low_d.get(now, dgt)
        self.peak = max(self._peak.get(now, 1), n, 1)
        need = max(self.min_jump, int(self.jump_frac * max(self.peak, 600)))

        while self._fresh_hist and now - self._fresh_hist[0][0] > self.window_s:
            self._fresh_hist.popleft()
        low_f = min([f for _, f in self._fresh_hist] + ([fresh_rows] if fresh_rows is not None else [0]))
        fresh_jump = (fresh_rows - low_f) if fresh_rows is not None else 0

        events: List[Event] = []
        need_d = 40                                    # new stack-number pixels
        if self.frames > 3 and now >= self.cool_until:
            if self.pending is None and self._num_pending is None and num_change >= 30:
                # the stack number clearly changed: act right away
                if self.trigger_refresh:
                    events.append(Event("JUMP", 1.0, n, n))
                self.cool_until = now + self.cooldown_s
                self._num_hist.clear()
            elif self._num_pending is not None:
                old_patch, new_patch = self._num_pending
                if patch is not None and patch.shape == old_patch.shape \
                        and _pattern_change(old_patch, patch) >= 8 \
                        and _pattern_change(new_patch, patch) <= 4:
                    if self.trigger_refresh:          # the new number HELD: a real stack
                        events.append(Event("JUMP", 1.0, n, n))
                    self.cool_until = now + self.cooldown_s
                    self._num_hist.clear()
                self._num_pending = None
            elif self.pending is None and num_change >= 8 and self._num_hist:
                self._num_pending = (self._num_hist[0][1], patch)  # confirm next frame
            elif self._f_pending is not None:
                base, seen_n = self._f_pending
                if fresh_rows is not None and fresh_rows - base >= 2:
                    if seen_n >= 2:                    # held for 3 frames (~33 ms more)
                        if self.trigger_refresh:      # the solid part grew back: renewed
                            events.append(Event("JUMP", 1.0, n, n))
                        self.cool_until = now + self.cooldown_s
                        self._fresh_hist.clear()
                        self._f_pending = None
                    else:
                        self._f_pending = (base, seen_n + 1)
                else:
                    self._f_pending = None
            elif self.pending is None and fresh_jump >= 3:
                self._f_pending = (low_f, 2)           # confirm on the next frame
            elif self.pending is None and fresh_jump >= 2:
                self._f_pending = (low_f, 1)           # small: confirm on the next 2 frames
            elif self.pending is None:
                icon_h = (self._geom[1] - self._geom[6] - 1) if self._geom else 0
                if (n - low >= 2 * need and fresh_rows is not None and icon_h >= 12
                        and fresh_rows >= 0.7 * icon_h):
                    # a big jump that is a complete, solid icon: act right away
                    kind = "APPEAR" if low < max(self.min_jump, 0.2 * n) else "JUMP"
                    if (kind == "APPEAR" and self.trigger_appear) or (kind == "JUMP" and self.trigger_refresh):
                        events.append(Event(kind, 1.0, low, n))
                    self.cool_until = now + self.cooldown_s
                elif n - low >= need or dgt - low_d >= need_d:
                    self.pending = (now, low, low_d)   # jumped: confirm on the next frame
            else:
                _, plow, plow_d = self.pending
                if n - plow >= need or dgt - plow_d >= need_d:   # still up: real
                    kind = "APPEAR" if plow < max(self.min_jump, 0.2 * n) else "JUMP"
                    if (kind == "APPEAR" and self.trigger_appear) or (kind == "JUMP" and self.trigger_refresh):
                        events.append(Event(kind, 1.0, plow, n))
                    self.cool_until = now + self.cooldown_s
                self.pending = None
        self._low_n.push(now, n)
        self._low_d.push(now, dgt)
        self._peak.push(now, n)
        if fresh_rows is not None:
            self._fresh_hist.append((now, fresh_rows))

        box = None
        if n > 0:
            x, y, w, h = cv2.boundingRect(m)
            box = (x, y, w, h)
        present = n >= self.min_jump
        self.absent_run = 0 if present else self.absent_run + 1
        self.dbg = {"purple_px": n, "low_recent": low, "jump": n - low, "need": need, "peak": self.peak,
                    "number_px": dgt, "number_jump": dgt - low_d, "number_change": num_change,
                    "solid_rows": fresh_rows, "solid_jump": fresh_jump}
        fresh = min(1.0, n / max(self.peak, 1))
        return events, Seen(present, float(n), box, fresh)
