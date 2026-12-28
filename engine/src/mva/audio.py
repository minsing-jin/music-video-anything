"""High-precision audio analyzer powered by librosa + scipy:
- Trims/ignores leading silence when detecting musical drops (fixes false drop at track start)
- Accurate BPM & beat-grid tracking via librosa percussive onset strength
- True chorus/drop detection using sustained bass/percussive energy contrast + novelty
- Musical section segmentation aligned cleanly to downbeats/beats
"""

from __future__ import annotations

from pathlib import Path
import librosa
import numpy as np
from scipy.ndimage import uniform_filter1d

from .lyrics import transcribe_song_lyrics
from .media import extract_pcm_mono, probe_media
from .models import AudioMap, AudioSection, LyricLine, SectionLabel


def _find_active_music_start(times: np.ndarray, rms: np.ndarray) -> float:
    """Return timestamp where actual music starts (skipping leading silence/fade-in)."""
    above = np.where(rms > 0.12)[0]
    if above.size == 0:
        return 0.0
    return float(times[int(above[0])])


def _detect_true_drops_and_sections(
    times: np.ndarray,
    rms_norm: np.ndarray,
    perc_rms_norm: np.ndarray,
    onset_env: np.ndarray,
    beats: list[float],
    downbeats: list[float],
    duration: float,
) -> tuple[list[float], list[AudioSection]]:
    def snap_beat(t: float, prefer_downbeat: bool = False) -> float:
        pool = downbeats if (prefer_downbeat and downbeats) else beats
        if not pool:
            return round(max(0.0, min(t, duration)), 4)
        return round(min(pool, key=lambda b: abs(b - t)), 4)

    music_start = _find_active_music_start(times, rms_norm)
    # Build 0.5s bins of combined energy (0.55 total RMS + 0.45 percussive/drum RMS)
    n_bins = max(12, min(360, int(round(duration * 2.0))))
    edges = np.linspace(0.0, duration, n_bins + 1)
    bin_dt = duration / n_bins
    comb = 0.55 * rms_norm + 0.45 * perc_rms_norm

    bin_e = np.zeros(n_bins, dtype=np.float32)
    bin_onset = np.zeros(n_bins, dtype=np.float32)
    for i in range(n_bins):
        mask = (times >= edges[i]) & (times < edges[i + 1])
        if np.any(mask):
            bin_e[i] = float(np.mean(comb[mask]))
            bin_onset[i] = float(np.mean(onset_env[mask]))
        elif i > 0:
            bin_e[i] = bin_e[i - 1]

    smooth_e = uniform_filter1d(bin_e, size=max(3, int(round(2.0 / bin_dt))))

    # Score candidate drop timestamps strictly AFTER music has been playing >= max(6s, 18% of track)
    # and BEFORE final 12% so a true late chorus (like Gangnam Style @ ~61-63s in a 72s cut!) is caught.
    min_drop_t = max(music_start + 4.5, duration * 0.22)
    max_drop_t = duration * 0.90 if duration >= 45.0 else duration * 0.78
    win_pre = max(3, int(round(4.0 / bin_dt)))
    win_post = max(3, int(round(5.0 / bin_dt)))

    candidates: list[tuple[float, float]] = []
    for i in range(win_pre, n_bins - 2):
        t = float(edges[i])
        if t < min_drop_t or t > max_drop_t:
            continue
        pre_e = float(np.mean(bin_e[max(0, i - win_pre) : i]))
        post_hi = min(n_bins, i + win_post)
        post_e = float(np.mean(bin_e[i:post_hi]))
        post_onset = float(np.mean(bin_onset[i:post_hi]))
        # Detect a short pre-drop breath/dip (classic EDM/K-pop "pause -> BOOM!" drop signature)
        breath = float(np.min(bin_e[max(0, i - 3) : i + 1]))
        dip_bonus = max(0.0, post_e - breath) * 0.65
        rise = post_e - pre_e
        score = (rise * 1.4 + dip_bonus + post_e * 0.55 + post_onset * 0.25)
        if post_e >= 0.45 and (rise > 0.04 or dip_bonus > 0.14):
            candidates.append((score, t))

    drops: list[float] = []
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        for _sc, t in candidates:
            snapped = snap_beat(t, prefer_downbeat=True)
            if all(abs(snapped - d) > max(10.0, duration * 0.22) for d in drops):
                drops.append(snapped)
            if len(drops) >= 2:
                break
        drops.sort()
    else:
        # Fallback: peak sustained energy window after 25% of track
        lo_i = int(n_bins * 0.25)
        hi_i = max(lo_i + 1, int(n_bins * 0.85))
        peak_i = lo_i + int(np.argmax(smooth_e[lo_i:hi_i]))
        # Back up slightly to the start of that high-energy plateau
        start_i = peak_i
        while start_i > lo_i and smooth_e[start_i - 1] > smooth_e[peak_i] * 0.82:
            start_i -= 1
        drops = [snap_beat(float(edges[start_i]), prefer_downbeat=True)]

    # Pick the primary climax drop (highest sustained post-drop energy)
    def post_energy(t_d: float) -> float:
        m = (times >= t_d) & (times <= min(duration, t_d + 8.0))
        return float(np.mean(comb[m])) if np.any(m) else 0.5

    primary_drop = max(drops, key=post_energy)

    def sec_stats(s: float, e: float) -> tuple[float, float]:
        mask = (times >= s) & (times <= e)
        if not np.any(mask):
            return 0.4, 0.5
        return round(float(np.mean(comb[mask])), 3), round(float(np.max(comb[mask])), 3)

    boundaries: list[tuple[SectionLabel, float, float]] = []
    if duration < 15.0:
        t_drop = min(max(primary_drop, duration * 0.28), duration * 0.62)
        t_outro = snap_beat(duration * 0.86)
        boundaries = [
            ("intro", 0.0, t_drop),
            ("drop", t_drop, max(t_drop + 1.5, t_outro)),
            ("outro", max(t_drop + 1.5, t_outro), duration),
        ]
    elif primary_drop >= duration * 0.68:
        # Late-climax track (e.g., 72s cut of Gangnam Style where true chorus explodes around 60-63s!)
        # Give a real Verse -> Pre-Chorus/Build -> Main Climax Drop arc instead of mislabeling the climax as outro!
        intro_end = snap_beat(max(music_start + 2.0, min(6.5, duration * 0.10)), prefer_downbeat=True)
        pre_chorus = snap_beat(max(intro_end + 8.0, primary_drop - min(18.0, duration * 0.25)), prefer_downbeat=True)
        build_start = snap_beat(max(pre_chorus + 4.0, primary_drop - min(7.5, duration * 0.11)), prefer_downbeat=True)
        outro_start = snap_beat(duration - min(3.5, duration * 0.05))
        boundaries = [
            ("intro", 0.0, intro_end),
            ("verse", intro_end, pre_chorus),
            ("bridge", pre_chorus, build_start),
            ("build", build_start, primary_drop),
            ("drop", primary_drop, max(primary_drop + 2.0, outro_start)),
            ("outro", max(primary_drop + 2.0, outro_start), duration),
        ]
    else:
        intro_end = snap_beat(max(music_start + 2.0, min(primary_drop * 0.35, 6.0)), prefer_downbeat=True)
        build_start = snap_beat(max(intro_end + 2.0, primary_drop - min(6.5, primary_drop * 0.30)), prefer_downbeat=True)
        drop_len = max(8.0, min(22.0, duration * 0.30))
        drop_end = snap_beat(min(duration * 0.80, primary_drop + drop_len), prefer_downbeat=True)
        bridge_end = snap_beat(min(duration * 0.92, drop_end + max(4.0, duration * 0.12)), prefer_downbeat=True)
        boundaries = [
            ("intro", 0.0, intro_end),
            ("verse", intro_end, build_start),
            ("build", build_start, primary_drop),
            ("drop", primary_drop, drop_end),
            ("bridge", drop_end, bridge_end),
            ("outro", bridge_end, duration),
        ]

    sections: list[AudioSection] = []
    for label, s, e in boundaries:
        sc = round(max(0.0, min(s, duration)), 4)
        ec = round(max(0.0, min(e, duration)), 4)
        if ec - sc >= 0.45:
            avg_e, peak_e = sec_stats(sc, ec)
            sections.append(AudioSection(label=label, start=sc, end=ec, avg_energy=avg_e, peak_energy=peak_e))

    if not sections:
        sections.append(AudioSection(label="drop", start=0.0, end=round(duration, 4), avg_energy=0.6, peak_energy=0.9))
    else:
        sections[0].start = 0.0
        for i in range(len(sections) - 1):
            sections[i + 1].start = sections[i].end
        sections[-1].end = round(duration, 4)

    return drops, sections


def analyze_audio(
    audio_path: str | Path,
    max_seconds: float | None = None,
    transcribe_lyrics: bool = False,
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

    tempo_arr, beat_frames = librosa.beat.beat_track(
        onset_envelope=onset_env,
        sr=sr,
        hop_length=hop,
        start_bpm=124.0,
        tightness=100,
    )
    raw_bpm = float(np.atleast_1d(tempo_arr)[0]) if np.size(tempo_arr) else 120.0
    if not np.isfinite(raw_bpm) or raw_bpm <= 1.0:
        raw_bpm = 120.0
    while raw_bpm < 78.0:
        raw_bpm *= 2.0
    while raw_bpm > 172.0:
        raw_bpm /= 2.0
    bpm = round(raw_bpm, 2)

    beat_times = librosa.frames_to_time(beat_frames, sr=sr, hop_length=hop)
    beats = [round(float(t), 4) for t in beat_times if 0.0 <= float(t) < duration - 0.04]

    beat_interval = 60.0 / bpm
    if not beats:
        beats = [round(float(t), 4) for t in np.arange(0.0, duration, beat_interval)]
    else:
        # Back-extrapolate phase-locked beats into quiet intro + forward-fill tail
        prefix: list[float] = []
        t_back = beats[0] - beat_interval
        while t_back >= 0.05:
            prefix.append(round(t_back, 4))
            t_back -= beat_interval
        if prefix:
            beats = list(reversed(prefix)) + beats
        while beats[-1] + beat_interval < duration - 0.05:
            beats.append(round(beats[-1] + beat_interval, 4))
    # Align bar downbeats to strongest 4-beat phase
    best_bar_phase = 0
    best_bar_score = -1.0
    for phase in range(min(4, len(beats))):
        idxs = [int(np.clip(round(b * sr / hop), 0, onset_norm.size - 1)) for b in beats[phase::4]]
        sc = float(np.mean(onset_norm[idxs])) if idxs else 0.0
        if sc > best_bar_score:
            best_bar_score = sc
            best_bar_phase = phase
    downbeats = [b for idx, b in enumerate(beats) if (idx - best_bar_phase) % 4 == 0]

    drops, sections = _detect_true_drops_and_sections(
        times=times,
        rms_norm=rms_norm,
        perc_rms_norm=perc_rms_norm,
        onset_env=onset_norm,
        beats=beats,
        downbeats=downbeats,
        duration=duration,
    )

    curve_n = min(140, max(16, int(round(duration * 2))))
    curve_t = np.linspace(0.0, duration, curve_n)
    comb_curve = 0.55 * rms_norm + 0.45 * perc_rms_norm
    curve_v = np.interp(curve_t, times, comb_curve)
    vocal_v = np.interp(curve_t, times[: vocal_norm.size], vocal_norm)

    lyrics: list[LyricLine] = []
    if transcribe_lyrics:
        lyrics = transcribe_song_lyrics(p, max_seconds=duration)
        for ln in lyrics:
            m = (times >= ln.start) & (times <= ln.end)
            if np.any(m):
                ln.energy = round(float(np.mean(comb_curve[m])), 3)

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
    )
