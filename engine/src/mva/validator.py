"""Deterministic TimelineIR validator & auto-repairer (zero hallucinated timecodes)."""

from __future__ import annotations

from pathlib import Path

from .models import ClipIndex, IndexedClip, TimelineIR, ValidationReport


def validate_and_repair_timeline(
    timeline: TimelineIR,
    clip_index: ClipIndex | None = None,
    strict: bool = False,
) -> tuple[TimelineIR, ValidationReport]:
    """Enforce hard invariants so FFmpeg & NLE exports never crash or drift."""
    tl = timeline.model_copy(deep=True)
    errors: list[str] = []
    warnings: list[str] = []
    repairs: list[str] = []

    clip_map: dict[str, IndexedClip] = {c.clip_id: c for c in (clip_index.clips if clip_index else [])}

    if not tl.segments:
        errors.append("Timeline has zero segments.")
        return tl, ValidationReport(ok=False, errors=errors)

    cursor = 0.0
    prev_clip_id: str | None = None

    for idx, seg in enumerate(tl.segments):
        seg.index = idx
        clip_meta = clip_map.get(seg.clip_id)

        if not Path(seg.source_path).exists():
            errors.append(f"Segment #{idx}: missing source file '{seg.source_path}'.")
            continue

        max_src = clip_meta.duration if clip_meta else max(seg.src_out, seg.duration + 0.1)
        safe_max = max(0.3, max_src - 0.03)

        # Clamp source in/out into real clip duration
        if seg.src_in < 0.0:
            repairs.append(f"seg#{idx}: clamped negative src_in {seg.src_in:.3f} -> 0.0")
            seg.src_in = 0.0
        if seg.src_out > safe_max:
            msg = f"seg#{idx}: src_out {seg.src_out:.3f}s exceeds source duration {max_src:.3f}s"
            if strict:
                errors.append(msg)
            else:
                seg.src_out = round(safe_max, 4)
                if seg.src_out - seg.src_in < 0.25:
                    seg.src_in = round(max(0.0, seg.src_out - min(seg.duration, safe_max)), 4)
                repairs.append(f"{msg} -> clamped to [{seg.src_in:.3f}, {seg.src_out:.3f}]")

        src_span = round(seg.src_out - seg.src_in, 4)
        if src_span < 0.25:
            msg = f"seg#{idx}: source span too short ({src_span:.3f}s < 0.25s)"
            if strict:
                errors.append(msg)
            else:
                seg.src_in = 0.0
                seg.src_out = round(min(safe_max, max(0.25, seg.duration)), 4)
                src_span = round(seg.src_out - seg.src_in, 4)
                repairs.append(f"{msg} -> reset to [0.0, {seg.src_out:.3f}]")

        seg.duration = src_span
        seg.timeline_in = round(cursor, 4)
        seg.timeline_out = round(cursor + seg.duration, 4)
        cursor = seg.timeline_out

        # Guard transition duration against xfade failure
        if idx == 0:
            if seg.transition_in != "hard" or seg.transition_dur > 0:
                seg.transition_in = "hard"
                seg.transition_dur = 0.0
        else:
            prev_dur = tl.segments[idx - 1].duration
            max_tdur = round(min(prev_dur, seg.duration) * 0.35, 3)
            if seg.transition_in == "hard":
                seg.transition_dur = 0.0
            else:
                desired = seg.transition_dur if seg.transition_dur > 0 else (0.14 if seg.transition_in == "flash" else 0.28)
                if desired > max_tdur:
                    if max_tdur < 0.08:
                        seg.transition_in = "hard"
                        seg.transition_dur = 0.0
                        repairs.append(f"seg#{idx}: dropped transition (adjacent clip too short)")
                    else:
                        seg.transition_dur = max_tdur
                        repairs.append(f"seg#{idx}: clamped transition_dur -> {max_tdur:.3f}s")
                else:
                    seg.transition_dur = round(desired, 3)

        if prev_clip_id == seg.clip_id and len(clip_map) > 1:
            warnings.append(f"seg#{idx}: back-to-back reuse of clip {seg.clip_id}")
        prev_clip_id = seg.clip_id

    tl.target_duration = round(cursor, 4)
    tl.validation_notes = repairs + warnings

    unique_clips = len({s.clip_id for s in tl.segments})
    beat_ratio = round(sum(1 for s in tl.segments if s.beat_aligned) / max(1, len(tl.segments)), 3)

    report = ValidationReport(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        repairs=repairs,
        segment_count=len(tl.segments),
        total_duration=tl.target_duration,
        unique_clips_used=unique_clips,
        beat_aligned_ratio=beat_ratio,
    )
    return tl, report
