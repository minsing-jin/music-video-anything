"""Shot-boundary detection shared by the reference analyzer, the clip indexer, and the critic."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .media import extract_rgb_frames

CUT_FPS = 30.0
_W, _H = 64, 36
_MIN_SHOT_FRAMES = 5


@dataclass(frozen=True)
class Cut:
    time: float
    pixel_jump: float  # mean absolute frame difference across the cut, 0..1
    palette_jump: float  # colour-histogram distance across the cut, 0..1


def detect_cuts(path: str | Path, max_seconds: float | None = None) -> tuple[list[Cut], float]:
    """Return hard cuts and the decoded duration.

    A cut must stand out from its own neighbourhood, so constant fast motion does not register
    as cutting, and a cut inside a busy passage is still found.
    """
    raw = extract_rgb_frames(path, fps=CUT_FPS, width=_W, height=_H, max_seconds=max_seconds)
    frames = np.frombuffer(raw, dtype=np.uint8)
    n = frames.size // (_W * _H * 3)
    if n < 2:
        return [], n / CUT_FPS
    frames = frames[: n * _W * _H * 3].reshape(n, _H, _W, 3)

    diff = np.zeros(n, dtype=np.float32)
    signed = frames.astype(np.int16)
    diff[1:] = np.abs(signed[1:] - signed[:-1]).mean(axis=(1, 2, 3)) / 255.0

    q = (frames >> 6).astype(np.int32)
    bins = (q[..., 0] * 16 + q[..., 1] * 4 + q[..., 2]).reshape(n, -1)
    hist = np.stack([np.bincount(row, minlength=64) for row in bins]).astype(np.float32) / bins.shape[1]

    cuts: list[Cut] = []
    last = 0
    for i in range(1, n):
        if diff[i] < 0.05 or diff[i] < diff[max(0, i - 3) : i + 4].max():
            continue
        around = np.concatenate([diff[max(0, i - 8) : i], diff[i + 1 : i + 9]])
        local = float(np.median(around)) if around.size else 0.0
        palette = float(np.abs(hist[max(0, i - 3) : i].mean(0) - hist[i : i + 3].mean(0)).sum() / 2.0)
        if diff[i] > 2.5 * local + 0.03 and diff[i] + 0.6 * palette > 0.30 and i - last >= _MIN_SHOT_FRAMES:
            cuts.append(Cut(round(i / CUT_FPS, 4), float(diff[i]), palette))
            last = i
    return cuts, n / CUT_FPS
