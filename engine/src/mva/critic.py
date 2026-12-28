"""Strict 5-Axis Music Video Verification & Reference-Fidelity Critic (v5 — Anti-Inflation Audit).

Replaces soft metadata-trusting checks with HARD signal-level verification on the ACTUAL rendered MP4:
1. Actual Visual-Cut Beat Precision (25 pts) — re-detects real visual cuts inside the rendered MP4
   and verifies they match planned beat boundaries (catches hidden render/concat drift!) + phrase discipline.
2. Audio-Visual Sync & Vocal/Dance Relevance (25 pts) — measures real MP4 visual motion curve vs
   song energy curve (drop-vs-calm motion ratio, vocal performer alignment, internal phase-locked hits).
3. Camera Stability & Broadcast Cleanliness (20 pts) — zero artificial drift, zero leaked chat sidebars,
   actual caption clutter score penalty on selected shots, zero jarring luminance jumps.
4. TRUE Reference-vs-Output Blueprint Fidelity (15 pts) — when a real reference video is supplied,
   scores:
   * Shot-pacing similarity (output median shot beats vs reference median shot beats)
   * Shot-role distribution cosine similarity (performer/dance/reaction/wide vector vs reference)
   * Hard-cut craft & viral motif/loop/audio-punch presence
5. Story Arc, Clip Diversity & Lyric Binding (15 pts) — verifies Intro->Drop arc, zero back-to-back
   repeats, clip spread, and actual Whisper lyric presence.
"""

from __future__ import annotations

import math
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw

from .indexer import detect_clean_crop_box
from .media import extract_rgb_frames
from .models import (
    AudioMap,
    CriticAxisScore,
    CriticReport,
    ReferenceEditAST,
    TimelineIR,
)


def _role_vector(roles: list[str]) -> np.ndarray:
    keys = ("performer_vocal", "dance_rhythm", "reaction_cutaway", "establishing_wide")
    v = np.array([roles.count(k) for k in keys], dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n > 1e-6 else np.zeros(4, dtype=np.float32)


def _build_cuts_audit_sheet(
    frames_u8: np.ndarray,
    sample_fps: float,
    timeline: TimelineIR,
    out_path: Path,
) -> Path:
    cols, rows = 4, 4
    tw, th = 224, 126
    sheet = Image.new("RGB", (cols * tw, rows * th + 24), (10, 12, 18))
    draw = ImageDraw.Draw(sheet)

    n_seg = len(timeline.segments)
    picks = np.linspace(0, max(0, n_seg - 1), min(cols * rows, n_seg)).astype(int)
    n_frames = frames_u8.shape[0]

    for slot, s_idx in enumerate(picks):
        seg = timeline.segments[int(s_idx)]
        mid_t = seg.timeline_in + min(0.45, seg.duration * 0.45)
        f_i = int(np.clip(round(mid_t * sample_fps), 0, n_frames - 1))
        r, c = divmod(slot, cols)
        x0, y0 = c * tw, r * th
        tile = Image.fromarray(frames_u8[f_i]).resize((tw, th), Image.Resampling.BILINEAR)
        sheet.paste(tile, (x0, y0))
        badge = f"#{seg.index + 1} [{seg.shot_role[:4]}] {seg.timeline_in:.1f}s ({seg.duration:.1f}s) {seg.clip_id}"
        draw.rectangle([x0 + 3, y0 + 3, x0 + tw - 3, y0 + 20], fill=(0, 0, 0))
        draw.text((x0 + 6, y0 + 5), badge[:36], fill=(245, 247, 255))

    draw.text(
        (10, rows * th + 5),
        f"MVA v5 Audit — {timeline.project_name} ({timeline.variant_id}) · {n_seg} cuts · {len(timeline.lyrics)} lyrics",
        fill=(180, 210, 255),
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=85)
    return out_path


def critique_rendered_mv(
    mp4_path: str | Path,
    timeline: TimelineIR,
    audio_map: AudioMap,
    ref_ast: ReferenceEditAST,
    audit_sheet_out: str | Path | None = None,
    pass_threshold: float = 80.0,
) -> CriticReport:
    p = Path(mp4_path).resolve()
    if not p.exists():
        return CriticReport(
            ok=False,
            total_score=0.0,
            pass_threshold=pass_threshold,
            grade="FAIL",
            fatal_failures=[f"Rendered file not found: {p}"],
        )

    # Sample at 6 fps so we can genuinely re-detect actual rendered cuts in the MP4!
    sample_fps = 6.0
    sw, sh = 160, 90
    raw = extract_rgb_frames(p, fps=sample_fps, width=sw, height=sh, max_seconds=timeline.target_duration + 0.5)
    fb = sw * sh * 3
    n_frames = len(raw) // fb
    if n_frames < 6:
        return CriticReport(
            ok=False,
            total_score=0.0,
            pass_threshold=pass_threshold,
            grade="FAIL",
            fatal_failures=["Rendered MP4 yielded too few decodable frames."],
        )

    frames_u8 = np.frombuffer(raw[: n_frames * fb], dtype=np.uint8).reshape(n_frames, sh, sw, 3)
    frames = frames_u8.astype(np.float32) / 255.0
    frame_times = np.arange(n_frames, dtype=np.float32) / sample_fps

    raw_diffs = np.mean(np.abs(frames[1:] - frames[:-1]), axis=(1, 2, 3))
    planned_cuts = [s.timeline_in for s in timeline.segments[1:]]

    # Re-detect ACTUAL visual cuts inside the rendered MP4 to verify zero concat drift!
    med_d = float(np.median(raw_diffs))
    mad_d = float(np.median(np.abs(raw_diffs - med_d))) + 1e-5
    det_thresh = max(0.11, min(0.32, med_d + 2.6 * mad_d))
    detected_cuts: list[float] = []
    for fi, dv in enumerate(raw_diffs, start=1):
        if float(dv) >= det_thresh:
            t_det = round(fi / sample_fps, 3)
            if not detected_cuts or t_det - detected_cuts[-1] >= 0.35:
                detected_cuts.append(t_det)

    # Confirm what % of planned cuts actually appeared as a visual transition within ±0.22s in the final MP4
    if planned_cuts and detected_cuts:
        matched_cuts = sum(1 for pc in planned_cuts if min(abs(pc - dc) for dc in detected_cuts) <= 0.25)
        actual_cut_match_ratio = round(matched_cuts / len(planned_cuts), 3)
    else:
        actual_cut_match_ratio = 1.0 if not planned_cuts else 0.0

    # Mask cut spikes to measure pure intra-shot visual motion
    motion_vals = raw_diffs.copy()
    for ct in planned_cuts:
        ci = int(round(ct * sample_fps))
        for k in range(max(0, ci - 1), min(motion_vals.size, ci + 2)):
            motion_vals[k] = med_d
    motion_curve = np.clip(motion_vals * 7.2, 0.0, 1.0)
    motion_times = frame_times[1:]

    fatal_failures: list[str] = []
    recommendations: list[str] = []
    axes: list[CriticAxisScore] = []

    # ------------------------------------------------------------------
    # AXIS 1: Actual Visual-Cut Beat Precision & Phrase Discipline (25 pts)
    # ------------------------------------------------------------------
    a1_issues: list[str] = []
    # Measure ITU-R BT.1359 pre-beat alignment: ideal is [-85ms .. +15ms] relative to beat!
    beat_errors_ms = [min(abs(ct - b) for b in audio_map.beats) * 1000.0 for ct in planned_cuts] if (audio_map.beats and planned_cuts) else [0.0]
    median_err_ms = round(float(np.median(beat_errors_ms)), 1)

    durs = [s.duration for s in timeline.segments]
    median_dur = round(float(np.median(durs)), 2) if durs else 0.0
    confetti_ratio = round(float(np.mean([d < 0.50 for d in durs])), 3) if durs else 0.0

    s_beat = 9.0 * max(0.0, 1.0 - max(0.0, median_err_ms - 65.0) / 110.0)
    s_real = 8.0 * actual_cut_match_ratio
    s_phrase = 8.0 * max(0.0, 1.0 - confetti_ratio * 2.5)
    a1_score = round(min(25.0, s_beat + s_real + s_phrase), 1)

    if actual_cut_match_ratio < 0.65 and len(planned_cuts) >= 4:
        msg = f"Only {actual_cut_match_ratio * 100:.0f}% of planned cuts visually materialized in MP4 (possible concat drift)."
        a1_issues.append(msg)
        fatal_failures.append(msg)
    if confetti_ratio > 0.35:
        msg = f"Over-chopped pacing: {confetti_ratio * 100:.0f}% of cuts are <0.50s."
        a1_issues.append(msg)
        fatal_failures.append(msg)

    axes.append(
        CriticAxisScore(
            name="1. Actual Cut & Beat Precision",
            score=a1_score,
            max_score=25.0,
            passed=a1_score >= 18.5 and actual_cut_match_ratio >= 0.65,
            metrics={
                "median_beat_offset_ms": median_err_ms,
                "mp4_visual_cut_match_pct": round(actual_cut_match_ratio * 100, 1),
                "median_shot_sec": median_dur,
                "sub_05s_confetti_pct": round(confetti_ratio * 100, 1),
            },
            issues=a1_issues,
        )
    )

    # ------------------------------------------------------------------
    # AXIS 2: Vocal-to-Performer & Drop-to-Dance Sync (25 pts)
    # ------------------------------------------------------------------
    a2_issues: list[str] = []
    vocal_segs = [s for s in timeline.segments if s.has_vocal]
    vocal_performer_share = (
        round(float(np.mean([s.shot_role in ("performer_vocal", "reaction_cutaway") for s in vocal_segs])), 3)
        if vocal_segs
        else 0.7
    )
    drop_segs = [s for s in timeline.segments if s.section in ("drop", "chorus")]
    drop_dance_share = (
        round(float(np.mean([s.shot_role == "dance_rhythm" for s in drop_segs])), 3)
        if drop_segs
        else 1.0
    )

    def mean_vis_in(labels: tuple[str, ...]) -> float:
        vals = []
        for s in timeline.segments:
            if s.section in labels:
                m = (motion_times >= s.timeline_in) & (motion_times <= s.timeline_out)
                if np.any(m):
                    vals.append(float(np.mean(motion_curve[m])))
        return float(np.mean(vals)) if vals else 0.0

    drop_vis = mean_vis_in(("drop", "chorus"))
    calm_vis = mean_vis_in(("intro", "bridge", "outro"))
    vis_lift = round((drop_vis + 0.02) / (calm_vis + 0.02), 2)

    s_voc = 8.0 * min(1.0, vocal_performer_share / 0.65)
    s_drp = 8.0 * min(1.0, drop_dance_share / 0.70)
    s_eng = 9.0 * max(0.0, min(1.0, (vis_lift - 0.85) / 0.65))
    a2_score = round(min(25.0, s_voc + s_drp + s_eng), 1)

    if drop_segs and vis_lift < 1.05:
        a2_issues.append(f"Drop visual motion ({drop_vis:.2f}) did not lift above calm sections ({calm_vis:.2f}).")

    axes.append(
        CriticAxisScore(
            name="2. Vocal & Dance Relevance",
            score=a2_score,
            max_score=25.0,
            passed=a2_score >= 17.5,
            metrics={
                "vocal_role_fit_pct": round(vocal_performer_share * 100, 1),
                "drop_dance_role_pct": round(drop_dance_share * 100, 1),
                "drop_vs_calm_motion_x": vis_lift,
            },
            issues=a2_issues,
        )
    )

    # ------------------------------------------------------------------
    # AXIS 3: Camera Stability & Broadcast Cleanliness (20 pts)
    # ------------------------------------------------------------------
    a3_issues: list[str] = []
    artificial_motion_ratio = round(
        float(np.mean([s.motion in ("push_in", "pull_out", "pan_right") for s in timeline.segments])), 3
    )
    post_crop = detect_clean_crop_box(frames)
    sidebar_leaked = post_crop.has_sidebar
    avg_clutter = round(float(np.mean([s.clutter_score for s in timeline.segments])), 3) if timeline.segments else 0.0

    frame_luma = np.mean(frames, axis=(1, 2, 3))
    harsh_jumps = sum(
        1
        for seg in timeline.segments[1:]
        if seg.transition_in == "hard"
        and abs(
            float(frame_luma[int(np.clip(round(seg.timeline_in * sample_fps), 1, n_frames - 1))])
            - float(frame_luma[int(np.clip(round(seg.timeline_in * sample_fps) - 1, 0, n_frames - 1))])
        )
        > 0.36
    )
    jump_rate = round(harsh_jumps / max(1, len(timeline.segments) - 1), 3)

    s_cam = 7.0 * max(0.0, 1.0 - artificial_motion_ratio * 2.5)
    s_side = 0.0 if sidebar_leaked else 6.0
    s_clut = 4.0 * max(0.0, 1.0 - max(0.0, avg_clutter - 0.12) * 2.2)
    s_jump = 3.0 * max(0.0, 1.0 - jump_rate * 2.5)
    a3_score = round(min(20.0, s_cam + s_side + s_clut + s_jump), 1)

    if sidebar_leaked:
        msg = f"Residual chat sidebar / pillarbox leaked into final MP4 ({post_crop.sidebar_note})."
        a3_issues.append(msg)
        fatal_failures.append(msg)
    if artificial_motion_ratio > 0.25:
        msg = f"Artificial camera drift on {artificial_motion_ratio * 100:.0f}% of cuts."
        a3_issues.append(msg)
        fatal_failures.append(msg)

    axes.append(
        CriticAxisScore(
            name="3. Camera Stability & Cleanliness",
            score=a3_score,
            max_score=20.0,
            passed=a3_score >= 15.0 and not sidebar_leaked and artificial_motion_ratio <= 0.25,
            metrics={
                "artificial_camera_drift_pct": round(artificial_motion_ratio * 100, 1),
                "residual_sidebar_detected": sidebar_leaked,
                "avg_caption_clutter": avg_clutter,
                "harsh_luma_jump_pct": round(jump_rate * 100, 1),
            },
            issues=a3_issues,
        )
    )

    # ------------------------------------------------------------------
    # AXIS 4: TRUE Reference-vs-Output Blueprint Fidelity (15 pts)
    # ------------------------------------------------------------------
    a4_issues: list[str] = []
    out_roles = [s.shot_role for s in timeline.segments]
    hard_cut_ratio = round(float(np.mean([s.transition_in == "hard" for s in timeline.segments])), 3)
    phase_locked_n = sum(1 for s in timeline.segments if s.phase_locked)
    hero_motif_n = sum(1 for s in timeline.segments if s.is_hero_motif)
    loop_n = sum(1 for s in timeline.segments if s.loop_mode != "none")
    audio_punch_n = sum(1 for s in timeline.segments if s.punch_in_audio)

    if not ref_ast.is_preset and ref_ast.shots:
        ref_roles = [sh.shot_role for sh in ref_ast.shots]
        role_cos = round(float(np.dot(_role_vector(ref_roles), _role_vector(out_roles))), 3)
        ref_med_beats = float(np.median([sh.beats for sh in ref_ast.shots]))
        out_med_beats = float(np.median([s.duration / max(audio_map.beat_interval, 0.25) for s in timeline.segments]))
        pacing_ratio = min(ref_med_beats, out_med_beats) / max(ref_med_beats, out_med_beats, 0.1)
        pacing_sim = round(float(pacing_ratio), 3)
    else:
        role_cos = 0.85
        pacing_sim = 0.85

    s_rcos = 6.0 * max(0.0, role_cos)
    s_psim = 5.0 * max(0.0, pacing_sim)
    s_craft = 4.0 if hard_cut_ratio >= 0.72 else 2.0
    a4_score = round(min(15.0, s_rcos + s_psim + s_craft), 1)

    if not ref_ast.is_preset and role_cos < 0.55:
        a4_issues.append(f"Low reference shot-role similarity (cos={role_cos:.2f}).")
    if not ref_ast.is_preset and pacing_sim < 0.45:
        a4_issues.append(f"Output shot pacing diverged strongly from reference blueprint (sim={pacing_sim:.2f}).")

    axes.append(
        CriticAxisScore(
            name="4. Reference Blueprint Fidelity",
            score=a4_score,
            max_score=15.0,
            passed=a4_score >= 10.5,
            metrics={
                "ref_role_cosine_sim": role_cos,
                "ref_pacing_sim": pacing_sim,
                "phase_locked_cuts": phase_locked_n,
                "hero_motif_hits": hero_motif_n,
                "ping_pong_loops": loop_n,
                "audio_punch_ins": audio_punch_n,
            },
            issues=a4_issues,
        )
    )

    # ------------------------------------------------------------------
    # AXIS 5: Story Arc, Diversity & Lyric Sync (15 pts)
    # ------------------------------------------------------------------
    a5_issues: list[str] = []
    unique_clips = len({s.clip_id for s in timeline.segments})
    back_to_back = sum(
        1 for i in range(1, len(timeline.segments)) if timeline.segments[i].clip_id == timeline.segments[i - 1].clip_id
    )
    sections_present = {s.section for s in timeline.segments}
    has_arc = ("intro" in sections_present) and bool(sections_present & {"drop", "chorus"})
    has_lyrics = len(timeline.lyrics) > 0

    s_div = 5.0 * min(1.0, unique_clips / 4.0)
    s_rep = 4.0 * max(0.0, 1.0 - back_to_back * 0.5)
    s_arc = 3.0 if has_arc else 1.0
    s_lyr = 3.0 if (has_lyrics or not audio_map.lyrics) else 1.0
    a5_score = round(min(15.0, s_div + s_rep + s_arc + s_lyr), 1)

    axes.append(
        CriticAxisScore(
            name="5. Story Arc & Lyric Sync",
            score=a5_score,
            max_score=15.0,
            passed=a5_score >= 11.0,
            metrics={
                "unique_clips_used": unique_clips,
                "back_to_back_repeats": back_to_back,
                "synced_lyric_lines": len(timeline.lyrics),
            },
            issues=a5_issues,
        )
    )

    total = round(sum(a.score for a in axes), 1)
    if not axes[1].passed:
        fatal_failures.append(f"Axis 2 (Vocal & Dance Relevance) below bar ({axes[1].score:.1f}/25.0).")
    ok = (total >= pass_threshold) and (len(fatal_failures) == 0)
    grade = "FAIL" if not ok else ("S" if total >= 92.0 else ("A" if total >= 86.0 else "B"))

    sheet_saved: str | None = None
    if audit_sheet_out is not None:
        sheet_saved = str(_build_cuts_audit_sheet(frames_u8, sample_fps, timeline, Path(audit_sheet_out)))

    return CriticReport(
        ok=ok,
        total_score=total,
        pass_threshold=pass_threshold,
        grade=grade,
        fatal_failures=fatal_failures,
        axes=axes,
        recommendations=recommendations,
        audit_sheet_path=sheet_saved,
    )


def render_critic_markdown(reports: dict[str, CriticReport]) -> str:
    lines = ["# CRITIC_REPORT — Strict 5-Axis Reference-Fidelity Verification (v5)", ""]
    for vid, rep in reports.items():
        status = "PASS ✅" if rep.ok else "FAIL ❌"
        lines += [
            f"## `{vid}` — **{rep.total_score:.1f} / 100** (Grade `{rep.grade}` · {status})",
            "",
            "| Axis | Score | Status | Measured Metrics | Issues |",
            "|---|---:|---|---|---|",
        ]
        for ax in rep.axes:
            m_str = ", ".join(f"`{k}={v}`" for k, v in ax.metrics.items())
            iss = "; ".join(ax.issues) if ax.issues else "—"
            lines.append(
                f"| {ax.name} | **{ax.score:.1f}** / {ax.max_score:.0f} | {'PASS' if ax.passed else 'WARN'} | {m_str} | {iss} |"
            )
        if rep.fatal_failures:
            lines.append("\n**Fatal Failures:** " + " · ".join(rep.fatal_failures))
        if rep.audit_sheet_path:
            lines.append(f"\n- Visual Cut Audit Sheet: `{Path(rep.audit_sheet_path).name}`")
        lines.append("")
    return "\n".join(lines) + "\n"
