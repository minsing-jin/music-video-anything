"""Song analysis: beat grid, sections, vocal and energy curves, mood, and same-recording alignment."""

from __future__ import annotations

from pathlib import Path

import librosa
import numpy as np
from scipy.ndimage import uniform_filter1d
from scipy.signal import fftconvolve

from .lyrics import transcribe_song_lyrics
from .media import extract_pcm_mono, probe_media
from .models import AudioMap, AudioSection, LyricLine, SectionLabel, SongMood


def _segment_song(
    times: np.ndarray,
    level: np.ndarray,
    chroma: np.ndarray,
    timbre: np.ndarray,
    downbeats: list[float],
    duration: float,
) -> tuple[list[float], list[AudioSection]]:
    """Split the song where harmony, timbre and level change together, always on a bar line.

    Returns the energy lifts ("drops", strongest first in time order) and labelled sections.
    """
    bars = [0.0, *[d for d in downbeats if 0.5 < d < duration - 0.5], duration]
    frame_of = np.searchsorted(times, bars)
    n = min(len(times), chroma.shape[1], timbre.shape[1])
    rows = []
    for a, b in zip(frame_of[:-1], frame_of[1:]):
        a, b = min(a, n - 1), max(min(b, n), min(a, n - 1) + 1)
        rows.append(np.concatenate([chroma[:, a:b].mean(1), timbre[:, a:b].mean(1), [level[a:b].mean()]]))
    feats = np.array(rows)
    bar_level = feats[:, -1].copy()
    feats = (feats - feats.mean(0)) / (feats.std(0) + 1e-6)
    feats[:, :12] *= (1 / 12) ** 0.5
    feats[:, 12:25] *= (1 / 13) ** 0.5
    feats[:, 25] *= 1.4

    k = int(np.clip(round(duration / 9.0), 1, max(1, len(rows) // 2)))
    starts = sorted(set(librosa.segment.agglomerative(feats.T, k).tolist())) if k > 1 else [0]
    # A section shorter than two bars is a fill, not a section.
    kept = [0]
    for s in starts[1:]:
        if s - kept[-1] >= 2 and len(rows) - s >= 2:
            kept.append(s)
    spans = list(zip(kept, [*kept[1:], len(rows)]))
    levels = [float(bar_level[a:b].mean()) for a, b in spans]
    # Silence before the first note must not stretch the loudness scale.
    audible = bar_level[bar_level > 0.12]
    low, top = (float(np.percentile(audible, 10)), float(np.percentile(audible, 95))) if audible.size else (0.0, 1.0)
    high = low + 0.60 * (top - low)

    sections: list[AudioSection] = []
    lifts: list[tuple[float, float]] = []
    for i, (a, b) in enumerate(spans):
        rise = levels[i] - levels[i - 1] if i else 0.0
        loud = levels[i] >= high and top - low > 0.05
        label: SectionLabel
        if i == 0 and len(spans) > 1:
            label = "intro"
        elif i == len(spans) - 1 and i > 1 and not loud:
            label = "outro"
        elif loud:
            label = "drop" if rise > 0.08 else "chorus"
        elif i + 1 < len(spans) and levels[i + 1] >= high:
            label = "build"
        elif any(s.label in ("drop", "chorus") for s in sections):
            label = "bridge"
        else:
            label = "verse"
        if loud and i > 0:
            lifts.append((levels[i] + rise, bars[a]))
        sections.append(
            AudioSection(
                label=label,
                start=round(bars[a], 4),
                end=round(bars[b], 4),
                avg_energy=round(min(1.0, levels[i]), 3),
                peak_energy=round(min(1.0, float(bar_level[a:b].max())), 3),
            )
        )
    if not lifts:
        i = int(np.argmax(bar_level[1:])) + 1 if len(bar_level) > 1 else 0
        lifts = [(0.0, bars[i])]
    strongest = sorted(lifts, reverse=True)[:3]
    return sorted(round(t, 4) for _, t in strongest), sections


def _track_beats(y: np.ndarray, duration: float) -> tuple[list[float], float]:
    """Beat times and tempo.

    Autocorrelation tempo is quantized to about 3 BPM, which drifts by more than a beat within a minute,
    so the tempo is read from the phase of the onset signal over the whole song instead.
    """
    sr, hop = 22050, 128
    onset = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    sharp = np.maximum(0.0, onset - uniform_filter1d(onset, size=173))
    if float(sharp.sum()) < 1e-6:
        return [round(float(t), 4) for t in np.arange(0.0, duration, 0.5)], 120.0
    t = np.arange(len(sharp)) * hop / sr

    def pulse(bpm: float) -> float:
        return sum(w * abs(np.dot(sharp, np.exp(-2j * np.pi * h * bpm / 60.0 * t))) for h, w in ((1, 1.0), (2, 0.8), (4, 0.5)))

    step = max(0.05, 6.0 / duration)
    coarse = max(np.arange(75.0, 170.0, step), key=pulse)
    bpm = float(max(np.arange(coarse - step, coarse + step, 0.01), key=pulse))

    _, frames = librosa.beat.beat_track(onset_envelope=onset, sr=sr, hop_length=hop, bpm=bpm, tightness=400, trim=False)
    tracked = librosa.frames_to_time(frames, sr=sr, hop_length=hop)
    period = 60.0 / bpm
    if len(tracked) < 8:
        return [round(float(b), 4) for b in np.arange(0.0, duration, period)], round(bpm, 2)
    # Local line fit removes frame jitter but still follows a band that speeds up or slows down.
    index = np.concatenate([[0], np.cumsum(np.maximum(1, np.round(np.diff(tracked) / period)))])
    beats: list[float] = []
    for k in range(int(index[-1]) + 1):
        near = np.argsort(np.abs(index - k))[:17]
        slope, base = np.polyfit(index[near] - k, tracked[near], 1)
        beats.append(float(base))
    while beats[0] - period >= 0.0:
        beats.insert(0, beats[0] - period)
    while beats[-1] + period < duration - 0.05:
        beats.append(beats[-1] + period)
    return [round(b, 4) for b in beats if 0.0 <= b < duration - 0.04], round(bpm, 2)


def analyze_audio(
    audio_path: str | Path, max_seconds: float | None = None, transcribe_lyrics: bool = False, official_lyrics: str | None = None
) -> AudioMap:
    """Analyze song BPM, beat grid, downbeats, true drops, vocal activity curve, optional lyrics, and sections."""
    p = Path(audio_path).resolve()
    info = probe_media(p)
    duration = float(info.get("format", {}).get("duration", 0.0))
    if max_seconds is not None and duration > max_seconds:
        duration = float(max_seconds)
    if duration <= 0.1:
        raise ValueError(f"Audio duration too short or unreadable: {p}")

    sr = 22050
    hop = 512
    pcm = extract_pcm_mono(p, sample_rate=sr, max_seconds=max_seconds)
    y = np.frombuffer(pcm, dtype=np.float32).copy()
    if y.size == 0:
        raise ValueError(f"No audio samples decoded from {p}")

    duration = round(min(duration, y.size / float(sr)), 4)

    y_harm, y_perc = librosa.effects.hpss(y, margin=1.5)
    onset_env = librosa.onset.onset_strength(y=y_perc, sr=sr, hop_length=hop, aggregate=np.median)
    onset_norm = onset_env / (np.percentile(onset_env, 99) + 1e-9)
    onset_norm = np.clip(onset_norm, 0.0, 2.0)

    rms = librosa.feature.rms(y=y, frame_length=2048, hop_length=hop)[0]
    perc_rms = librosa.feature.rms(y=y_perc, frame_length=2048, hop_length=hop)[0]
    rms_norm = np.clip(rms / (np.percentile(rms, 98) + 1e-9), 0.0, 1.0)
    perc_rms_norm = np.clip(perc_rms / (np.percentile(perc_rms, 98) + 1e-9), 0.0, 1.0)
    times = librosa.frames_to_time(np.arange(rms.size), sr=sr, hop_length=hop)

    S_harm = np.abs(librosa.stft(y_harm, n_fft=2048, hop_length=hop))
    freqs = librosa.fft_frequencies(sr=sr, n_fft=2048)
    vocal_band = (freqs >= 300.0) & (freqs <= 3400.0)
    v_raw = np.mean(S_harm[vocal_band, :], axis=0)
    vocal_norm = np.clip(v_raw / (np.percentile(v_raw, 96) + 1e-9), 0.0, 1.0)

    beats, bpm = _track_beats(y, duration)
    beat_interval = 60.0 / bpm
    chroma = librosa.feature.chroma_stft(S=S_harm**2, sr=sr, n_fft=2048, hop_length=hop)
    timbre = librosa.feature.mfcc(y=y, sr=sr, hop_length=hop, n_mfcc=13)

    # The bar starts on the beat where chords change and the low end hits.
    at = np.clip(np.searchsorted(times, beats), 2, min(chroma.shape[1], onset_norm.size) - 3)
    change = np.array([np.abs(chroma[:, i : i + 8].mean(1) - chroma[:, max(0, i - 8) : i].mean(1)).mean() for i in at])
    accent = np.array([onset_norm[i - 2 : i + 3].max() for i in at])
    weight = change / (change.mean() + 1e-9) + 0.6 * accent / (accent.mean() + 1e-9)
    phase = int(np.argmax([weight[k::4].mean() if len(weight[k::4]) else 0.0 for k in range(4)]))
    downbeats = beats[phase::4]

    comb = 0.55 * rms_norm + 0.45 * perc_rms_norm
    drops, sections = _segment_song(times, comb, chroma, timbre, downbeats, duration)

    curve_n = max(16, int(round(duration * 10)))
    curve_t = np.linspace(0.0, duration, curve_n)
    curve_v = np.interp(curve_t, times, uniform_filter1d(comb, size=9))
    vocal_v = np.interp(curve_t, times[: vocal_norm.size], vocal_norm)

    lyrics: list[LyricLine] = transcribe_song_lyrics(p, max_seconds=duration, official=official_lyrics) if transcribe_lyrics else []

    return AudioMap(
        source_path=str(p),
        duration=duration,
        sample_rate=sr,
        bpm=bpm,
        beat_interval=round(beat_interval, 4),
        beats=beats,
        downbeats=downbeats,
        drops=drops,
        energy_times=[round(float(x), 3) for x in curve_t],
        energy_curve=[round(float(x), 3) for x in curve_v],
        vocal_curve=[round(float(x), 3) for x in vocal_v],
        lyrics=lyrics,
        sections=sections,
        mood=_song_mood(chroma, onset_norm, comb, S_harm, freqs, bpm),
    )


_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def _song_mood(
    chroma: np.ndarray, onset: np.ndarray, loudness: np.ndarray, harmonic: np.ndarray, freqs: np.ndarray, bpm: float
) -> SongMood:
    """Energy from pulse, tempo and sustained level; valence from key mode, tempo and brightness."""
    profile = chroma.mean(axis=1)
    major = max(float(np.corrcoef(np.roll(_MAJOR, k), profile)[0, 1]) for k in range(12))
    minor = max(float(np.corrcoef(np.roll(_MINOR, k), profile)[0, 1]) for k in range(12))
    mode = float(np.clip(0.5 + np.nan_to_num(major - minor) * 2.5, 0.0, 1.0))
    tempo = float(np.clip((bpm - 70.0) / 80.0, 0.0, 1.0))
    pulse = float(np.clip(np.mean(onset) * 2.5, 0.0, 1.0))
    spectrum = harmonic.mean(axis=1)
    bright = float(np.clip((float((spectrum * freqs).sum() / (spectrum.sum() + 1e-9)) - 800.0) / 2200.0, 0.0, 1.0))
    energy = float(np.clip(0.35 * tempo + 0.35 * pulse + 0.30 * float(loudness.mean()), 0.0, 1.0))
    valence = float(np.clip(0.50 * mode + 0.30 * tempo + 0.20 * bright, 0.0, 1.0))
    tags = ["신나는" if energy >= 0.6 else ("잔잔한" if energy < 0.4 else "리듬감 있는"), "밝은" if valence >= 0.55 else ("어두운" if valence < 0.4 else "담담한")]
    return SongMood(energy=round(energy, 3), valence=round(valence, 3), tags=tags)


def find_song_offset(song: str | Path, other: str | Path) -> float | None:
    """Return `t_other - t_song` when both files contain the same recording, else None."""
    sr, hop = 11025, 128

    def onsets(path: str | Path) -> np.ndarray:
        y = np.frombuffer(extract_pcm_mono(path, sample_rate=sr, max_seconds=240.0), dtype=np.float32)
        o = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
        return (o - o.mean()) / (o.std() + 1e-9)

    a, b = onsets(song), onsets(other)
    corr = fftconvolve(b, a[::-1], mode="full")
    lags = np.arange(-len(a) + 1, len(b))
    overlap = np.minimum(len(a), len(b) - lags) - np.maximum(0, -lags)
    score = np.where(overlap >= 6.0 * sr / hop, corr / np.maximum(overlap, 1), 0.0)
    best = int(np.argmax(score))
    # Unrelated songs peak near 0.25; a re-encoded copy of the same recording stays above 0.9.
    return round(float(lags[best]) * hop / sr, 4) if score[best] >= 0.6 else None
