"""FFmpeg / ffprobe low-level utilities shared across analyzer, indexer, and renderer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import numpy as np


class FFmpegError(RuntimeError):
    """Raised when ffmpeg or ffprobe exits non-zero."""


def run_cmd(cmd: list[str], timeout: int = 600) -> subprocess.CompletedProcess[str]:
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
    )
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-1200:]
        raise FFmpegError(f"Command failed ({proc.returncode}): {' '.join(cmd[:6])}...\n{tail}")
    return proc


def probe_media(path: str | Path) -> dict[str, Any]:
    p = str(path)
    proc = run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            p,
        ],
        timeout=60,
    )
    return json.loads(proc.stdout)


def parse_fps(stream: dict[str, Any]) -> float:
    raw = stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "30/1"
    if "/" in raw:
        num_s, den_s = raw.split("/", 1)
        try:
            num, den = float(num_s), float(den_s)
            if den > 0 and num > 0:
                val = num / den
                return round(min(max(val, 10.0), 120.0), 3)
        except ValueError:
            pass
    try:
        return round(float(raw), 3)
    except ValueError:
        return 30.0


def extract_pcm_mono(path: str | Path, sample_rate: int = 22050, max_seconds: float | None = None) -> bytes:
    cmd = ["ffmpeg", "-v", "error", "-i", str(path)]
    if max_seconds is not None:
        cmd += ["-t", f"{max_seconds:.3f}"]
    cmd += [
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-f",
        "f32le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    if proc.returncode != 0:
        raise FFmpegError(f"Failed to decode audio from {path}: {proc.stderr.decode(errors='ignore')[-500:]}")
    return proc.stdout


def extract_rgb_frames(
    path: str | Path,
    fps: float,
    width: int,
    height: int,
    max_seconds: float | None = None,
) -> bytes:
    cmd = ["ffmpeg", "-v", "error", "-i", str(path)]
    if max_seconds is not None:
        cmd += ["-t", f"{max_seconds:.3f}"]
    vf = f"fps={fps:.4f},scale={width}:{height}:flags=fast_bilinear"
    cmd += [
        "-an",
        "-vf",
        vf,
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=240)
    if proc.returncode != 0:
        raise FFmpegError(f"Failed to sample frames from {path}: {proc.stderr.decode(errors='ignore')[-500:]}")
    return proc.stdout


def sample_frames(path: str | Path, fps: float, width: int, height: int, max_seconds: float | None = None) -> np.ndarray:
    """RGB uint8 frames shaped (n, height, width, 3)."""
    raw = np.frombuffer(extract_rgb_frames(path, fps, width, height, max_seconds), dtype=np.uint8)
    size = width * height * 3
    n = raw.size // size
    if n == 0:
        raise FFmpegError(f"No frames decoded from {path}")
    return raw[: n * size].reshape(n, height, width, 3)


def frame_at(path: str | Path, t: float, canvas: int) -> np.ndarray:
    """One RGB frame fitted into the top-left of a square canvas, aspect preserved."""
    vf = f"scale={canvas}:{canvas}:force_original_aspect_ratio=decrease,pad={canvas}:{canvas}:0:0"
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{max(0.0, t):.3f}", "-i", str(path), "-an", "-frames:v", "1", "-vf", vf]
    proc = subprocess.run([*cmd, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], capture_output=True, timeout=60)
    frame = np.frombuffer(proc.stdout, dtype=np.uint8)
    if frame.size != canvas * canvas * 3:
        raise FFmpegError(f"No frame at {t:.2f}s in {path}: {proc.stderr.decode(errors='ignore')[-300:]}")
    return frame.reshape(canvas, canvas, 3)


def save_thumbs(path: str | Path, times: list[float], out_dir: Path, prefix: str, width: int = 240) -> list[Path]:
    """Write one JPEG per timestamp in a single decode pass."""
    if not times:
        return []
    out_dir.mkdir(parents=True, exist_ok=True)
    frames = sorted({int(round(t * 30.0)) for t in times})
    select = "+".join(f"eq(n,{f})" for f in frames)
    run_cmd(
        ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-an", "-vf", f"fps=30,select='{select}',scale={width}:-2",
         "-fps_mode", "vfr", "-q:v", "5", str(out_dir / f"{prefix}_%04d.jpg")]
    )
    written = {f: out_dir / f"{prefix}_{i:04d}.jpg" for i, f in enumerate(frames, start=1)}
    return [written[int(round(t * 30.0))] for t in times]


def resolution_for_aspect(aspect: str, target_long: int = 1280) -> tuple[int, int]:
    """Return even (width, height) dimensions for standard aspect ratios."""
    if aspect == "9:16":
        h = target_long
        w = int(round(h * 9 / 16))
    elif aspect == "1:1":
        w = h = int(round(target_long * 0.75))
    else:
        w = target_long
        h = int(round(w * 9 / 16))
    w -= w % 2
    h -= h % 2
    return w, h
