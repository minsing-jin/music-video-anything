"""Generalized Musical-Phrase & Role-Matched MV Director (v3).

Built directly from the universal principles shared by great music-video edits:
1. PHRASE-LOCKED CUTS (2–5s holds, never chaotic 0.44s chopping):
   Cuts align to vocal lyric phrase boundaries / 4-beat musical bars so the viewer
   actually sees the performer sing, emote, and groove with the song.
2. VOCAL ↔ PERFORMER & INSTRUMENTAL/DROP ↔ DANCE ROLE MATCHING:
   - Vocal lyric phrase -> prefers `performer_vocal` windows (high speech_activity / mouth_activity).
   - Chorus/Drop / Instrumental groove -> prefers `dance_rhythm` windows (high motion + periodicity_score)
     and optionally nudges playback speed cleanly (0.88x..1.14x) to lock dance cadence to song BPM!
   - Between vocal phrases -> inserts `reaction_cutaway` (shot-reverse-shot narrative storytelling).
3. REFERENCE SCENE-ROLE TRANSFER (when a real reference video is supplied):
   Maps the reference video's normalized shot-role timeline (`performer_vocal`, `dance_rhythm`,
   `reaction_cutaway`, `establishing_wide`) directly onto the target song so the edit mirrors
   the reference's narrative composition — while falling back to pure lyric/mood composition
   when only music + preset is supplied.
4. STATIC CAMERA BY DEFAULT (`motion="none"`):
   Respects original footage framing 100%. No fake jittery sliding/zooming! Only applies a clean,
   deliberate single-cut spotlight punch on rare climax accents in hype mode.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass

import numpy as np

from .media import resolution_for_aspect
from .models import (
    AspectRatio,
    AudioMap,
    AudioSection,
    ClipIndex,
    ClipWindow,
    ColorLook,
    IndexedClip,
    LyricLine,
    MotionPreset,
    ReferenceEditAST,
    SectionLabel,
    ShotRole,
    SyncMode,
    TimelineIR,
    TimelineSegment,
    TitleCard,
    TransitionType,
)
from .validator import validate_and_repair_timeline


@dataclass(frozen=True)
class VariantProfile:
    variant_id: str
    title: str
    tagline: str
    style_key: str
    sync_mode: SyncMode
    phrase_bars: int  # default musical bars per shot (4 beats = 1 bar)
    drop_bars: int
    look_override: ColorLook | None
    allow_climax_punch: bool
    transition_rate: float
    seed_salt: int


DEFAULT_PROFILES: list[VariantProfile] = [
    VariantProfile(
        variant_id="cut_01_reference",
        title="컷 1 · 스토리 & 레퍼런스",
        tagline="가사 구절과 레퍼런스 장면 구성을 그대로 따라가는 정석 뮤직비디오 컷 (카메라 고정 · 보컬/리액션 교차)",
        style_key="story_phrase_reference",
        sync_mode="phrase_sync",
        phrase_bars=1,  # 4 beats (~1.8–2.4s) per shot, holding full lyric phrases
        drop_bars=1,
        look_override=None,
        allow_climax_punch=False,
        transition_rate=0.06,
        seed_salt=11,
    ),
    VariantProfile(
        variant_id="cut_02_cinema",
        title="컷 2 · 롱테이크 그루브",
        tagline="한 컷을 2~5초씩 길게 가져가며 춤·표정의 리듬과 서사를 온전히 살리는 안정적인 편집",
        style_key="longtake_groove",
        sync_mode="hybrid_sync",
        phrase_bars=2,  # 8 beats (~3.6–4.5s) expressive holds
        drop_bars=1,
        look_override="warm_film",
        allow_climax_punch=False,
        transition_rate=0.10,
        seed_salt=37,
    ),
    VariantProfile(
        variant_id="cut_03_hype",
        title="컷 3 · 리듬 & 댄스 강조",
        tagline="보컬엔 말하는 클로즈업, 드롭엔 댄스 리듬 컷을 템포에 맞춰 깔끔하게 교차하는 다이내믹 컷",
        style_key="rhythm_dance_cut",
        sync_mode="hybrid_sync",
        phrase_bars=1,
        drop_bars=1,
        look_override="vivid_pop",
        allow_climax_punch=True,
        transition_rate=0.08,
        seed_salt=73,
    ),
]


def _sample_curve(times: list[float], vals: list[float], s: float, e: float, default: float = 0.4) -> float:
    if not times or not vals:
        return default
    t_arr = np.asarray(times, dtype=np.float32)
    v_arr = np.asarray(vals, dtype=np.float32)
    m = (t_arr >= s) & (t_arr <= e)
    if np.any(m):
        return float(np.mean(v_arr[m]))
    mid = 0.5 * (s + e)
    return float(np.interp(mid, t_arr, v_arr))


def _section_at(sections: list[AudioSection], t: float) -> AudioSection:
    for s in sections:
        if s.start <= t < s.end:
            return s
    return sections[-1]


def _snap_to_nearest_beat(
    t: float,
    beats: list[float],
    max_shift: float = 0.24,
    pre_beat_sec: float = 0.050,
) -> tuple[float, bool]:
    """ITU-R BT.1359 Pro Pre-Beat Anticipatory Cutting:
    Place picture cut ~1.5 frames (-50ms) BEFORE the audio transient so human perception locks impact ON the beat.
    """
    if not beats:
        return round(t, 4), False
    nearest = min(beats, key=lambda b: abs(b - t))
    if abs(nearest - t) <= max_shift:
        anticipated = max(0.0, nearest - pre_beat_sec) if nearest > 0.3 else nearest
        return round(anticipated, 4), True
    return round(t, 4), False

def _reference_role_at(ref_ast: ReferenceEditAST, norm_pos: float) -> ShotRole | None:
    """Look up the reference video's structural shot role at normalized song position [0..1]."""
    if ref_ast.is_preset or not ref_ast.shots or ref_ast.duration <= 0.5:
        return None
    target_t = norm_pos * ref_ast.duration
    for sh in ref_ast.shots:
        if sh.start <= target_t <= sh.end:
            return sh.shot_role
    return ref_ast.shots[-1].shot_role


def _build_phrase_slots(
    audio_map: AudioMap,
    max_dur: float,
    profile: VariantProfile,
) -> list[tuple[float, float, bool, str, bool]]:
    """Build clean musical phrase slots: (start, end, beat_aligned, lyric_text, has_vocal).
    Never chops a sung lyric phrase into frantic 0.4s confetti!
    Minimum hold >= 1.35s (or 2 full beats); typical hold 1.8s–4.8s like real MVs.
    """
    bi = audio_map.beat_interval
    min_hold = max(1.35, bi * 3.0) if profile.style_key != "rhythm_dance_cut" else max(0.95, bi * 2.0)
    max_hold = max(4.8, bi * 10.0) if profile.phrase_bars >= 2 else max(3.8, bi * 8.0)

    # Candidate structural cut boundaries: section starts + lyric phrase starts/ends + bar downbeats
    raw_bounds: list[float] = [0.0, max_dur]
    for sec in audio_map.sections:
        if 0.4 < sec.start < max_dur - 0.4:
            raw_bounds.append(sec.start)

    valid_lyrics = [l for l in audio_map.lyrics if l.start < max_dur - 0.3]
    for ln in valid_lyrics:
        if ln.start > 0.4:
            snapped, _ = _snap_to_nearest_beat(ln.start, audio_map.beats, max_shift=0.22)
            raw_bounds.append(snapped)
        if ln.end < max_dur - 0.4:
            snapped_e, _ = _snap_to_nearest_beat(ln.end, audio_map.beats, max_shift=0.22)
            raw_bounds.append(snapped_e)

    raw_bounds = sorted(set(round(b, 4) for b in raw_bounds if 0.0 <= b <= max_dur))

    # Merge boundaries that are too close (< min_hold) so shots can breathe!
    clean_bounds: list[float] = [0.0]
    for b in raw_bounds[1:-1]:
        if b - clean_bounds[-1] >= min_hold and max_dur - b >= min_hold * 0.8:
            clean_bounds.append(b)
    clean_bounds.append(max_dur)

    # Subdivide any overly long spans (> max_hold) cleanly on musical bar downbeats (4 beats)
    bar_beats = audio_map.downbeats or audio_map.beats[::4] or audio_map.beats
    final_bounds: list[float] = [0.0]
    for b in clean_bounds[1:]:
        cur = final_bounds[-1]
        while b - cur > max_hold + 0.35:
            sec_cur = _section_at(audio_map.sections, cur + 0.5)
            # Drops/chorus can cut every 1 bar (4 beats ~1.8s), calm/longtake every 2 bars (~3.6s)
            desired_bars = profile.drop_bars if sec_cur.label in ("drop", "chorus") else profile.phrase_bars
            target_step = max(min_hold, min(max_hold, desired_bars * 4.0 * bi))
            ideal = cur + target_step
            # Find nearest downbeat/beat to ideal
            pool = [bt for bt in bar_beats if cur + min_hold <= bt <= b - min_hold * 0.85]
            if not pool:
                pool = [bt for bt in audio_map.beats if cur + min_hold <= bt <= b - min_hold * 0.85]
            if pool:
                nxt = min(pool, key=lambda bt: abs(bt - ideal))
            else:
                nxt = round(ideal, 4)
            if nxt <= cur + 0.5 or b - nxt < 0.8:
                break
            final_bounds.append(round(nxt, 4))
            cur = nxt
        final_bounds.append(round(b, 4))

    # Build slots with matched lyric text and vocal activity
    slots: list[tuple[float, float, bool, str, bool]] = []
    for i in range(len(final_bounds) - 1):
        s, e = final_bounds[i], final_bounds[i + 1]
        if e - s < 0.4:
            continue
        _, is_al = _snap_to_nearest_beat(s, audio_map.beats, max_shift=0.14)
        overlapping = [ln for ln in valid_lyrics if min(e, ln.end) - max(s, ln.start) >= 0.35]
        lyric_txt = " ".join(ln.text for ln in overlapping[:2]).strip()
        vocal_e = _sample_curve(audio_map.energy_times, audio_map.vocal_curve, s, e, default=0.35)
        has_vocal = bool(overlapping) or (vocal_e >= 0.48)
        slots.append((s, e, is_al or i == 0, lyric_txt, has_vocal))

    return slots


def _decide_target_role(
    section: AudioSection,
    has_vocal: bool,
    slot_idx: int,
    ref_role: ShotRole | None,
) -> ShotRole:
    """Generalized musical storytelling role selector (works for ANY video & ANY song)."""
    # 1. Opening establishing breath
    if slot_idx == 0 and section.label == "intro" and not has_vocal:
        return "establishing_wide"
    # 2. Climax / Chorus / Drop -> rhythmic dance / performance energy takes center stage!
    if section.label in ("drop", "chorus"):
        if has_vocal and slot_idx % 3 == 2:
            return "performer_vocal"
        return "dance_rhythm"
    # 3. Reference video role transfer (when reference video exists, honor its scene composition!)
    if ref_role is not None:
        if has_vocal and ref_role == "establishing_wide":
            return "performer_vocal"
        return ref_role
    # 4. Vocal phrase -> performer singing/speaking, with periodic reaction cutaway (shot-reverse-shot like Mycol!)
    if has_vocal:
        return "reaction_cutaway" if (slot_idx % 4 == 3) else "performer_vocal"
    # 5. Non-vocal instrumental / build -> dance groove or expressive reaction
    if section.label == "build":
        return "dance_rhythm"
    return "reaction_cutaway" if slot_idx % 2 == 0 else "establishing_wide"


def _compute_tempo_matched_speed(win: ClipWindow, song_bpm: float, target_role: ShotRole) -> float:
    """Subtle tempo speed matching (0.88x..1.14x) ONLY on rhythmic dance windows so dance groove locks to song BPM."""
    if target_role != "dance_rhythm" or win.periodicity_score < 0.30 or win.estimated_motion_bpm <= 40.0:
        return 1.0
    # Compare clip visual cadence against song BPM (or half-time)
    candidates = [song_bpm, song_bpm / 2.0, song_bpm * 2.0]
    best_ratio = min((c / win.estimated_motion_bpm for c in candidates), key=lambda r: abs(r - 1.0))
    if 0.88 <= best_ratio <= 1.14:
        return round(best_ratio, 3)
    return 1.0


def _score_window(
    clip: IndexedClip,
    win: ClipWindow,
    target_role: ShotRole,
    section: AudioSection,
    has_vocal: bool,
    slot_dur: float,
    used_windows: set[tuple[str, int]],
    wi: int,
) -> float:
    sc = 0.0
    # 1. ShotRole exact match (the #1 driver of visual-musical relevance!)
    if win.shot_role == target_role:
        sc += 4.5
    elif target_role == "performer_vocal" and win.speech_activity >= 0.25:
        sc += 2.5
    elif target_role == "dance_rhythm" and win.motion_score >= 0.30:
        sc += 2.5

    # 2. Vocal phrase -> strongly reward clips where subject is actually talking/moving mouth!
    if has_vocal and target_role == "performer_vocal":
        sc += win.speech_activity * 4.2 + win.mouth_activity * 2.8
        if win.speech_activity < 0.12 and win.mouth_activity < 0.12:
            sc -= 3.0

    # 3. Drop / Dance -> strongly reward rhythmic dancing (`dance_rhythm` + `periodicity_score`), ban dead static shots
    if target_role == "dance_rhythm" or section.label in ("drop", "chorus"):
        sc += win.motion_score * 3.8 + win.periodicity_score * 2.5
        if win.is_static_talk or win.motion_score < 0.18:
            sc -= 6.5

    # 4. Calm intro / bridge / outro -> reward composure & facial clarity
    if section.label in ("intro", "bridge", "outro") and not has_vocal:
        if win.motion_score <= 0.30:
            sc += 1.6
        else:
            sc -= 1.5

    # 5. Clean length coverage & freshness (never loop tiny clips or repeat same exact moment)
    if win.start + slot_dur <= clip.duration - 0.06:
        sc += 1.2
    else:
        sc -= 2.5
    if (clip.clip_id, wi) in used_windows:
        sc -= 2.6

    sc += win.sharpness * 0.6
    return sc


def direct_single_variant(
    audio_map: AudioMap,
    ref_ast: ReferenceEditAST,
    clip_index: ClipIndex,
    profile: VariantProfile,
    project_name: str = "My Music Video",
    story_prompt: str = "",
    aspect: AspectRatio | None = None,
    target_duration: float | None = None,
    seed: int = 42,
    long_edge: int = 1280,
    strict_action_boost: float = 1.0,
    drop_pace_boost: float = 1.0,
) -> TimelineIR:
    usable = [c for c in clip_index.clips if c.usable] or list(clip_index.clips)
    if not usable:
        raise ValueError("ClipIndex has no clips to edit.")

    final_aspect: AspectRatio = aspect or ref_ast.aspect
    width, height = resolution_for_aspect(final_aspect, target_long=long_edge)
    final_look: ColorLook = profile.look_override or ref_ast.preferred_look

    h_seed = int(hashlib.sha256(f"{seed}:{profile.seed_salt}:{story_prompt}".encode()).hexdigest()[:8], 16)
    rng = random.Random(h_seed)

    max_dur = min(audio_map.duration, target_duration) if target_duration else audio_map.duration
    slots = _build_phrase_slots(audio_map, max_dur=max_dur, profile=profile)

    segments: list[TimelineSegment] = []
    usage_counts: dict[str, int] = {}
    used_windows: set[tuple[str, int]] = set()
    recent_clips: list[str] = []
    last_luma: float | None = None
    last_shot_size: str | None = None
    prev_section: SectionLabel | None = None
    prev_trans: TransitionType = "hard"

    for idx, (t_in, t_out, is_aligned, lyric_txt, has_vocal) in enumerate(slots):
        slot_dur = round(t_out - t_in, 4)
        sec = _section_at(audio_map.sections, 0.5 * (t_in + t_out))
        ref_role = _reference_role_at(ref_ast, norm_pos=t_in / max(max_dur, 0.5))
        target_role = _decide_target_role(sec, has_vocal=has_vocal, slot_idx=idx, ref_role=ref_role)

        best_choice: tuple[float, IndexedClip, int, ClipWindow] | None = None
        for clip in usable:
            if not clip.windows:
                continue
            for wi, win in enumerate(clip.windows):
                sc = _score_window(clip, win, target_role, sec, has_vocal, slot_dur, used_windows, wi)
                if strict_action_boost > 1.0 and target_role == "dance_rhythm":
                    sc += win.motion_score * 2.0 * (strict_action_boost - 1.0)
                if recent_clips and clip.clip_id == recent_clips[-1] and len(usable) > 1:
                    sc -= 9.0
                elif len(recent_clips) >= 2 and clip.clip_id == recent_clips[-2] and len(usable) >= 4:
                    sc -= 1.8
                # Pro Shot-Size Contrast Rule (Walter Murch / 30-degree rule): alternate Wide <-> Medium <-> Closeup
                if last_shot_size is not None:
                    if clip.shot_size != last_shot_size:
                        sc += 0.9
                    else:
                        sc -= 0.4
                sc -= usage_counts.get(clip.clip_id, 0) * 0.65
                if last_luma is not None and abs(win.brightness - last_luma) > 0.30:
                    sc -= 1.4
                sc += rng.uniform(0.0, 0.30)
                if best_choice is None or sc > best_choice[0]:
                    best_choice = (sc, clip, wi, win)

        assert best_choice is not None
        _, clip, wi, win = best_choice

        speed = _compute_tempo_matched_speed(win, audio_map.bpm, target_role)
        safe_max = max(0.35, clip.duration - 0.05)
        needed_src = min(safe_max, slot_dur * speed)

        # Align high-energy dance peak to beat entry, or keep natural continuous phrasing for vocal shots
        if target_role == "dance_rhythm" and win.peak_time > 0.0:
            src_in = max(0.0, min(win.peak_time - min(0.15, needed_src * 0.2), safe_max - needed_src))
        else:
            src_in = max(0.0, min(win.start, safe_max - needed_src))
        src_out = round(min(safe_max, src_in + needed_src), 4)
        src_in = round(src_in, 4)
        actual_out_dur = round((src_out - src_in) / speed, 4)
        peak_off = round(max(0.0, min(actual_out_dur, (win.peak_time - src_in) / speed)), 3)

        # Clean editorial transitions (hard cuts ~90%, just like Mycol / Toca Toca best cases!)
        trans: TransitionType = "hard"
        tdur = 0.0
        if idx > 0 and actual_out_dur >= 1.2 and prev_trans == "hard":
            if prev_section is not None and prev_section != sec.label:
                if sec.label in ("drop", "chorus") and profile.allow_climax_punch:
                    trans, tdur = "flash", 0.10
                elif sec.label == "outro":
                    trans, tdur = "dissolve", 0.30
            elif rng.random() < profile.transition_rate and sec.label in ("bridge", "outro"):
                trans, tdur = "dissolve", 0.25

        # RESPECT ORIGINAL CAMERA: default `motion = "none"` (ZERO sliding/jitter!)
        # Only use subtle spotlight zoom-punch on the single first entry shot of a Drop in hype mode.
        if profile.allow_climax_punch and prev_section != sec.label and sec.label in ("drop", "chorus"):
            motion: MotionPreset = "punch_beat"
        else:
            motion = "none"

        role_kr = {
            "performer_vocal": "보컬·말하기 싱크",
            "dance_rhythm": "댄스·리듬 그루브",
            "reaction_cutaway": "표정·리액션 컷어웨이",
            "establishing_wide": "도입·분위기 와이드",
        }[target_role]
        story_note = f"{role_kr}" + (f" · 「{lyric_txt[:26]}」" if lyric_txt else "")
        luma_off = round(max(-0.10, min(0.10, (0.48 - win.brightness) * 0.35)), 3)

        segments.append(
            TimelineSegment(
                index=idx,
                section=sec.label,
                clip_id=clip.clip_id,
                source_path=clip.file_path,
                source_name=clip.file_name,
                src_in=src_in,
                src_out=src_out,
                timeline_in=t_in,
                timeline_out=round(t_in + actual_out_dur, 4),
                duration=actual_out_dur,
                transition_in=trans,
                transition_dur=tdur,
                motion=motion,
                look=final_look,
                crop_box=clip.crop_box,
                speed=speed,
                shot_role=target_role,
                shot_size=clip.shot_size,
                luma_offset=luma_off,
                has_vocal=has_vocal,
                lyric_text=lyric_txt,
                action_peak_offset=peak_off,
                beat_aligned=is_aligned,
                story_note=story_note,
            )
        )
        usage_counts[clip.clip_id] = usage_counts.get(clip.clip_id, 0) + 1
        used_windows.add((clip.clip_id, wi))
        recent_clips.append(clip.clip_id)
        last_luma = win.brightness
        last_shot_size = clip.shot_size
        prev_section = sec.label
        prev_trans = trans
    titles = [
        TitleCard(
            text=project_name,
            subtitle=story_prompt[:46] if story_prompt else "",
            start=0.4,
            duration=min(2.6, max(1.4, max_dur * 0.08)),
            position="lower_third",
        )
    ]

    raw_tl = TimelineIR(
        project_name=project_name,
        variant_id=profile.variant_id,
        variant_title=profile.title,
        variant_tagline=profile.tagline,
        director_style=profile.style_key,
        sync_mode=profile.sync_mode,
        aspect=final_aspect,
        width=width,
        height=height,
        fps=30.0,
        music_path=audio_map.source_path,
        music_offset=0.0,
        target_duration=round(max_dur, 4),
        bpm=audio_map.bpm,
        look=final_look,
        letterbox_239=(profile.style_key == "longtake_groove" and final_aspect == "16:9"),
        segments=segments,
        titles=titles,
        lyrics=[l for l in audio_map.lyrics if l.start < max_dur],
    )

    repaired, report = validate_and_repair_timeline(raw_tl, clip_index=clip_index)
    if not report.ok:
        raise RuntimeError(f"Timeline validation failed: {report.errors}")
    return repaired


def direct_variants(
    audio_map: AudioMap,
    ref_ast: ReferenceEditAST,
    clip_index: ClipIndex,
    n_variants: int = 3,
    project_name: str = "My Music Video",
    story_prompt: str = "",
    aspect: AspectRatio | None = None,
    target_duration: float | None = None,
    seed: int = 42,
    long_edge: int = 1280,
    strict_action_boost: float = 1.0,
    drop_pace_boost: float = 1.0,
) -> list[TimelineIR]:
    count = max(1, min(len(DEFAULT_PROFILES), n_variants))
    return [
        direct_single_variant(
            audio_map=audio_map,
            ref_ast=ref_ast,
            clip_index=clip_index,
            profile=DEFAULT_PROFILES[i],
            project_name=project_name,
            story_prompt=story_prompt,
            aspect=aspect,
            target_duration=target_duration,
            seed=seed,
            long_edge=long_edge,
            strict_action_boost=strict_action_boost,
            drop_pace_boost=drop_pace_boost,
        )
        for i in range(count)
    ]


def render_storyboard_markdown(timelines: list[TimelineIR]) -> str:
    lines = ["# STORYBOARD — Director Cuts (v3 Phrase & Role Synced)", ""]
    for tl in timelines:
        lines += [
            f"## {tl.variant_title} (`{tl.variant_id}`)",
            f"- **Style**: `{tl.director_style}` | **Sync**: `{tl.sync_mode}` | **Look**: `{tl.look}` | **BPM**: `{tl.bpm:.1f}` | **Duration**: `{tl.target_duration:.2f}s`",
            "",
            "| # | Section | Time | Role | Clip | Speed | Lyric / Story Beat |",
            "|---:|---|---|---|---|---:|---|",
        ]
        for s in tl.segments:
            lines.append(
                f"| {s.index + 1} | `{s.section}` | {s.timeline_in:.2f}–{s.timeline_out:.2f}s ({s.duration:.2f}s) | "
                f"`{s.shot_role}` | `{s.clip_id}` | {s.speed:.2f}x | {s.story_note} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"
