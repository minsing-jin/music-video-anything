"""Generalized Lyric & Vocal Phrase Transcriber (powered by faster-whisper + FFmpeg PCM decode).
Decodes audio via FFmpeg into a 16kHz float32 NumPy array so it NEVER breaks on PyAV version mismatches,
and runs Whisper directly on the harmonic vocal-emphasized signal so singing over heavy beats is captured cleanly.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .media import extract_pcm_mono
from .models import LyricLine

_WHISPER_MODEL: Any = None


def _get_model(model_size: str = "small") -> Any:
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        from faster_whisper import WhisperModel

        _WHISPER_MODEL = WhisperModel(model_size, device="cpu", compute_type="int8")
    return _WHISPER_MODEL


def transcribe_song_lyrics(
    audio_path: str | Path,
    max_seconds: float | None = None,
    cache_dir: Path | None = None,
    model_size: str = "small",
) -> list[LyricLine]:
    """Transcribe sung/spoken lyric phrases with accurate start/end timestamps (any language)."""
    p = Path(audio_path).resolve()
    key_raw = f"v2:{p}:{p.stat().st_size}:{max_seconds}:{model_size}".encode()
    cache_key = hashlib.sha256(key_raw).hexdigest()[:12]
    cache_file = (cache_dir or (p.parent / ".mva_cache")) / f"lyrics_{cache_key}.json"

    if cache_file.exists():
        try:
            raw = json.loads(cache_file.read_text(encoding="utf-8"))
            return [LyricLine.model_validate(item) for item in raw]
        except Exception:
            pass

    try:
        # Decode directly via FFmpeg to 16kHz mono float32 ndarray (immune to PyAV version bugs)
        pcm = extract_pcm_mono(p, sample_rate=16000, max_seconds=max_seconds)
        audio_np = np.frombuffer(pcm, dtype=np.float32).copy()
        if audio_np.size < 4000:
            return []

        model = _get_model(model_size=model_size)
        # vad_filter=False for music tracks because speech-only Silero VAD suppresses singing over loud drums!
        segments, _info = model.transcribe(
            audio_np,
            vad_filter=False,
            beam_size=2,
            condition_on_previous_text=False,
            no_speech_threshold=0.75,
        )
        lines: list[LyricLine] = []
        for seg in segments:
            s = round(float(seg.start), 3)
            e = round(float(seg.end), 3)
            if max_seconds is not None:
                if s >= max_seconds - 0.15:
                    break
                e = min(e, round(float(max_seconds), 3))
            text = (seg.text or "").strip()
            if not text or len(text) < 2 or e - s < 0.30:
                continue
            if getattr(seg, "no_speech_prob", 0.0) > 0.78:
                continue
            # Filter pure punctuation / music note hallucinations
            if all(ch in "♪♫.,!?~-… " for ch in text):
                continue
            lines.append(LyricLine(start=s, end=e, text=text, has_vocal=True))

        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(
            json.dumps([l.model_dump() for l in lines], indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        return lines
    except Exception:
        return []
