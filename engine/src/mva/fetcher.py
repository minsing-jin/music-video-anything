"""YouTube / remote URL fetcher powered by yt-dlp (shared by CLI, Agent Skill, and Web UI)."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .media import run_cmd

URL_RE = re.compile(r"^https?://", re.IGNORECASE)


def is_url(value: str | Path | None) -> bool:
    if value is None:
        return False
    return bool(URL_RE.match(str(value).strip()))


def _url_slug(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()[:10]


def fetch_audio_url(url: str, dest_dir: Path, max_seconds: float | None = None) -> Path:
    """Download audio from a YouTube/media URL into dest_dir as WAV."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    slug = _url_slug(url)
    out_wav = dest_dir / f"yt_audio_{slug}.wav"
    if out_wav.exists() and out_wav.stat().st_size > 10_000:
        return out_wav

    raw_tmpl = str(dest_dir / f"yt_audio_{slug}_raw.%(ext)s")
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "-f",
        "bestaudio/best",
        "-o",
        raw_tmpl,
        url.strip(),
    ]
    if max_seconds is not None:
        cmd += ["--download-sections", f"*0-{int(max_seconds) + 2}"]
    run_cmd(cmd, timeout=240)

    candidates = sorted(dest_dir.glob(f"yt_audio_{slug}_raw.*"))
    if not candidates:
        raise FileNotFoundError(f"yt-dlp downloaded no audio for {url}")
    raw_file = candidates[0]

    conv = ["ffmpeg", "-y", "-v", "error", "-i", str(raw_file)]
    if max_seconds is not None:
        conv += ["-t", f"{max_seconds:.2f}"]
    conv += ["-vn", "-ac", "2", "-ar", "44100", str(out_wav)]
    run_cmd(conv, timeout=120)
    raw_file.unlink(missing_ok=True)
    return out_wav


def fetch_video_url(
    url: str,
    dest_dir: Path,
    prefix: str = "yt_clip",
    max_height: int = 720,
    start_sec: float | None = None,
    end_sec: float | None = None,
) -> Path:
    """Download a video (or time range) from YouTube/URL as MP4."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    slug = _url_slug(f"{url}|{start_sec}|{end_sec}")
    out_mp4 = dest_dir / f"{prefix}_{slug}.mp4"
    if out_mp4.exists() and out_mp4.stat().st_size > 10_000:
        return out_mp4

    fmt = f"bv*[height<={max_height}][ext=mp4]+ba[ext=m4a]/b[height<={max_height}][ext=mp4]/b[height<={max_height}]/best"
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "-f",
        fmt,
        "--merge-output-format",
        "mp4",
        "-o",
        str(out_mp4),
    ]
    if start_sec is not None and end_sec is not None and end_sec > start_sec:
        cmd += ["--download-sections", f"*{int(start_sec)}-{int(end_sec)}", "--force-keyframes-at-cuts"]
    cmd.append(url.strip())
    run_cmd(cmd, timeout=240)

    if not out_mp4.exists():
        # Fallback if yt-dlp appended another extension
        matches = sorted(dest_dir.glob(f"{prefix}_{slug}.*"))
        if not matches:
            raise FileNotFoundError(f"yt-dlp downloaded no video for {url}")
        src = matches[0]
        run_cmd(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out_mp4)], timeout=180)
        if src != out_mp4:
            src.unlink(missing_ok=True)
    return out_mp4
