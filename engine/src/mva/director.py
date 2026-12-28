"""Viral Re-Edit Music Video Director (v4 — All 6 Priorities Implemented):
1. Kuleshov Lyric-to-Visual Semantic & Ironic Punchline Matcher (supports `cinematic` / `ironic_meme` / `dance_hype` tones)
2. 12fps Internal Motion-Beat Phase-Locking (locks internal physical hit inside clip to target beat - 33ms)
3. Chorus Hero Motif Reservation Bank (deliberately returns to the signature hero clip on every chorus/drop — zero reuse penalty!)
4. 2-Beat Ping-Pong / Micro-Loop Activation on iconic periodic dance motifs (`Zero Two / Toca Toca` hypnotic groove)
5. Diegetic Audio Punch-In Selection (keeps 1-1.5s iconic original clip voice/laugh right before the drop + auto-ducks song)
6. 2D Flow-Vector Match-Cut Continuity + Broadcast Caption Clutter Penalty + ITU-R BT.1359 Pre-Beat Cutting
"""

from __future__ import annotations

import hashlib
import math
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
    LoopMode,
    MotionPreset,
    ReferenceEditAST,
    SectionLabel,
    ShotRole,
    SyncMode,
    TimelineIR,
    TimelineSegment,
    TitleCard,
    ToneMode,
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
    phrase_bars: int
    drop_bars: int
    look_override: ColorLook | None
    allow_climax_punch: bool
    enable_ping_pong: bool
    transition_rate: float
    seed_salt: int


DEFAULT_PROFILES: list[VariantProfile] = [
    VariantProfile(
        variant_id="cut_01_reference",
        title="컷 1 · 스토리 & 레퍼런스",
        tagline="가사 펀치라인·위상 락·후렴 히어로 모티프로 정석 뮤직비디오처럼 엮은 메인 컷",
        style_key="story_phrase_reference",
        sync_mode="phrase_sync",
        phrase_bars=1,
        drop_bars=1,
        look_override=None,
        allow_climax_punch=False,
        enable_ping_pong=False,
        transition_rate=0.06,
        seed_salt=11,
    ),
    VariantProfile(
        variant_id="cut_02_cinema",
        title="컷 2 · 롱테이크 시네마",
        tagline="2.39:1 시네마 프레임 · 2~5초 여유로운 호흡으로 표정과 서사를 살리는 컷",
        style_key="longtake_groove",
        sync_mode="hybrid_sync",
        phrase_bars=2,
        drop_bars=1,
        look_override="warm_film",
        allow_climax_punch=False,
        enable_ping_pong=False,
        transition_rate=0.10,
        seed_salt=37,
    ),
    VariantProfile(
        variant_id="cut_03_hype",
        title="컷 3 · 댄스 루프 & 바운스",
        tagline="후렴 히어로 모티프 + 2비트 핑퐁 바운스 + 원음 펀치인으로 중독성을 끌어올린 바이럴 컷",
        style_key="rhythm_dance_cut",
        sync_mode="hybrid_sync",
        phrase_bars=1,
        drop_bars=1,
        look_override="vivid_pop",
        allow_climax_punch=True,
        enable_ping_pong=True,
        transition_rate=0.08,
        seed_salt=73,
    ),
]

# Generalized multilingual lyric-to-visual semantic cue dictionary (works across Korean & English songs!)
LYRIC_SEMANTIC_CUES: list[tuple[tuple[str, ...], list[str], list[str]]] = [
    # (keywords_in_lyric, literal_visual_tags, ironic_meme_visual_tags)
    (("커피", "여유", "낮에", "따사", "조용", "품격", "calm", "chill", "slow", "coffee", "quiet", "peace"),
     ["calm", "chill", "relaxed", "day", "clean_frame"],
     ["calm", "deadpan", "explosive", "crazy"]),
    (("밤", "뜨거", "심장", "불", "미친", "폭발", "가볼까", "hot", "fire", "night", "crazy", "burn", "wild", "party"),
     ["explosive", "crazy", "dance", "hot", "party", "night"],
     ["explosive", "crazy", "dance", "shout_hook"]),
    (("강남", "스타일", "오빤", "춤", "dance", "funk", "groove", "toca", "move", "jump", "shake", "drop"),
     ["dance", "loopable_dance", "explosive", "grooving"],
     ["dance", "loopable_dance", "explosive"]),
    (("너", "바로", "봐", "눈", "말", "사랑", "you", "look", "eye", "baby", "hey", "say", "tell", "sing"),
     ["talking", "singing", "closeup", "performer_vocal"],
     ["closeup", "talking", "shout_hook", "deadpan"]),
    (("울", "슬프", "눈물", "떠나", "cry", "sad", "tears", "alone", "gone", "goodbye"),
     ["calm", "moody", "dark", "reaction_cutaway"],
     ["deadpan", "calm", "closeup"]),
]


def _lyric_semantic_bonus(lyric_text: str, win_tags: list[str], tone: ToneMode) -> float:
    """Compute Kuleshov semantic/ironic match bonus between active lyric phrase and clip window tags."""
    if not lyric_text or not win_tags:
        return 0.0
    low = lyric_text.lower()
    tag_set = set(win_tags)
    bonus = 0.0
    for keywords, literal_tags, ironic_tags in LYRIC_SEMANTIC_CUES:
        if any(kw in low for kw in keywords):
            targets = ironic_tags if tone == "ironic_meme" else literal_tags
            hits = sum(1 for t in targets if t in tag_set)
            if hits > 0:
                bonus += min(3.2, hits * 1.15)
    return bonus


def _flow_match_bonus(prev_exit: list[float] | None, cand_entry: list[float]) -> float:
    """Reward continuous motion direction across cuts (pose/flow match cut like What's the Mashup / Into The Labyrinth)."""
    if not prev_exit or len(prev_exit) < 2 or len(cand_entry) < 2:
        return 0.0
    ax, ay = prev_exit[0], prev_exit[1]
    bx, by = cand_entry[0], cand_entry[1]
    na = math.hypot(ax, ay)
    nb = math.hypot(bx, by)
    if na < 0.15 or nb < 0.15:
        return 0.0
    cos_sim = (ax * bx + ay * by) / (na * nb)
    if cos_sim >= 0.55:
        return round(cos_sim * 1.4, 3)
    if cos_sim <= -0.65:
        return -0.6
    return 0.0


def _sample_curve(times: list[float], vals: list[float], s: float, e: float, default: float = 0.4) -> float:
    if not times or not vals:
        return default
    t_arr = np.asarray(times, dtype=np.float32)
    v_arr = np.asarray(vals, dtype=np.float32)
    m = (t_arr >= s) & (t_arr <= e)
    return float(np.mean(v_arr[m])) if np.any(m) else float(np.interp(0.5 * (s + e), t_arr, v_arr))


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
    """ITU-R BT.1359 Pre-Beat Anticipatory Cutting (-50ms / -1.5f @ 30fps)."""
    if not beats:
        return round(t, 4), False
    nearest = min(beats, key=lambda b: abs(b - t))
    if abs(nearest - t) <= max_shift:
        anticipated = max(0.0, nearest - pre_beat_sec) if nearest > 0.3 else nearest
        return round(anticipated, 4), True
    return round(t, 4), False


def _reference_role_at(ref_ast: ReferenceEditAST, norm_pos: float) -> ShotRole | None:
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
    bi = audio_map.beat_interval
    min_hold = max(1.35, bi * 3.0) if profile.style_key != "rhythm_dance_cut" else max(0.95, bi * 2.0)
    max_hold = max(4.8, bi * 10.0) if profile.phrase_bars >= 2 else max(3.8, bi * 8.0)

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

    clean_bounds: list[float] = [0.0]
    for b in raw_bounds[1:-1]:
        if b - clean_bounds[-1] >= min_hold and max_dur - b >= min_hold * 0.8:
            clean_bounds.append(b)
    clean_bounds.append(max_dur)

    bar_beats = audio_map.downbeats or audio_map.beats[::4] or audio_map.beats
    final_bounds: list[float] = [0.0]
    for b in clean_bounds[1:]:
        cur = final_bounds[-1]
        while b - cur > max_hold + 0.35:
            sec_cur = _section_at(audio_map.sections, cur + 0.5)
            desired_bars = profile.drop_bars if sec_cur.label in ("drop", "chorus") else profile.phrase_bars
            target_step = max(min_hold, min(max_hold, desired_bars * 4.0 * bi))
            ideal = cur + target_step
            pool = [bt for bt in bar_beats if cur + min_hold <= bt <= b - min_hold * 0.85]
            if not pool:
                pool = [bt for bt in audio_map.beats if cur + min_hold <= bt <= b - min_hold * 0.85]
            nxt = min(pool, key=lambda bt: abs(bt - ideal)) if pool else round(ideal, 4)
            if nxt <= cur + 0.5 or b - nxt < 0.8:
                break
            final_bounds.append(round(nxt, 4))
            cur = nxt
        final_bounds.append(round(b, 4))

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


def _build_reference_blueprint_slots(
    audio_map: AudioMap,
    ref_ast: ReferenceEditAST,
    max_dur: float,
) -> list[tuple[float, float, bool, str, bool, ShotRole, str, float, TransitionType]]:
    """1:1 Shot-by-Shot Reference Blueprint Cloning (inspired by JuneYaooo/rea-video VIDEO.md).
    Replays the reference video's EXACT shot-by-shot beat durations, roles, shot scales, motion targets,
    and transitions onto the target song's beat grid (looping cleanly if target song is longer).
    """
    valid_lyrics = [l for l in audio_map.lyrics if l.start < max_dur - 0.3]
    bi = audio_map.beat_interval
    out: list[tuple[float, float, bool, str, bool, ShotRole, str, float, TransitionType]] = []

    cur = 0.0
    shot_ptr = 0
    n_ref = len(ref_ast.shots)
    while cur < max_dur - 0.45 and len(out) < 120:
        rshot = ref_ast.shots[shot_ptr % n_ref]
        shot_ptr += 1
        desired_dur = max(0.55, min(6.0, rshot.beats * bi))
        raw_end = min(max_dur, cur + desired_dur)
        if max_dur - raw_end < 0.65:
            raw_end = max_dur
            is_al = True
        else:
            snapped, is_al = _snap_to_nearest_beat(raw_end, audio_map.beats, max_shift=min(0.28, bi * 0.48))
            if snapped - cur >= 0.48 and max_dur - snapped >= 0.45:
                raw_end = snapped
            else:
                raw_end = round(raw_end, 4)

        if raw_end - cur < 0.40:
            break
        overlapping = [ln for ln in valid_lyrics if min(raw_end, ln.end) - max(cur, ln.start) >= 0.30]
        lyric_txt = " ".join(ln.text for ln in overlapping[:2]).strip()
        vocal_e = _sample_curve(audio_map.energy_times, audio_map.vocal_curve, cur, raw_end, default=0.35)
        has_vocal = bool(overlapping) or (vocal_e >= 0.48)
        out.append((round(cur, 4), round(raw_end, 4), is_al or cur == 0.0, lyric_txt, has_vocal, rshot.shot_role, rshot.shot_size, rshot.motion_score, rshot.transition_in))
        cur = raw_end
    return out


def _select_chorus_hero_bank(
    usable: list[IndexedClip],
    preferred_hero_clip: str | None = None,
) -> tuple[str | None, list[tuple[str, int]]]:
    """Reserve the signature Chorus Hero Motif windows (like Zero Two in Toca Toca or Gwanjetap in Gamst MV).
    Priority: user-picked `--hero-clip` (matched by clip_id or filename substring) -> else cleanest highest-motion dance clip!
    """
    candidates: list[tuple[float, str, int]] = []
    for clip in usable:
        is_user_pick = bool(
            preferred_hero_clip
            and (
                preferred_hero_clip.lower() == clip.clip_id.lower()
                or preferred_hero_clip.lower() in clip.file_name.lower()
            )
        )
        for wi, w in enumerate(clip.windows):
            sc = w.motion_score * 3.5 + w.periodicity_score * 2.8 - w.clutter_score * 4.0
            if w.shot_role == "dance_rhythm":
                sc += 2.0
            if is_user_pick:
                sc += 12.0
            candidates.append((sc, clip.clip_id, wi))

    if not candidates:
        return None, []
    candidates.sort(key=lambda x: x[0], reverse=True)
    primary_clip_id = candidates[0][1]
    # Keep top 2 windows from the primary hero clip (plus 1 backup window from another clean dance clip)
    bank: list[tuple[str, int]] = []
    for _, cid, wi in candidates:
        if cid == primary_clip_id and len([b for b in bank if b[0] == primary_clip_id]) < 2:
            bank.append((cid, wi))
        elif cid != primary_clip_id and len(bank) < 3 and len([b for b in bank if b[0] != primary_clip_id]) < 1:
            bank.append((cid, wi))
        if len(bank) >= 3:
            break
    return primary_clip_id, bank


def _decide_target_role(
    section: AudioSection,
    has_vocal: bool,
    slot_idx: int,
    ref_role: ShotRole | None,
    tone: ToneMode,
) -> ShotRole:
    if slot_idx == 0 and section.label == "intro" and not has_vocal:
        return "establishing_wide"
    if section.label in ("drop", "chorus"):
        if tone == "dance_hype":
            return "dance_rhythm"
        if has_vocal and slot_idx % 3 == 2:
            return "performer_vocal"
        return "dance_rhythm"
    if ref_role is not None:
        if has_vocal and ref_role == "establishing_wide":
            return "performer_vocal"
        return ref_role
    if has_vocal:
        return "reaction_cutaway" if (slot_idx % 4 == 3) else "performer_vocal"
    if section.label == "build":
        return "dance_rhythm"
    return "reaction_cutaway" if slot_idx % 2 == 0 else "establishing_wide"


def _compute_tempo_matched_speed(win: ClipWindow, song_bpm: float, target_role: ShotRole) -> float:
    if target_role != "dance_rhythm" or win.periodicity_score < 0.28 or win.estimated_motion_bpm <= 40.0:
        return 1.0
    candidates = [song_bpm, song_bpm / 2.0, song_bpm * 2.0]
    best_ratio = min((c / win.estimated_motion_bpm for c in candidates), key=lambda r: abs(r - 1.0))
    return round(best_ratio, 3) if 0.88 <= best_ratio <= 1.14 else 1.0


def _phase_lock_source_range(
    clip: IndexedClip,
    win: ClipWindow,
    slot_dur: float,
    speed: float,
    target_role: ShotRole,
    slot_start_t: float,
    beats: list[float],
) -> tuple[float, float, float, bool]:
    """Internal Motion-Beat Phase Lock:
    Aligns an internal physical motion hit (`win.motion_beats[0]`) inside the clip directly onto
    the first musical beat inside the slot (minus 33ms perceptual anticipation lead)!
    """
    safe_max = max(0.35, clip.duration - 0.05)
    needed_src = min(safe_max, slot_dur * speed)

    # Find the target musical beat near slot start (within first 0.55s of slot)
    slot_beats = [b for b in beats if slot_start_t - 0.06 <= b <= slot_start_t + min(0.65, slot_dur * 0.45)]
    desired_hit_in_slot = max(0.05, (slot_beats[0] - slot_start_t) - 0.033) if slot_beats else 0.12

    if target_role == "dance_rhythm" and win.motion_beats:
        mb = win.motion_beats[0]
        src_in = mb - desired_hit_in_slot * speed
        src_in = max(0.0, min(src_in, safe_max - needed_src))
        src_out = min(safe_max, src_in + needed_src)
        hit_off = max(0.0, min(slot_dur, (mb - src_in) / speed))
        phase_locked = abs(hit_off - desired_hit_in_slot) <= 0.12
        return round(src_in, 4), round(src_out, 4), round(hit_off, 3), phase_locked

    src_in = max(0.0, min(win.start, safe_max - needed_src))
    src_out = min(safe_max, src_in + needed_src)
    hit_off = max(0.0, min(slot_dur, (win.peak_time - src_in) / speed))
    return round(src_in, 4), round(src_out, 4), round(hit_off, 3), False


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
    tone: ToneMode = "cinematic",
    hero_clip: str | None = None,
    keep_clip_audio: bool = True,
    enable_micro_loops: bool = True,
    strict_action_boost: float = 1.0,
    drop_pace_boost: float = 1.0,
) -> TimelineIR:
    usable = [c for c in clip_index.clips if c.usable] or list(clip_index.clips)
    if not usable:
        raise ValueError("ClipIndex has no clips to edit.")

    final_aspect: AspectRatio = aspect or ref_ast.aspect
    width, height = resolution_for_aspect(final_aspect, target_long=long_edge)
    final_look: ColorLook = profile.look_override or ref_ast.preferred_look

    h_seed = int(hashlib.sha256(f"{seed}:{profile.seed_salt}:{story_prompt}:{tone}:{hero_clip}".encode()).hexdigest()[:8], 16)
    rng = random.Random(h_seed)

    max_dur = min(audio_map.duration, target_duration) if target_duration else audio_map.duration
    use_blueprint = (
        profile.style_key == "story_phrase_reference"
        and not ref_ast.is_preset
        and len(ref_ast.shots) >= 4
    )
    if use_blueprint:
        bp_slots = _build_reference_blueprint_slots(audio_map, ref_ast, max_dur=max_dur)
        slots_for_drop = [(s[0], s[1], s[2], s[3], s[4]) for s in bp_slots]
    else:
        bp_slots = None
        slots_for_drop = _build_phrase_slots(audio_map, max_dur=max_dur, profile=profile)

    hero_clip_id, hero_bank = _select_chorus_hero_bank(usable, preferred_hero_clip=hero_clip)
    hero_bank_set = set(hero_bank)

    pre_drop_slot_idx: int | None = None
    if keep_clip_audio and audio_map.drops:
        main_drop = max(audio_map.drops) if max(audio_map.drops) < max_dur - 2.0 else audio_map.drops[0]
        for s_i, (t_in, t_out, _, _, _) in enumerate(slots_for_drop):
            if t_in < main_drop <= t_out + 0.6 and (t_out - t_in) >= 0.9:
                pre_drop_slot_idx = max(0, s_i - 1) if t_out > main_drop + 0.4 else s_i
                break

    segments: list[TimelineSegment] = []
    usage_counts: dict[str, int] = {}
    used_windows: set[tuple[str, int]] = set()
    recent_clips: list[str] = []
    last_luma: float | None = None
    last_shot_size: str | None = None
    last_exit_flow: list[float] | None = None
    prev_section: SectionLabel | None = None
    prev_trans: TransitionType = "hard"

    for idx, base_slot in enumerate(slots_for_drop):
        t_in, t_out, is_aligned, lyric_txt, has_vocal = base_slot
        slot_dur = round(t_out - t_in, 4)
        sec = _section_at(audio_map.sections, 0.5 * (t_in + t_out))
        if bp_slots is not None:
            _, _, _, _, _, bp_role, bp_size, bp_motion, bp_trans = bp_slots[idx]
            target_role = bp_role
        else:
            bp_size, bp_motion, bp_trans = None, None, None
            ref_role = _reference_role_at(ref_ast, norm_pos=t_in / max(max_dur, 0.5))
            target_role = _decide_target_role(sec, has_vocal=has_vocal, slot_idx=idx, ref_role=ref_role, tone=tone)
        is_drop_slot = sec.label in ("drop", "chorus")
        is_audio_hook_slot = (pre_drop_slot_idx is not None) and (idx == pre_drop_slot_idx)

        best_choice: tuple[float, IndexedClip, int, ClipWindow] | None = None
        for clip in usable:
            if not clip.windows:
                continue
            for wi, win in enumerate(clip.windows):
                sc = 0.0
                # 1. Exact Blueprint Role & Shot-Scale & Motion-Energy Matching (rea-video 1:1 remake!)
                if win.shot_role == target_role:
                    sc += 4.8 if bp_slots is not None else 4.2
                elif target_role == "performer_vocal" and win.speech_activity >= 0.25:
                    sc += 2.4
                elif target_role == "dance_rhythm" and win.motion_score >= 0.30:
                    sc += 2.4
                if bp_size is not None and clip.shot_size == bp_size:
                    sc += 1.6
                if bp_motion is not None:
                    sc += (1.0 - abs(win.motion_score - bp_motion)) * 2.2
                # 2. Kuleshov Semantic & Ironic Lyric Punchline Matching!
                sc += _lyric_semantic_bonus(lyric_txt, win.semantic_tags, tone=tone)

                # 3. Chorus Hero Motif Reservation (INTENTIONAL repetition on Chorus/Drop, saved during Verse!)
                in_hero = (clip.clip_id, wi) in hero_bank_set
                if is_drop_slot:
                    if in_hero:
                        sc += 4.6  # Deliberate signature chorus visual callback (Toca Toca / Mycol rule!)
                    elif clip.clip_id == hero_clip_id:
                        sc += 2.2
                else:
                    if in_hero and len(usable) >= 3:
                        sc -= 2.4  # Save the iconic hero motif so its return on the Drop hits HARD!

                # 4. Vocal vs Dance energy rules
                if has_vocal and target_role == "performer_vocal":
                    sc += win.speech_activity * 4.0 + win.mouth_activity * 2.5
                if target_role == "dance_rhythm" or is_drop_slot:
                    sc += (win.motion_score * 3.8 + win.periodicity_score * 2.4) * strict_action_boost
                    if win.is_static_talk or win.motion_score < 0.16:
                        sc -= 6.5

                # 5. Pre-drop Diegetic Audio Hook slot -> strongly prefer clips with an actual spoken/shouted hook!
                if is_audio_hook_slot and clip.has_audio:
                    sc += win.audio_hook_score * 6.0 + win.speech_activity * 2.0

                # 6. Broadcast Caption Clutter Penalty (avoid ugly variety-show text boxes when cleaner shots exist!)
                sc -= win.clutter_score * 3.6

                # 7. Pose / Optical-Flow Match-Cut Continuity + Shot-Size Contrast (Walter Murch Rule of Six)
                sc += _flow_match_bonus(last_exit_flow, win.entry_flow_xy)
                if last_shot_size is not None:
                    sc += 0.9 if clip.shot_size != last_shot_size else -0.4

                # 8. Diversity guard (relaxed for Chorus Hero Motif so it can anchor the hook)
                if recent_clips and clip.clip_id == recent_clips[-1] and len(usable) > 1:
                    sc -= 9.5
                elif len(recent_clips) >= 2 and clip.clip_id == recent_clips[-2] and len(usable) >= 4:
                    sc -= 1.6
                if not (is_drop_slot and in_hero):
                    sc -= usage_counts.get(clip.clip_id, 0) * 0.6
                    if (clip.clip_id, wi) in used_windows:
                        sc -= 2.4

                if win.start + slot_dur <= clip.duration - 0.06:
                    sc += 1.0
                if last_luma is not None and abs(win.brightness - last_luma) > 0.30:
                    sc -= 1.4
                sc += rng.uniform(0.0, 0.25)

                if best_choice is None or sc > best_choice[0]:
                    best_choice = (sc, clip, wi, win)

        assert best_choice is not None
        _, clip, wi, win = best_choice
        is_hero_motif = is_drop_slot and (clip.clip_id == hero_clip_id or (clip.clip_id, wi) in hero_bank_set)

        speed = _compute_tempo_matched_speed(win, audio_map.bpm, target_role)
        src_in, src_out, peak_off, phase_locked = _phase_lock_source_range(
            clip, win, slot_dur, speed, target_role, slot_start_t=t_in, beats=audio_map.beats
        )
        actual_out_dur = round((src_out - src_in) / speed, 4)

        # Activate 2-beat Ping-Pong Micro-Loop on iconic Drop/Chorus Hero Dance cuts in dance_hype / hype variant!
        loop_mode: LoopMode = "none"
        loop_cycle = 0.0
        if (
            enable_micro_loops
            and (profile.enable_ping_pong or tone == "dance_hype")
            and is_drop_slot
            and target_role == "dance_rhythm"
            and actual_out_dur >= audio_map.beat_interval * 3.5
            and (win.periodicity_score >= 0.22 or is_hero_motif)
        ):
            # 1-beat forward + 1-beat reverse = 2-beat hypnotic bounce cycle (Zero Two / Toca Toca style!)
            loop_mode = "ping_pong"
            loop_cycle = round(audio_map.beat_interval, 4)
            phase_locked = True

        # Enable Diegetic Audio Punch-In on the chosen pre-drop hook slot (if source clip actually has audio!)
        punch_audio = bool(is_audio_hook_slot and clip.has_audio and (win.audio_hook_score >= 0.15 or win.speech_activity >= 0.22))

        trans: TransitionType = "hard"
        tdur = 0.0
        if idx > 0 and actual_out_dur >= 1.2 and prev_trans == "hard":
            if prev_section is not None and prev_section != sec.label:
                if sec.label in ("drop", "chorus") and profile.allow_climax_punch:
                    trans, tdur = "flash", 0.10
                elif sec.label == "outro":
                    trans, tdur = "dissolve", 0.28
            elif rng.random() < profile.transition_rate and sec.label in ("bridge", "outro"):
                trans, tdur = "dissolve", 0.24

        # Respect original camera (100% STATIC default; optional single spotlight zoom on drop entry in hype cut)
        motion: MotionPreset = (
            "punch_beat"
            if (profile.allow_climax_punch and prev_section != sec.label and sec.label in ("drop", "chorus"))
            else "none"
        )

        role_kr = {
            "performer_vocal": "보컬 싱크",
            "dance_rhythm": "댄스 그루브",
            "reaction_cutaway": "리액션 컷",
            "establishing_wide": "도입 와이드",
        }[target_role]
        badges = []
        if is_hero_motif:
            badges.append("★후렴모티프")
        if loop_mode == "ping_pong":
            badges.append("2비트핑퐁")
        if punch_audio:
            badges.append("원음펀치인")
        if phase_locked:
            badges.append("위상락")
        badge_s = f"[{'·'.join(badges)}] " if badges else ""
        story_note = f"{badge_s}{role_kr}" + (f" · 「{lyric_txt[:24]}」" if lyric_txt else "")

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
                loop_mode=loop_mode,
                loop_cycle_sec=loop_cycle,
                punch_in_audio=punch_audio,
                punch_in_gain_db=0.0 if punch_audio else -2.0,
                is_hero_motif=is_hero_motif,
                phase_locked=phase_locked,
                shot_role=target_role,
                shot_size=clip.shot_size,
                luma_offset=luma_off,
                clutter_score=win.clutter_score,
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
        last_exit_flow = win.exit_flow_xy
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
        tone=tone,
        sync_mode=profile.sync_mode,
        hero_clip_id=hero_clip_id,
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
    tone: ToneMode = "cinematic",
    hero_clip: str | None = None,
    keep_clip_audio: bool = True,
    enable_micro_loops: bool = True,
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
            tone=tone,
            hero_clip=hero_clip,
            keep_clip_audio=keep_clip_audio,
            enable_micro_loops=enable_micro_loops,
            strict_action_boost=strict_action_boost,
            drop_pace_boost=drop_pace_boost,
        )
        for i in range(count)
    ]


def render_storyboard_markdown(timelines: list[TimelineIR]) -> str:
    lines = ["# STORYBOARD — Director Cuts (v4 Viral Re-Edit Craft)", ""]
    for tl in timelines:
        lines += [
            f"## {tl.variant_title} (`{tl.variant_id}`)",
            f"- **Tone**: `{tl.tone}` | **Hero Motif**: `{tl.hero_clip_id}` | **Look**: `{tl.look}` | **BPM**: `{tl.bpm:.1f}` | **Duration**: `{tl.target_duration:.2f}s`",
            "",
            "| # | Section | Time | Role | Clip | Loop / Audio | Story Beat |",
            "|---:|---|---|---|---|---|---|",
        ]
        for s in tl.segments:
            fx = []
            if s.loop_mode != "none":
                fx.append(f"{s.loop_mode}({s.loop_cycle_sec:.2f}s)")
            if s.punch_in_audio:
                fx.append("AUDIO_PUNCH")
            if s.phase_locked:
                fx.append("PHASE_LOCK")
            lines.append(
                f"| {s.index + 1} | `{s.section}` | {s.timeline_in:.2f}–{s.timeline_out:.2f}s ({s.duration:.2f}s) | "
                f"`{s.shot_role}` | `{s.clip_id}` | `{', '.join(fx) or 'clean'}` | {s.story_note} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"
