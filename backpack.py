"""
Precise Pause - reads how full your backpack is from the game's Pollen bar.

Bee Swarm Simulator shows a "Pollen" box at the top-middle of the screen:
a grey bar that fills from the left with a coloured bar (green when nearly
empty) as your backpack fills, with "pollen / capacity" written on top.

  * locate():  finds that bar on its own (the grey/coloured bar in the box
               RIGHT of the screen's middle; the Honey box on the left has the
               same grey bar but never fills).
  * read():    how much of the bar is coloured, 0.0 - 1.0.  The bar's grey,
               the white/black numbers and the tan "(+x/sec)" text all have
               almost no colour, the fill is strongly coloured, so only the
               fill is counted.  ~0.1 ms for a 220 x 28 px bar.

The boxes are slightly see-through, so nothing here depends on exact colours.
"""
from __future__ import annotations

from typing import Optional, Tuple

import cv2
import numpy as np

Rect = Tuple[int, int, int, int]       # x, y, w, h (window coordinates)

FILL_SAT = 60        # colour strength (max - min channel) of the fill
FILL_VAL = 90        # ...and brightness
GREY_SAT = 24        # the empty bar: almost no colour,
GREY_LO, GREY_HI = 60, 150   # ...medium-dark grey


def _sat_val(bgr: np.ndarray):
    mx = bgr.max(axis=2)
    mn = bgr.min(axis=2)
    return (mx.astype(np.int16) - mn.astype(np.int16)), mx


def locate(top_bgr: np.ndarray, win_w: int, win_h: int) -> Optional[Rect]:
    """Find the Pollen bar in an image of the top of the game window
    (window coordinates; the image starts at the window's top-left)."""
    if top_bgr is None or top_bgr.size == 0:
        return None
    sat, val = _sat_val(top_bgr)
    grey = (sat < GREY_SAT) & (val >= GREY_LO) & (val <= GREY_HI)
    fill = (sat >= FILL_SAT) & (val >= FILL_VAL)
    m = (grey | fill).astype(np.uint8)
    k, _lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=4)
    best, best_d = None, None
    for i in range(1, k):
        x, y, w, h, area = [int(v) for v in stats[i]]
        if not (0.015 * win_h <= h <= 0.06 * win_h):
            continue
        if w < 0.05 * win_w or w < 4 * h:
            continue
        if y + h / 2 > 0.12 * win_h:
            continue
        if area < 0.6 * w * h:                        # must be a solid bar
            continue
        # the bar's grey part must really be grey (not some sky or wall)
        sub_g = grey[y:y + h, x:x + w]
        sub_f = fill[y:y + h, x:x + w]
        if sub_g.mean() + sub_f.mean() < 0.6:
            continue
        cx = x + w / 2
        if cx <= win_w / 2:                           # Honey box is left of the middle
            continue
        d = cx - win_w / 2
        if best is None or d < best_d:
            best, best_d = (x, y, w, h), d
    return best


def read(bar_bgr: np.ndarray) -> Optional[float]:
    """Backpack fullness 0.0-1.0 from an image of exactly the bar, or None
    if this doesn't look like the bar (a menu covering it, wrong place...)."""
    if bar_bgr is None or bar_bgr.size == 0 or bar_bgr.shape[1] < 10:
        return None
    sat, val = _sat_val(bar_bgr)
    fill = (sat >= FILL_SAT) & (val >= FILL_VAL)
    grey = (sat < GREY_SAT) & (val >= GREY_LO) & (val <= GREY_HI)
    # sanity: the bar is mostly grey or fill (text covers the rest)
    if (fill.mean() + grey.mean()) < 0.45:
        return None
    filled_cols = fill.mean(axis=0) >= 0.25            # the numbers cover the middle rows
    w = filled_cols.size
    n = int(filled_cols.sum())
    if n == 0:
        return 0.0
    # the fill grows from the left: count up to its right end, forgiving
    # small gaps (letters drawn on top of it)
    idx = np.flatnonzero(filled_cols)
    end = int(idx[0])
    for c in idx[1:]:
        if c - end > 8:
            break
        end = int(c)
    return min(1.0, (end + 1) / float(w))
