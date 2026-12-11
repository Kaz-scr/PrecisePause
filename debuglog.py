"""
Precise Pause - detection logger.

Writes, in the background (never slows down a pause):
  debug/detections.log          one line per pause and per track found/lost
  debug/<time>_<KIND>.png       BEFORE / AFTER picture of the buff bar for every pause,
                                with the buff boxed and the numbers that triggered it
  debug/clip_<time>/*.png       F9 "record 10 s": annotated buff-bar frames
Old pictures are deleted automatically so the folder never grows too big.
"""
from __future__ import annotations

import queue
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Tuple

import cv2
import numpy as np

SCALE = 3
GREEN, RED, YELLOW, WHITE, GREY = (80, 220, 80), (60, 60, 240), (40, 220, 240), (245, 245, 245), (150, 150, 150)


def _crop_around(strip_bgr: np.ndarray, box: Optional[Tuple[int, int, int, int]], pitch: int = 38):
    """Part of the buff bar around the buff (a few slots each side)."""
    h, w = strip_bgr.shape[:2]
    if box is None:
        x0, x1 = 0, min(w, 12 * pitch)
    else:
        x0 = max(0, box[0] - 4 * pitch)
        x1 = min(w, box[0] + box[2] + 4 * pitch)
    return strip_bgr[:, x0:x1].copy(), x0


def annotate(strip_bgr: np.ndarray, box, label: str, colour, lines=(), pitch: int = 38) -> np.ndarray:
    crop, x0 = _crop_around(strip_bgr, box, pitch)
    big = cv2.resize(crop, (crop.shape[1] * SCALE, crop.shape[0] * SCALE), interpolation=cv2.INTER_NEAREST)
    if box is not None:
        x, y, bw, bh = box
        p0 = ((x - x0) * SCALE, y * SCALE)
        p1 = ((x - x0 + bw) * SCALE - 1, (y + bh) * SCALE - 1)
        cv2.rectangle(big, p0, p1, colour, 2)
    head_h = 26 + 20 * len(lines)
    head = np.full((head_h, big.shape[1], 3), 24, np.uint8)
    cv2.putText(head, label, (8, 19), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colour, 1, cv2.LINE_AA)
    for i, t in enumerate(lines):
        cv2.putText(head, t, (8, 40 + 20 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.5, WHITE, 1, cv2.LINE_AA)
    return np.vstack([head, big])


def _stack(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    w = max(a.shape[1], b.shape[1])
    pad = lambda m: np.hstack([m, np.zeros((m.shape[0], w - m.shape[1], 3), np.uint8)]) if m.shape[1] < w else m
    sep = np.full((6, w, 3), 70, np.uint8)
    return np.vstack([pad(a), sep, pad(b)])


class DebugLog:
    def __init__(self, folder: Path, enabled: bool = True, keep: int = 300):
        self.folder = folder
        self.enabled = enabled
        self.keep = keep
        self.q: "queue.Queue" = queue.Queue(maxsize=400)
        self._clip_until = 0.0
        self._clip_dir: Optional[Path] = None
        self._clip_n = 0
        threading.Thread(target=self._worker, daemon=True).start()

    # ---- called from the scanning thread (cheap: just queues work) ------- #
    def text(self, msg: str) -> None:
        if self.enabled:
            self._put(("text", f"{datetime.now():%Y-%m-%d %H:%M:%S.%f}"[:-3] + "  " + msg))

    def event(self, kind: str, before, after, box, info: dict, pitch: int = 38) -> None:
        if not self.enabled or after is None:
            return
        self._put(("event", kind, None if before is None else before.copy(), after.copy(),
                   box, dict(info), pitch, datetime.now()))

    def start_clip(self, seconds: float = 10.0) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        self._clip_dir = self.folder / f"clip_{datetime.now():%Y%m%d_%H%M%S}"
        self._clip_dir.mkdir(parents=True, exist_ok=True)
        self._clip_n = 0
        self._clip_until = time.time() + seconds
        self.text(f"RECORDING {seconds:g}s debug clip -> {self._clip_dir.name}")
        return self._clip_dir

    @property
    def recording(self) -> bool:
        return time.time() < self._clip_until

    def clip_frame(self, strip, box, info: dict, pitch: int = 38) -> None:
        if not self.recording or self._clip_dir is None:
            return
        self._clip_n += 1
        if self._clip_n % 2:                       # every 2nd frame (~30 per second)
            return
        self._put(("clip", self._clip_dir, self._clip_n, strip.copy(), box, dict(info), pitch, datetime.now()))

    def _put(self, item) -> None:
        try:
            self.q.put_nowait(item)
        except queue.Full:
            pass

    # ---- background writer ----------------------------------------------- #
    def _worker(self) -> None:
        while True:
            item = self.q.get()
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if item[0] == "text":
                    with open(self.folder / "detections.log", "a", encoding="utf-8") as f:
                        f.write(item[1] + "\n")
                elif item[0] == "event":
                    self._write_event(*item[1:])
                elif item[0] == "clip":
                    self._write_clip(*item[1:])
            except Exception:
                pass

    @staticmethod
    def _fmt(info: dict):
        if "purple_px" in info:
            return [f"purple px now {info.get('purple_px')}   lowest in last 0.35 s {info.get('low_recent')}   "
                    f"jump {info.get('jump')} (needed {info.get('need')})",
                    f"pause key sent {info.get('latency_ms', 0):.1f} ms after the frame was captured"]
        return [f"match {info.get('score', 0):.2f}   shape {info.get('shape', 0):.2f}   "
                f"timer left {info.get('fresh', 0):.0%}   stack-number change {info.get('digits', 0)} px",
                f"buff at x={info.get('x', '?')} y={info.get('y', '?')}   "
                f"pause key sent {info.get('latency_ms', 0):.1f} ms after the frame was captured"]

    def _write_event(self, kind, before, after, box, info, pitch, when) -> None:
        stamp = f"{when:%Y%m%d_%H%M%S_%f}"[:-3]
        title = {"APPEAR": "BUFF APPEARED", "STACK": "BUFF STACKED", "REFRESH": "BUFF RENEWED"}.get(kind, kind)
        after_img = annotate(after, box, f"AFTER  -  {title}  ->  PAUSED   ({when:%H:%M:%S.%f}"[:-3] + ")",
                             GREEN, self._fmt(info), pitch)
        if before is not None:
            before_img = annotate(before, info.get("before_box"), "BEFORE  (just before the change)", GREY, (), pitch)
            img = _stack(before_img, after_img)
        else:
            img = after_img
        cv2.imwrite(str(self.folder / f"{stamp}_{kind}.png"), img)
        with open(self.folder / "detections.log", "a", encoding="utf-8") as f:
            f.write(f"{when:%Y-%m-%d %H:%M:%S.%f}"[:-3] + f"  PAUSE  {kind:<7}  " +
                    "  ".join(f"{k}={v}" for k, v in info.items() if k != "before_box") +
                    f"  image={stamp}_{kind}.png\n")
        self._prune()

    def _write_clip(self, folder, n, strip, box, info, pitch, when) -> None:
        label = f"{when:%H:%M:%S.%f}"[:-3] + ("   TRACKING" if box is not None else "   no buff tracked")
        img = annotate(strip, box, label, YELLOW if box is not None else RED, self._fmt(info)[:1], pitch)
        cv2.imwrite(str(folder / f"{n:05d}.png"), img)

    def _prune(self) -> None:
        pics = sorted(self.folder.glob("*.png"))
        for p in pics[:-self.keep]:
            try:
                p.unlink()
            except OSError:
                pass
        # keep the text log small too: start a new one past 2 MB
        log_ = self.folder / "detections.log"
        try:
            if log_.exists() and log_.stat().st_size > 2_000_000:
                old = self.folder / "detections.old.log"
                if old.exists():
                    old.unlink()
                log_.rename(old)
        except OSError:
            pass
