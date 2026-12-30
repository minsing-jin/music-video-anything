"""TimelineIR validator. Timeline positions are fixed by the music; only source ranges may be repaired."""

from __future__ import annotations

from pathlib import Path

from .models import ClipIndex, TimelineIR, ValidationReport


def validate_and_repair_timeline(
    timeline: TimelineIR, clip_index: ClipIndex | None = None, strict: bool = False
) -> tuple[TimelineIR, ValidationReport]:
    tl = timeline.model_copy(deep=True)
    errors: list[str] = []
    repairs: list[str] = []
    lengths = {c.clip_id: c.duration for c in clip_index.clips} if clip_index else {}
    frame = 1.0 / tl.fps

    if not tl.segments:
        return tl, ValidationReport(ok=False, errors=["Timeline has zero segments."])

    def problem(message: str) -> None:
        (errors if strict else repairs).append(message)

    cursor = 0.0
    for i, seg in enumerate(tl.segments):
        seg.index = i
        name = f"seg#{i}"
        if not Path(seg.source_path).exists():
            errors.append(f"{name}: missing source file '{seg.source_path}'.")
            continue
        if abs(seg.timeline_in - cursor) > 1e-3:
            problem(f"{name}: starts at {seg.timeline_in:.3f}s, expected {cursor:.3f}s")
            seg.timeline_in = round(cursor, 4)
        if seg.timeline_out - seg.timeline_in < 2 * frame:
            errors.append(f"{name}: shorter than two frames.")
            continue
        seg.duration = round(seg.timeline_out - seg.timeline_in, 4)
        cursor = seg.timeline_out
        if seg.blackout:
            continue

        need = seg.loop_cycle_sec if seg.loop_mode != "none" else seg.duration * seg.speed
        limit = lengths.get(seg.clip_id)
        if abs((seg.src_out - seg.src_in) - need) > frame:
            problem(f"{name}: source range {seg.src_in:.3f}-{seg.src_out:.3f}s does not fill {seg.duration:.3f}s")
            seg.src_out = round(seg.src_in + need, 4)
        if limit is not None and seg.src_out > limit + 1e-3:
            problem(f"{name}: source end {seg.src_out:.3f}s is past the clip end {limit:.3f}s")
            seg.src_in = round(max(0.0, limit - need), 4)
            seg.src_out = round(min(limit, seg.src_in + need), 4)
            if need > limit:
                seg.loop_mode, seg.loop_cycle_sec = "ping_pong", round(seg.src_out - seg.src_in, 4)

    if not errors and abs(cursor - tl.target_duration) > frame:
        problem(f"timeline ends at {cursor:.3f}s, music at {tl.target_duration:.3f}s")
        tl.target_duration = round(cursor, 4)
    tl.segments[0].transition_in = "hard"
    tl.validation_notes = repairs
    return tl, ValidationReport(ok=not errors, errors=errors, repairs=repairs, segment_count=len(tl.segments), total_duration=round(cursor, 4))
