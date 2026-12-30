"""Lyric transcription with faster-whisper, cached next to the song."""

from __future__ import annotations

import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from .media import extract_pcm_mono
from .models import LyricLine

MODEL = "large-v3-turbo"


@lru_cache(maxsize=1)
def _model(size: str) -> Any:
    from faster_whisper import WhisperModel

    return WhisperModel(size, device="cpu", compute_type="int8")


def transcribe_song_lyrics(audio_path: str | Path, max_seconds: float | None = None, model_size: str = MODEL) -> list[LyricLine]:
    """Sung or spoken lines with start and end times, in the song's own language."""
    p = Path(audio_path).resolve()
    key = hashlib.sha256(f"v3:{p}:{p.stat().st_size}:{max_seconds}:{model_size}".encode()).hexdigest()[:12]
    cache_file = p.parent / ".mva_cache" / f"lyrics_{key}.json"
    if cache_file.exists():
        return [LyricLine.model_validate(item) for item in json.loads(cache_file.read_text(encoding="utf-8"))]

    # Decoded by FFmpeg because faster-whisper's own PyAV decoder breaks across PyAV versions.
    audio = np.frombuffer(extract_pcm_mono(p, sample_rate=16000, max_seconds=max_seconds), dtype=np.float32).copy()
    if audio.size < 4000:
        return []
    # Speech-only VAD drops singing over drums, so it stays off; low-confidence lines are dropped instead.
    segments, _ = _model(model_size).transcribe(
        audio, vad_filter=False, beam_size=3, condition_on_previous_text=False, word_timestamps=True
    )
    lines: list[LyricLine] = []
    for seg in segments:
        words = seg.words or []
        text = (seg.text or "").strip()
        if not words or not any(ch.isalnum() for ch in text):
            continue
        if float(np.mean([w.probability for w in words])) < 0.6 or seg.compression_ratio > 2.4:
            continue
        start, end = round(float(words[0].start), 3), round(float(words[-1].end), 3)
        if end - start >= 0.3:
            lines.append(LyricLine(start=start, end=end, text=text))

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps([ln.model_dump() for ln in lines], indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return lines
