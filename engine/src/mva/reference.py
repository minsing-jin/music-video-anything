"""Reference-video Edit AST extractor (`editast` pattern) + MV_DIRECTION.md generator.

Extracts pure structural editing grammar (cuts, pacing, drop acceleration, transitions,
color palette, motion density) locally on CPU. Never copies reference pixels or audio.
"""

from __future__ import annotations

from pathlib import Path
import numpy as np

from .audio import analyze_audio
from .indexer import _estimate_face_and_shot_size
from .media import extract_rgb_frames, parse_fps, probe_media
from .models import (
    AspectRatio,
    ColorLook,
    ColorTemp,
    EditPattern,
    MotionPreset,
    ReferenceEditAST,
    ReferenceShot,
    ShotRole,
    TransitionType,
)
def _classify_color(rgb_frames: np.ndarray) -> tuple[float, float, ColorTemp, ColorLook]:
    # rgb_frames: (N, H, W, 3) float32 in [0, 1]
    mean_rgb = np.mean(rgb_frames, axis=(0, 1, 2))
    brightness = float(0.299 * mean_rgb[0] + 0.587 * mean_rgb[1] + 0.114 * mean_rgb[2])
    cmax = np.max(rgb_frames, axis=3)
    cmin = np.min(rgb_frames, axis=3)
    sat = np.where(cmax > 1e-5, (cmax - cmin) / (cmax + 1e-5), 0.0)
    avg_sat = float(np.mean(sat))

    warmth = float(mean_rgb[0] - mean_rgb[2])
    if warmth > 0.045:
        temp: ColorTemp = "warm"
    elif warmth < -0.045:
        temp = "cool"
    else:
        temp = "neutral"

    if avg_sat > 0.52:
        look: ColorLook = "vivid_pop"
    elif temp == "warm" and brightness < 0.52:
        look = "warm_film"
    elif temp == "warm" and avg_sat < 0.36:
        look = "vintage_fade"
    elif temp == "cool" and brightness < 0.50:
        look = "cool_noir"
    else:
        look = "neutral"

    return round(brightness, 3), round(avg_sat, 3), temp, look


def analyze_reference_video(video_path: str | Path, max_seconds: float = 90.0) -> ReferenceEditAST:
    """Reverse-engineer a reference video into a structured ReferenceEditAST."""
    p = Path(video_path).resolve()
    info = probe_media(p)
    v_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    a_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not v_streams:
        raise ValueError(f"No video stream in reference file: {p}")

    vs = v_streams[0]
    width = int(vs.get("width", 1920))
    height = int(vs.get("height", 1080))
    fps = parse_fps(vs)
    raw_dur = float(info.get("format", {}).get("duration") or vs.get("duration") or 0.0)
    duration = round(min(raw_dur, max_seconds), 4)
    if duration <= 0.5:
        raise ValueError(f"Reference video too short: {p}")

    ratio = width / max(height, 1)
    if ratio < 0.8:
        aspect: AspectRatio = "9:16"
    elif ratio > 1.25:
        aspect = "16:9"
    else:
        aspect = "1:1"

    # Sample at 6 fps at tiny 96x54 resolution: fast, ~1-2s on CPU for 60s video
    sample_fps = 6.0
    sw, sh = 96, 54
    raw = extract_rgb_frames(p, fps=sample_fps, width=sw, height=sh, max_seconds=duration)
    frame_bytes = sw * sh * 3
    n_frames = len(raw) // frame_bytes
    if n_frames < 4:
        raise ValueError(f"Could not extract enough frames from reference video: {p}")

    frames = np.frombuffer(raw[: n_frames * frame_bytes], dtype=np.uint8).reshape(n_frames, sh, sw, 3).astype(np.float32) / 255.0

    # Compute inter-frame absolute difference + histogram distance for shot cut detection
    diffs = np.mean(np.abs(frames[1:] - frames[:-1]), axis=(1, 2, 3))
    frame_luma = np.mean(frames, axis=(1, 2, 3))

    # Adaptive threshold: robust median + 3.2 * MAD (minimum 0.16)
    med = float(np.median(diffs))
    mad = float(np.median(np.abs(diffs - med))) + 1e-5
    cut_thresh = max(0.15, min(0.38, med + 3.4 * mad))

    cut_indices = [0]
    min_gap_frames = max(2, int(round(sample_fps * 0.35)))
    for i, d in enumerate(diffs, start=1):
        if float(d) >= cut_thresh and (i - cut_indices[-1]) >= min_gap_frames:
            cut_indices.append(i)
    if cut_indices[-1] < n_frames - 2:
        cut_indices.append(n_frames)
    else:
        cut_indices[-1] = n_frames

    # Optional reference audio analysis for beat-hit ratio & drop acceleration
    ref_bpm = 120.0
    ref_beats: list[float] = []
    ref_drops: list[float] = []
    if a_streams:
        try:
            amap = analyze_audio(p, max_seconds=duration)
            ref_bpm = amap.bpm
            ref_beats = amap.beats
            ref_drops = amap.drops
        except Exception:
            pass

    shots: list[ReferenceShot] = []
    trans_counts: dict[str, int] = {"hard": 0, "flash": 0, "dip_black": 0, "dissolve": 0}
    on_beat_hits = 0

    for idx in range(len(cut_indices) - 1):
        f0, f1 = cut_indices[idx], cut_indices[idx + 1]
        t0 = round(f0 / sample_fps, 3)
        t1 = round(min(duration, f1 / sample_fps), 3)
        sdur = round(max(0.25, t1 - t0), 3)
        seg_frames = frames[f0:f1]
        seg_b = float(np.mean(seg_frames))
        cmax = np.max(seg_frames, axis=3)
        cmin = np.min(seg_frames, axis=3)
        seg_s = float(np.mean(np.where(cmax > 1e-5, (cmax - cmin) / (cmax + 1e-5), 0.0)))
        seg_motion = float(np.mean(diffs[f0 : max(f0 + 1, f1 - 1)])) * 3.5 if f1 - f0 > 1 else 0.3
        seg_motion = round(min(1.0, max(0.0, seg_motion)), 3)

        trans: TransitionType = "hard"
        if idx > 0 and f0 < n_frames:
            luma_at = float(frame_luma[f0])
            luma_prev = float(frame_luma[max(0, f0 - 1)])
            if luma_at > 0.86 or luma_prev > 0.86:
                trans = "flash"
            elif luma_at < 0.10 or luma_prev < 0.10:
                trans = "dip_black"
            elif f0 > 1 and float(diffs[f0 - 1]) < cut_thresh * 1.25 and float(diffs[max(0, f0 - 2)]) > med * 1.8:
                trans = "dissolve"
        trans_counts[trans] = trans_counts.get(trans, 0) + 1

        on_beat = False
        if ref_beats and idx > 0:
            nearest = min(abs(t0 - b) for b in ref_beats)
            if nearest <= 0.12:
                on_beat = True
                on_beat_hits += 1

        mid_f = seg_frames[len(seg_frames) // 2]
        f_sc, s_size = _estimate_face_and_shot_size(mid_f)
        if seg_motion >= 0.42:
            s_role: ShotRole = "dance_rhythm"
        elif f_sc >= 0.42 or s_size == "closeup":
            s_role = "performer_vocal"
        elif s_size == "wide":
            s_role = "establishing_wide"
        else:
            s_role = "reaction_cutaway"
        ref_bi = 60.0 / max(ref_bpm, 60.0)
        shot_beats = round(max(0.5, sdur / ref_bi), 2)
        shots.append(
            ReferenceShot(
                shot_index=idx,
                start=t0,
                end=t1,
                duration=sdur,
                beats=shot_beats,
                avg_brightness=round(seg_b, 3),
                avg_saturation=round(seg_s, 3),
                motion_score=seg_motion,
                shot_role=s_role,
                shot_size=s_size,
                transition_in=trans,
                on_beat=on_beat,
            )
        )
    shot_durs = [s.duration for s in shots]
    median_shot = round(float(np.median(shot_durs)), 3) if shot_durs else 1.8
    min_shot = round(float(np.min(shot_durs)), 3) if shot_durs else 0.5
    max_shot = round(float(np.max(shot_durs)), 3) if shot_durs else 4.0
    cuts_per_min = round((len(shots) / max(duration, 1.0)) * 60.0, 1)
    cut_on_beat_ratio = round(on_beat_hits / max(1, len(shots) - 1), 3) if ref_beats else 0.82
    opening_hold = round(shots[0].duration, 3) if shots else 3.0

    # Measure pacing acceleration after first drop (or midpoint)
    pivot = ref_drops[0] if ref_drops else duration * 0.42
    before_cuts = [s for s in shots if s.end <= pivot + 0.2]
    after_cuts = [s for s in shots if s.start >= pivot - 0.2]
    rate_before = len(before_cuts) / max(pivot, 1.0)
    rate_after = len(after_cuts) / max(duration - pivot, 1.0)
    drop_accel = round(min(4.0, max(1.0, rate_after / max(rate_before, 0.15))), 2)

    avg_b, avg_s, color_temp, preferred_look = _classify_color(frames)
    total_t = max(1, sum(trans_counts.values()))
    trans_mix = {k: round(v / total_t, 3) for k, v in trans_counts.items() if v > 0}

    # Camera static by default (`none`) to respect original footage — never force jittery fake zoom!
    motion_style: MotionPreset = "none"
    beat_unit = 60.0 / max(ref_bpm, 60.0)
    beats_per_shot = max(0.5, round((median_shot / beat_unit) * 2) / 2)

    patterns = [
        EditPattern(
            rule_id="p1",
            kind="cut_every_n_beats",
            description=f"Median shot lasts {median_shot:.2f}s (~{beats_per_shot:g} beats at {ref_bpm:.0f} BPM).",
            value=beats_per_shot,
        ),
        EditPattern(
            rule_id="p2",
            kind="pacing_accelerates_at_drop",
            description=f"Editing pace shifts {drop_accel:.2f}x after the drop/midpoint ({rate_before:.2f} -> {rate_after:.2f} cuts/sec).",
            value=drop_accel,
        ),
        EditPattern(
            rule_id="p3",
            kind="opening_hook",
            description=f"Opening shot holds for {opening_hold:.2f}s before the first cut.",
            value=opening_hold,
        ),
        EditPattern(
            rule_id="p4",
            kind="color_grammar",
            description=f"Color tone is {color_temp} (look={preferred_look}, sat={avg_s:.2f}, luma={avg_b:.2f}).",
            value=preferred_look,
        ),
    ]

    return ReferenceEditAST(
        source_name=p.name,
        source_path=str(p),
        is_preset=False,
        duration=duration,
        fps=fps,
        aspect=aspect,
        bpm=ref_bpm,
        median_shot_sec=median_shot,
        min_shot_sec=min_shot,
        max_shot_sec=max_shot,
        cuts_per_min=cuts_per_min,
        cut_on_beat_ratio=cut_on_beat_ratio,
        drop_acceleration_ratio=drop_accel,
        opening_hold_sec=opening_hold,
        preferred_look=preferred_look,
        color_temp=color_temp,
        avg_saturation=avg_s,
        avg_brightness=avg_b,
        transition_mix=trans_mix,
        motion_style=motion_style,
        shots=shots,
        patterns=patterns,
    )


def render_direction_markdown(ast: ReferenceEditAST) -> str:
    """Write human- and agent-readable MV_DIRECTION.md from an Edit AST (zero copied pixels)."""
    lines = [
        f"# MV_DIRECTION — {ast.source_name}",
        "",
        "> Extracted structural editing grammar only. No frames, footage, or audio are copied from the reference.",
        "",
        "## 1. Rhythm & Pacing Metrics",
        f"- **Aspect / FPS**: `{ast.aspect}` @ `{ast.fps} fps`",
        f"- **Reference BPM**: `{ast.bpm:.1f}`",
        f"- **Cutting Density**: `{ast.cuts_per_min:.1f} cuts/min` (median shot `{ast.median_shot_sec:.2f}s`, range `{ast.min_shot_sec:.2f}s..{ast.max_shot_sec:.2f}s`)",
        f"- **Opening Hook Hold**: `{ast.opening_hold_sec:.2f}s`",
        f"- **Drop Pacing Acceleration**: `{ast.drop_acceleration_ratio:.2f}x`",
        f"- **Cut-on-Beat Ratio**: `{ast.cut_on_beat_ratio * 100:.0f}%`",
        "",
        "## 2. Visual Look & Transitions",
        f"- **Preferred Color Look**: `{ast.preferred_look}` (`{ast.color_temp}` tone, brightness `{ast.avg_brightness:.2f}`, saturation `{ast.avg_saturation:.2f}`)",
        f"- **Camera Motion Style**: `{ast.motion_style}`",
        "- **Transition Mix**: " + ", ".join(f"`{k}` {v * 100:.0f}%" for k, v in ast.transition_mix.items()),
        "",
        "## 3. Inferred Directing Rules (Patterns)",
    ]
    for pat in ast.patterns:
        lines.append(f"- **{pat.rule_id} (`{pat.kind}`)**: {pat.description}")

    lines += [
        "",
        "## 4. Application Instructions for the Director Agent",
        "1. Lock every cut boundary to the target song's beat grid (`audio_map.json`).",
        f"2. Hold the opening shot near `{ast.opening_hold_sec:.1f}s` to establish mood before accelerating.",
        f"3. Increase cut density by ~`{ast.drop_acceleration_ratio:.1f}x` at the song's primary drop/chorus.",
        "4. Never reuse the same source clip back-to-back; spread selections across the entire clip library.",
    ]
    return "\n".join(lines) + "\n"
def render_video_md_blueprint(ast: ReferenceEditAST) -> str:
    """Emit a layered, open VIDEO.md shot-by-shot replication blueprint (inspired by JuneYaooo/rea-video).
    Agents and the deterministic 1:1 blueprint director read this layer by layer without copying reference pixels.
    """
    role_counts: dict[str, int] = {}
    size_counts: dict[str, int] = {}
    for s in ast.shots:
        role_counts[s.shot_role] = role_counts.get(s.shot_role, 0) + 1
        size_counts[s.shot_size] = size_counts.get(s.shot_size, 0) + 1

    lines = [
        f"# VIDEO.md — Shot-by-Shot Replication Blueprint: {ast.source_name}",
        "",
        "## Layer 1 · Overview",
        f"- **Duration**: `{ast.duration:.2f}s` | **Aspect**: `{ast.aspect}` | **FPS**: `{ast.fps}` | **BPM**: `{ast.bpm:.1f}`",
        f"- **Total Shots**: `{len(ast.shots)}` (`{ast.cuts_per_min:.1f} cuts/min`, median `{ast.median_shot_sec:.2f}s`, range `{ast.min_shot_sec:.2f}s..{ast.max_shot_sec:.2f}s`)",
        f"- **Color Grammar**: `{ast.preferred_look}` (`{ast.color_temp}`, luma `{ast.avg_brightness:.2f}`, sat `{ast.avg_saturation:.2f}`)",
        "- **Role Distribution**: " + (", ".join(f"`{k}` ×{v}" for k, v in sorted(role_counts.items())) or "preset"),
        "- **Shot-Size Distribution**: " + (", ".join(f"`{k}` ×{v}" for k, v in sorted(size_counts.items())) or "preset"),
        "",
        "## Layer 2 · Inferred Editing Rules",
    ]
    for pat in ast.patterns:
        lines.append(f"- `{pat.rule_id}` (`{pat.kind}`): {pat.description}")

    lines += [
        "",
        "## Layer 3 · Shot-by-Shot Blueprint (1:1 Replication Table)",
        "",
        "| Shot | Time | Dur | Beats | Role | Scale | Motion | Luma | Trans | On-Beat |",
        "|---:|---|---:|---:|---|---|---:|---:|---|---:|",
    ]
    for s in ast.shots:
        lines.append(
            f"| `S{s.shot_index + 1:03d}` | {s.start:.2f}–{s.end:.2f}s | {s.duration:.2f}s | {s.beats:.1f}b | "
            f"`{s.shot_role}` | `{s.shot_size}` | {s.motion_score:.2f} | {s.avg_brightness:.2f} | "
            f"`{s.transition_in}` | {'✓' if s.on_beat else '·'} |"
        )
    if not ast.shots:
        lines.append("| — | preset mode (no explicit reference shots) | — | — | — | — | — | — | — | — |")
    lines.append("")
    return "\n".join(lines) + "\n"
