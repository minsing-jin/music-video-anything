"""Reference-video analysis: exact shots, recurring scene groups, mood, palette, and music.

Only measurements are stored. Reference pixels and audio never enter the output edit.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .audio import analyze_audio
from .media import frame_at, parse_fps, probe_media, sample_frames
from .models import (
    AspectRatio,
    ColorLook,
    ColorTemp,
    EditPattern,
    FaceBox,
    Palette,
    ReferenceEditAST,
    ReferenceGroup,
    ReferenceShot,
    TransitionType,
)
from .shots import detect_cuts
from .vision import FACE_INPUT, axis_scores, cluster, detect_faces, embed_images, pack

SCENE_DISTANCE = 0.10
_SAMPLE_FPS = 10.0


def measure_palette(frames: np.ndarray) -> Palette:
    """Palette of RGB uint8 frames shaped (..., 3)."""
    px = frames.reshape(-1, 3).astype(np.float32) / 255.0
    luma = px @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    hi, lo = px.max(1), px.min(1)
    return Palette(
        rgb=[round(float(v), 4) for v in px.mean(0)],
        contrast=round(float(luma.std()), 4),
        saturation=round(float(np.mean((hi - lo) / (hi + 1e-3))), 4),
    )


def palette_luma(p: Palette) -> float:
    return 0.299 * p.rgb[0] + 0.587 * p.rgb[1] + 0.114 * p.rgb[2]


def group_label(index: int) -> str:
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def faces_at(path: str | Path, t: float, width: int, height: int, min_score: float = 0.6) -> list[FaceBox]:
    scale = FACE_INPUT / max(width, height)
    w, h = width * scale, height * scale
    found = detect_faces(frame_at(path, t, FACE_INPUT), min_score)
    return [FaceBox(cx=(f.x + f.w / 2) / w, cy=(f.y + f.h / 2) / h, h=f.h / h) for f in found]


def face_box(path: str | Path, t: float, width: int, height: int) -> FaceBox | None:
    """The subject's face: large enough to matter, and not a misdetection taller than the frame."""
    return max((f for f in faces_at(path, t, width, height) if 0.07 <= f.h <= 0.95), key=lambda f: f.h, default=None)


def _classify_look(palette: Palette) -> tuple[ColorTemp, ColorLook]:
    warmth = palette.rgb[0] - palette.rgb[2]
    temp: ColorTemp = "warm" if warmth > 0.045 else ("cool" if warmth < -0.045 else "neutral")
    luma = palette_luma(palette)
    if palette.saturation > 0.52:
        return temp, "vivid_pop"
    if temp == "warm":
        return temp, "warm_film" if luma < 0.52 else "vintage_fade"
    return temp, "cool_noir" if temp == "cool" and luma < 0.50 else "neutral"


def analyze_reference_video(video_path: str | Path, max_seconds: float = 240.0) -> ReferenceEditAST:
    p = Path(video_path).resolve()
    info = probe_media(p)
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"No video stream in reference file: {p}")
    width, height = int(video.get("width", 1920)), int(video.get("height", 1080))
    ratio = width / max(height, 1)
    aspect: AspectRatio = "9:16" if ratio < 0.8 else ("16:9" if ratio > 1.25 else "1:1")

    cuts, duration = detect_cuts(p, max_seconds=max_seconds)
    if duration <= 0.5:
        raise ValueError(f"Reference video too short: {p}")
    audio = None
    if any(s.get("codec_type") == "audio" for s in info.get("streams", [])):
        audio = analyze_audio(p, max_seconds=duration)

    frames = sample_frames(p, _SAMPLE_FPS, 224, 224, max_seconds=duration)
    luma = frames.mean(axis=(1, 2, 3)) / 255.0

    def picks(a: float, b: float) -> np.ndarray:
        idx = np.round((a + np.array([0.2, 0.5, 0.8]) * (b - a)) * _SAMPLE_FPS).astype(int)
        return np.unique(np.clip(idx, 0, len(frames) - 1))

    bounds = [0.0, *[c.time for c in cuts], duration]
    spans = list(zip(bounds[:-1], bounds[1:]))
    chosen = [picks(a, b) for a, b in spans]
    flat = embed_images([frames[i] for idx in chosen for i in idx])
    vectors: list[np.ndarray] = []
    k = 0
    for idx in chosen:
        v = flat[k : k + len(idx)].mean(0)
        vectors.append(v / (np.linalg.norm(v) + 1e-9))
        k += len(idx)

    # Low-frame-rate animation and camera flashes look like cuts between nearly identical frames. They are one shot.
    merged: list[tuple[float, float, np.ndarray]] = [(*spans[0], vectors[0])]
    for cut, span, vec in zip(cuts, spans[1:], vectors[1:]):
        a, _, prev = merged[-1]
        if cut.pixel_jump < 0.20 and float(prev @ vec) > 0.93:
            merged[-1] = (a, span[1], prev)
        else:
            merged.append((*span, vec))

    emb = np.stack([m[2] for m in merged])
    labels = cluster(emb, SCENE_DISTANCE)
    axes = axis_scores(emb)
    beats = np.array(audio.beats) if audio and audio.beats else np.zeros(0)

    shots: list[ReferenceShot] = []
    for i, (a, b, vec) in enumerate(merged):
        lo, hi = int(a * _SAMPLE_FPS), max(int(a * _SAMPLE_FPS) + 1, int(b * _SAMPLE_FPS))
        part = frames[lo : min(hi, len(frames))]
        if len(part) == 0:
            part = frames[-1:]
        steps = np.abs(part[1:].astype(np.int16) - part[:-1].astype(np.int16)).mean((1, 2, 3)) if len(part) > 1 else np.zeros(1)
        transition: TransitionType = "hard"
        if i > 0:
            near = luma[max(0, lo - 1) : lo + 2]
            transition = "flash" if near.max() > 0.90 else ("dip_black" if near.min() < 0.03 else "hard")
        palette = measure_palette(part[:: max(1, len(part) // 6)])
        shots.append(
            ReferenceShot(
                shot_index=i,
                start=round(a, 4),
                end=round(b, 4),
                group=group_label(int(labels[i])),
                is_black=palette_luma(palette) < 0.035,
                vocal=_curve_mean(audio.energy_times, audio.vocal_curve, a, b) if audio else 0.0,
                transition_in=transition,
                on_beat=bool(beats.size and i > 0 and np.abs(beats - a).min() <= 0.08),
                motion=round(float(np.median(steps)) / 255.0, 5),
                energy=float(axes["energy"][i]),
                valence=float(axes["valence"][i]),
                closeness=float(axes["closeness"][i]),
                face=face_box(p, (a + b) / 2, width, height),
                palette=palette,
                embedding=pack(vec),
            )
        )

    groups = [
        ReferenceGroup(id=g, shot_count=sum(s.group == g for s in shots), screen_time=round(sum(s.duration for s in shots if s.group == g), 3))
        for g in dict.fromkeys(s.group for s in shots if not s.is_black)
    ]
    durations = np.array([s.duration for s in shots])
    overall = measure_palette(frames[:: max(1, len(frames) // 60)])
    temp, look = _classify_look(overall)
    bpm = audio.bpm if audio else 120.0
    pivot = audio.drops[0] if audio and audio.drops else duration * 0.42
    before = sum(s.start < pivot for s in shots) / max(pivot, 1.0)
    after = sum(s.start >= pivot for s in shots) / max(duration - pivot, 1.0)
    accel = round(float(np.clip(after / max(before, 0.05), 0.25, 4.0)), 2)
    median = round(float(np.median(durations)), 3)
    mix = {t: round(sum(s.transition_in == t for s in shots) / len(shots), 3) for t in ("hard", "flash", "dip_black")}

    return ReferenceEditAST(
        source_name=p.name,
        source_path=str(p),
        duration=round(duration, 4),
        fps=parse_fps(video),
        aspect=aspect,
        bpm=bpm,
        median_shot_sec=median,
        min_shot_sec=round(float(durations.min()), 3),
        max_shot_sec=round(float(durations.max()), 3),
        cuts_per_min=round(len(shots) / duration * 60.0, 1),
        cut_on_beat_ratio=round(sum(s.on_beat for s in shots) / max(1, len(shots) - 1), 3),
        drop_acceleration_ratio=accel,
        opening_hold_sec=round(shots[0].duration, 3),
        preferred_look=look,
        color_temp=temp,
        avg_saturation=overall.saturation,
        avg_brightness=round(palette_luma(overall), 3),
        transition_mix={k: v for k, v in mix.items() if v > 0},
        shots=shots,
        groups=groups,
        patterns=[
            EditPattern(rule_id="p1", kind="cut_every_n_beats", value=round(median * bpm / 60.0, 2), description=f"Median shot lasts {median:.2f}s ({median * bpm / 60.0:.1f} beats at {bpm:.0f} BPM)."),
            EditPattern(rule_id="p2", kind="pace_after_drop", value=accel, description=f"Cut rate changes {accel:.2f}x after {pivot:.1f}s."),
            EditPattern(rule_id="p3", kind="scene_rotation", value=float(len(groups)), description=f"{len(groups)} recurring scenes rotate as {' '.join(_run_order(shots)[:24])}."),
            EditPattern(rule_id="p4", kind="color_grammar", value=look, description=f"{temp} palette, saturation {overall.saturation:.2f}, luma {palette_luma(overall):.2f}."),
        ],
        audio=audio,
    )


def _curve_mean(times: list[float], values: list[float], a: float, b: float) -> float:
    return round(float(np.interp(np.linspace(a, b, 8), times, values).mean()), 3) if times else 0.0


def _run_order(shots: list[ReferenceShot]) -> list[str]:
    order: list[str] = []
    for s in shots:
        if not s.is_black and (not order or order[-1] != s.group):
            order.append(s.group)
    return order


def render_direction_markdown(ast: ReferenceEditAST) -> str:
    """Human- and agent-readable summary. Shot table included when a real reference was analyzed."""
    lines = [
        f"# MV_DIRECTION: {ast.source_name}",
        "",
        "Measurements only. No frames, footage, or audio are copied from the reference.",
        "",
        f"- Aspect `{ast.aspect}`, `{ast.bpm:.1f}` BPM, `{ast.duration:.1f}s`",
        f"- `{ast.cuts_per_min:.1f}` cuts/min, median shot `{ast.median_shot_sec:.2f}s`, range `{ast.min_shot_sec:.2f}s` to `{ast.max_shot_sec:.2f}s`",
        f"- Opening hold `{ast.opening_hold_sec:.2f}s`, look `{ast.preferred_look}` (`{ast.color_temp}`)",
        "- Transitions: " + ", ".join(f"`{k}` {v * 100:.0f}%" for k, v in ast.transition_mix.items()),
        "",
        "## Rules",
        *[f"- `{p.kind}`: {p.description}" for p in ast.patterns],
        "",
    ]
    if ast.shots:
        lines += [
            "## Scene groups",
            "",
            "| Group | Shots | Screen time |",
            "|---|---:|---:|",
            *[f"| {g.id} | {g.shot_count} | {g.screen_time:.1f}s |" for g in ast.groups],
            "",
            "## Shots",
            "",
            "| # | Time | Dur | Group | Motion | Vocal | On beat | In |",
            "|---:|---|---:|---|---:|---:|---|---|",
            *[
                f"| {s.shot_index + 1} | {s.start:.2f}-{s.end:.2f}s | {s.duration:.2f}s | {'black' if s.is_black else s.group} "
                f"| {s.motion:.3f} | {s.vocal:.2f} | {'yes' if s.on_beat else 'no'} | {s.transition_in} |"
                for s in ast.shots
            ],
            "",
        ]
    return "\n".join(lines)
