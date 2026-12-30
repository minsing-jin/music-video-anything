"""Measures the rendered MP4 against the plan, the song, and the reference.

There is deliberately no composite score. Earlier versions reported 98/100 on edits that felt wrong, because
most points came from labels the director had written itself. These numbers come from decoded output frames;
whether the edit feels right is still a human judgement.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .indexer import detect_clean_crop
from .media import sample_frames
from .models import AudioMap, CriticReport, ReferenceEditAST, TimelineIR
from .reference import measure_palette
from .vision import embed_images, rank01

_FPS = 30.0


def _correlation(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.corrcoef(a, b)[0, 1]) if len(a) >= 4 and a.std() > 1e-9 and b.std() > 1e-9 else 0.0


def _audit_sheet(timeline: TimelineIR, frames: np.ndarray, reference: np.ndarray | None, ref_fps: float, out: Path) -> None:
    """Pairs of reference frame (top) and output frame (bottom) for up to 24 cuts."""
    shown = [s for s in timeline.segments if not s.blackout]
    picks = [shown[i] for i in np.unique(np.linspace(0, len(shown) - 1, min(24, len(shown))).astype(int))]
    tw, th, cols = 192, 108, 8
    row_h = th * (2 if reference is not None else 1) + 16
    sheet = Image.new("RGB", (cols * tw, row_h * -(-len(picks) // cols)), (12, 12, 14))
    draw = ImageDraw.Draw(sheet)

    def tile(frame: np.ndarray, x: int, y: int) -> None:
        im = Image.fromarray(frame)
        im.thumbnail((tw, th))
        sheet.paste(im, (x + (tw - im.width) // 2, y))

    for i, s in enumerate(picks):
        x, y = i % cols * tw, i // cols * row_h
        if reference is not None and s.ref_start is not None and s.ref_end is not None:
            tile(reference[min(len(reference) - 1, int((s.ref_start + s.ref_end) / 2 * ref_fps))], x, y)
        tile(frames[min(len(frames) - 1, int((s.timeline_in + s.timeline_out) / 2 * _FPS))], x, y + row_h - th - 16)
        draw.text((x + 3, y + row_h - 14), f"{s.timeline_in:.1f}s {s.ref_group} {s.clip_id} {s.section}", fill=(235, 235, 235))
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=86)


def critique_rendered_mv(
    mp4_path: str | Path,
    timeline: TimelineIR,
    audio_map: AudioMap,
    ref_ast: ReferenceEditAST,
    audit_sheet_out: str | Path | None = None,
) -> CriticReport:
    tall = timeline.height > timeline.width
    w, h = (108, 192) if tall else (192, 108)
    frames = sample_frames(mp4_path, _FPS, w, h)
    signed = frames.astype(np.int16)
    diff = np.concatenate([[0.0], np.abs(signed[1:] - signed[:-1]).mean((1, 2, 3)) / 255.0])
    del signed
    failures: list[str] = []
    metrics: dict[str, float] = {}

    planned = np.array([round(s.timeline_in * _FPS) for s in timeline.segments[1:]])
    if planned.size:
        lags = []
        for f in planned:
            lo, hi = max(1, f - 4), min(len(diff), f + 5)
            around = np.median(diff[max(1, f - 12) : f + 13])
            if hi > lo and diff[lo:hi].max() > 1.8 * around + 0.01:
                lags.append(lo + int(np.argmax(diff[lo:hi])) - f)
        metrics["cuts_visible_ratio"] = round(len(lags) / len(planned), 3)
        metrics["cut_drift_frames_p90"] = round(float(np.percentile(np.abs(lags), 90)), 2) if lags else 0.0
        if len(lags) >= 3 and metrics["cut_drift_frames_p90"] > 1.0:
            failures.append(f"Cuts drift from the plan by {metrics['cut_drift_frames_p90']:.0f} frames.")
    metrics["cuts_on_beat_ratio"] = round(float(np.mean([s.beat_aligned for s in timeline.segments])), 3)

    # Movement inside shots, with the cuts themselves removed.
    inner = diff.copy()
    for f in planned:
        inner[max(0, f - 1) : f + 2] = np.nan
    live = [s for s in timeline.segments if not s.blackout and s.duration >= 0.3]
    level = np.array([np.nanmean(inner[int(s.timeline_in * _FPS) + 1 : max(int(s.timeline_in * _FPS) + 3, int(s.timeline_out * _FPS))]) for s in live])
    level = np.nan_to_num(level)
    loud = np.array([np.interp(np.linspace(s.timeline_in, s.timeline_out, 8), audio_map.energy_times, audio_map.energy_curve).mean() for s in live])
    metrics["motion_follows_song"] = round(_correlation(rank01(level), rank01(loud)), 3)

    # Do movements land on beats? 1.0 means no better than a random grid.
    clean = np.nan_to_num(inner)
    accent = np.clip(np.concatenate([[0.0], clean[:-1] - clean[1:]]), 0.0, None)
    beat_frames = np.array([round(b * _FPS) for b in audio_map.beats if b < timeline.target_duration - 0.2])
    if beat_frames.size >= 8:
        period = audio_map.beat_interval * _FPS

        # Frames next to a cut say nothing about movement inside the shot, so they are left out on and off the beat.
        cut_frames = planned if planned.size else np.array([-100])

        def on_grid(shift: float) -> float:
            at = np.round(beat_frames + shift).astype(int)
            free = [a for a in at if 3 <= a < len(accent) - 1 and np.abs(cut_frames - a).min() > 3]
            return float(np.mean([accent[a - 1 : a + 2].max() for a in free])) if free else 0.0

        off = np.mean([on_grid(period * k / 8) for k in range(2, 7)])
        metrics["movement_on_beat_x"] = round(on_grid(0.0) / (float(off) + 1e-6), 2)

    freezes = sum(
        1 for s in live if s.duration >= 0.8 and s.loop_mode == "none" and np.nanmax(inner[int(s.timeline_in * _FPS) + 2 : int(s.timeline_out * _FPS) - 1]) < 1e-4
    )
    metrics["frozen_shots"] = float(freezes)
    if freezes:
        failures.append(f"{freezes} shots are frozen.")
    # Judged shot by shot: averaged over the whole video, a bar in one clip disappears behind the others.
    barred = 0.0
    for s in live:
        a, b = int(s.timeline_in * _FPS), int(s.timeline_out * _FPS)
        box = detect_clean_crop(frames[a : max(a + 1, b) : max(1, (b - a) // 8)])
        if box.w < 0.96 or box.h < 0.96:
            barred += s.duration
    metrics["screen_time_with_bars"] = round(barred / timeline.target_duration, 3)
    if metrics["screen_time_with_bars"] > 0.05:
        failures.append(f"Black bars or a chat column are visible for {metrics['screen_time_with_bars']:.0%} of the video.")

    reference: np.ndarray | None = None
    ref_fps = 5.0
    mirrored = [s for s in live if s.ref_start is not None and s.ref_end is not None]
    if ref_ast.source_path and Path(ref_ast.source_path).exists() and mirrored:
        reference = sample_frames(ref_ast.source_path, ref_fps, w, h, max_seconds=ref_ast.duration)
        ref_frames = [reference[min(len(reference) - 1, int((s.ref_start + s.ref_end) / 2 * ref_fps))] for s in mirrored]
        out_frames = [frames[min(len(frames) - 1, int((s.timeline_in + s.timeline_out) / 2 * _FPS))] for s in mirrored]
        shots = {s.shot_index: s for s in ref_ast.shots}
        out_level = np.array([level[live.index(s)] for s in mirrored])
        metrics["motion_follows_reference"] = round(_correlation(rank01(out_level), rank01([shots[s.ref_shot_index].motion for s in mirrored])), 3)
        a, b = embed_images(ref_frames), embed_images(out_frames)
        matched = float((a * b).sum(1).mean())
        metrics["image_similarity_vs_shuffled"] = round(matched - float((a @ b.T).mean()), 4)
        gap = [np.abs(np.array(measure_palette(r).rgb) - np.array(measure_palette(o).rgb)).mean() for r, o in zip(ref_frames, out_frames)]
        metrics["color_gap"] = round(float(np.mean(gap)), 3)
        # Same reference scene, same actor: the share of each group's time played by its lead clip.
        total = sum(s.duration for s in mirrored)
        lead = 0.0
        for g in {s.ref_group for s in mirrored}:
            mine: dict[str, float] = {}
            for s in mirrored:
                if s.ref_group == g:
                    mine[s.clip_id] = mine.get(s.clip_id, 0.0) + s.duration
            lead += max(mine.values())
        metrics["casting_consistency"] = round(lead / total, 3)

    sheet: str | None = None
    if audit_sheet_out:
        _audit_sheet(timeline, frames, reference, ref_fps, Path(audit_sheet_out))
        sheet = str(audit_sheet_out)
    return CriticReport(ok=not failures, failures=failures, metrics=metrics, audit_sheet_path=sheet)


_MEANING = {
    "cuts_visible_ratio": "planned cuts that are visible in the MP4",
    "cut_drift_frames_p90": "distance between planned and rendered cut, frames",
    "cuts_on_beat_ratio": "cuts within 60 ms of a beat or half beat",
    "motion_follows_song": "rank correlation of on-screen motion and song energy, -1 to 1",
    "movement_on_beat_x": "movement landing on beats vs. off beats, 1.0 = chance",
    "frozen_shots": "shots with no movement at all",
    "screen_time_with_bars": "share of the video showing black bars or a chat column",
    "motion_follows_reference": "rank correlation of motion with the mirrored reference shots, -1 to 1",
    "image_similarity_vs_shuffled": "how much closer each shot is to its own reference shot than to the others",
    "color_gap": "mean RGB distance to the mirrored reference shot, 0 to 1",
    "casting_consistency": "share of each reference scene's time played by one clip",
}


def render_critic_markdown(reports: dict[str, CriticReport]) -> str:
    lines = ["# CRITIC_REPORT", "", "Measured on decoded output frames. No overall score; watch the video to judge the feel.", ""]
    lines += ["| Metric | " + " | ".join(reports) + " | Meaning |", "|---|" + "---:|" * len(reports) + "---|"]
    for key, meaning in _MEANING.items():
        if any(key in r.metrics for r in reports.values()):
            lines.append(f"| `{key}` | " + " | ".join(str(r.metrics.get(key, "-")) for r in reports.values()) + f" | {meaning} |")
    lines.append("")
    for name, r in reports.items():
        lines.append(f"- `{name}`: " + ("no defects found" if r.ok else "; ".join(r.failures)))
    return "\n".join(lines) + "\n"
