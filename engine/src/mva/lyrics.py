"""Lyric transcription with faster-whisper, word timing, and alignment of pasted official lyrics."""

from __future__ import annotations

import difflib
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from .media import extract_pcm_mono
from .models import LyricLine, LyricWord

MODEL = "large-v3-turbo"
# One on-screen line: a sung phrase, split only when it is too long to read in time.
_MAX_LINE_SECONDS = 3.2
_MAX_LINE_CHARS = 36


@lru_cache(maxsize=1)
def _model(size: str) -> Any:
    from faster_whisper import WhisperModel

    return WhisperModel(size, device="cpu", compute_type="int8")


# Phrases Whisper produces from music without singing: training data was full of video outros.
_OUTRO_PHRASES = ("subscribe", "suscríbete", "구독", "시청해", "thanks for watching", "ご視聴", "订阅", "字幕")


def _heard_words(path: Path, max_seconds: float | None, model_size: str) -> list[LyricWord]:
    """Sung words with times. A word that starts a new Whisper phrase has `text` prefixed with a newline."""
    key = hashlib.sha256(f"v5:{path}:{path.stat().st_size}:{max_seconds}:{model_size}".encode()).hexdigest()[:12]
    cache_file = path.parent / ".mva_cache" / f"words_{key}.json"
    if cache_file.exists():
        return [LyricWord.model_validate(w) for w in json.loads(cache_file.read_text(encoding="utf-8"))]
    # Decoded by FFmpeg because faster-whisper's own PyAV decoder breaks across PyAV versions.
    audio = np.frombuffer(extract_pcm_mono(path, sample_rate=16000, max_seconds=max_seconds), dtype=np.float32).copy()
    words: list[LyricWord] = []
    if audio.size >= 4000:
        # Speech-only VAD drops singing over drums, so it stays off; low-confidence segments are dropped instead.
        segments, _ = _model(model_size).transcribe(audio, vad_filter=False, beam_size=3, condition_on_previous_text=False, word_timestamps=True)
        for seg in segments:
            found = [w for w in seg.words or [] if w.word.strip()]
            if not found or float(np.mean([w.probability for w in found])) < 0.6 or seg.compression_ratio > 2.4:
                continue
            if any(p in seg.text.lower() for p in _OUTRO_PHRASES):
                continue
            phrase = [LyricWord(start=round(w.start, 3), end=round(max(w.end, w.start + 0.05), 3), text=w.word.strip()) for w in found]
            phrase[0].text = "\n" + phrase[0].text
            words += phrase
    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(json.dumps([w.model_dump() for w in words], ensure_ascii=False) + "\n", encoding="utf-8")
    return words


def _phrase_breaks(words: list[LyricWord]) -> tuple[list[LyricWord], set[int]]:
    """Strip the phrase markers from `_heard_words` and return where each phrase starts."""
    starts = {i for i, w in enumerate(words) if w.text.startswith("\n")}
    return [w.model_copy(update={"text": w.text.lstrip("\n")}) for w in words], starts


def _lines(words: list[LyricWord], breaks: set[int] = frozenset(), stretch: float = 1.0) -> list[LyricLine]:
    """Group words into lines at the given breaks, splitting a line that runs longer than `stretch` times the limit."""
    lines: list[LyricLine] = []
    current: list[LyricWord] = []
    for i, w in enumerate(words):
        if current:
            text = " ".join(x.text for x in current)
            # A word with no time of its own (an unheard ad-lib) stays with the words around it.
            squeezed = w.end - w.start < 0.08
            if not squeezed and (
                i in breaks
                or w.end - current[0].start > _MAX_LINE_SECONDS * stretch
                or len(text) + len(w.text) > _MAX_LINE_CHARS
            ):
                lines.append(LyricLine(start=current[0].start, end=current[-1].end, text=text, words=current))
                current = []
        current.append(w)
    if current:
        lines.append(LyricLine(start=current[0].start, end=current[-1].end, text=" ".join(x.text for x in current), words=current))
    # Hold each line a little past its last word, but never into the next line.
    for a, b in zip(lines, lines[1:]):
        a.end = round(min(b.start, a.end + 0.6), 3)
    if lines:
        lines[-1].end = round(lines[-1].end + 0.6, 3)
    return lines


def align_lyrics(heard: list[LyricWord], official: str) -> list[LyricLine]:
    """Put the user's own lyric text on the heard timing.

    Characters of the two texts are matched in order; each official word takes the time of the heard characters it
    matches, and words with no match are spread between their timed neighbours. Line breaks in the pasted text
    become line breaks on screen.
    """
    rows = [r.split() for r in official.splitlines() if r.strip()]
    target = [w for r in rows for w in r]
    if not heard or not target:
        return []
    heard_chars = [(ch, i) for i, w in enumerate(heard) for ch in w.text if ch.isalnum()]
    target_chars = [(ch, j) for j, w in enumerate(target) for ch in w if ch.isalnum()]
    matcher = difflib.SequenceMatcher(None, [c for c, _ in heard_chars], [c for c, _ in target_chars], autojunk=False)
    times: dict[int, list[int]] = {}
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            times.setdefault(target_chars[block.b + k][1], []).append(heard_chars[block.a + k][1])

    spans: list[tuple[float, float] | None] = []
    for j in range(len(target)):
        hit = times.get(j)
        spans.append((heard[min(hit)].start, heard[max(hit)].end) if hit else None)
    known = [j for j, s in enumerate(spans) if s]
    if len(known) < max(2, len(target) // 4):
        # Too little in common: the pasted text is probably for another song or another part of it.
        return []
    for j, span in enumerate(spans):
        if span:
            continue
        before = max((k for k in known if k < j), default=None)
        after = min((k for k in known if k > j), default=None)
        if before is not None and after is not None:
            a, b = spans[before][1], spans[after][0]
            n = after - before
            spans[j] = (a + (b - a) * (j - before - 0.8) / n, a + (b - a) * (j - before) / n)
        elif before is not None:
            # Past the last heard word (the song was cut, or the end was not transcribed): keep the row's pace.
            pace = 0.4
            a = spans[before][1] + (j - before - 1) * pace
            spans[j] = (a, a + pace)

    # A pasted row that was never heard (sung in a part the singer skipped, or a part cut out of this edit) is left
    # out, instead of being squeezed into the gap between its neighbours.
    k = 0
    keep = [True] * len(target)
    for r in rows:
        matched = sum(1 for j in range(k, k + len(r)) if j in times)
        if matched * 3 < len(r):
            keep[k : k + len(r)] = [False] * len(r)
        k += len(r)
    order = [j for j, s in enumerate(spans) if s and keep[j]]
    words = [LyricWord(start=round(spans[j][0], 3), end=round(max(spans[j][1], spans[j][0] + 0.05), 3), text=target[j]) for j in order]
    row_starts, k = set(), 0
    for r in rows:
        row_starts.add(k)
        k += len(r)
    breaks = {n for n, j in enumerate(order) if j in row_starts}
    return _lines(words, breaks, stretch=1.6)


def transcribe_song_lyrics(
    audio_path: str | Path, max_seconds: float | None = None, official: str | None = None, model_size: str = MODEL
) -> list[LyricLine]:
    """On-screen lyric lines for a song. With `official`, the pasted text is shown on the heard timing."""
    words, phrases = _phrase_breaks(_heard_words(Path(audio_path).resolve(), max_seconds, model_size))
    if official:
        aligned = align_lyrics(words, official)
        if aligned:
            return aligned
    return _lines(words, phrases)
