"""Director: turns a reference (or the song alone) into a cut list played by the user's footage.

1. Slots: when each shot starts and ends, which reference scene it stands for, how it should feel.
2. Casting: every recurring reference scene is played by one scene of the user's footage.
3. Placement: inside the cast scene, pick the source time whose movement lands on the beats.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace

import numpy as np
from scipy.optimize import linear_sum_assignment

from .media import resolution_for_aspect
from .models import (
    AspectRatio,
    AudioMap,
    AudioSection,
    CastEntry,
    ClipIndex,
    CropBox,
    IndexedClip,
    LoopMode,
    LyricLine,
    Moment,
    Palette,
    ReferenceEditAST,
    ReferenceShot,
    ShotRole,
    TimelineIR,
    TimelineSegment,
    TitleCard,
    ToneMode,
    TransitionType,
)
from .validator import validate_and_repair_timeline
from .vision import embed_texts, rank01, unpack

FPS = 30.0
_SPEEDS = (1.0, 0.96, 1.04, 0.92, 1.08)
_MAX_ZOOM = 1.7
_MIN_SLOT = 0.30


@dataclass(frozen=True)
class Variant:
    id: str
    title: str
    tagline: str
    follow_reference: bool
    recast: bool = False


VARIANTS = (
    Variant("cut_01_reference", "레퍼런스 그대로", "컷 순서, 길이, 색을 레퍼런스에 맞춘 컷", True),
    Variant("cut_02_recast", "배역 바꾸기", "같은 구성에 다른 장면을 앉힌 컷", True, recast=True),
    Variant("cut_03_song", "노래 우선", "가사 구절과 박자를 따라 새로 짠 컷", False),
)


@dataclass(frozen=True)
class Slot:
    start: float
    end: float
    group: str
    motion: float = 0.5
    energy: float = 0.5
    valence: float = 0.5
    closeness: float = 0.5
    face_h: float | None = None
    vocal: float = 0.0
    lyric: str = ""
    black: bool = False
    transition: TransitionType = "hard"
    palette: Palette | None = None
    shot: ReferenceShot | None = None

    @property
    def duration(self) -> float:
        return self.end - self.start


@dataclass
class _Shot:
    """One continuous source shot restricted to one scene."""

    clip: IndexedClip
    start: float
    end: float
    moments: list[Moment]


@dataclass
class _Scene:
    id: int
    shots: list[_Shot] = field(default_factory=list)
    profile: dict[str, float] = field(default_factory=dict)
    vector: np.ndarray = field(default_factory=lambda: np.zeros(768, dtype=np.float32))
    penalty: float = 0.0

    @property
    def seconds(self) -> float:
        return sum(s.end - s.start for s in self.shots)

    @property
    def clip_ids(self) -> set[str]:
        return {s.clip.clip_id for s in self.shots}


class _Library:
    """The user's footage as scenes, with every feature expressed as a rank inside this library."""

    def __init__(self, index: ClipIndex):
        self.moments = [m for c in index.clips for m in c.moments]
        owners = [c for c in index.clips for _ in c.moments]
        if not self.moments:
            raise ValueError("The clip index has no usable footage.")
        face = np.array([m.face.h if m.face else 0.0 for m in self.moments])
        self.vectors = np.stack([unpack(m.embedding) for m in self.moments])
        self.ranks = {
            "motion": rank01([m.motion for m in self.moments]),
            "energy": rank01([m.energy for m in self.moments]),
            "valence": rank01([m.valence for m in self.moments]),
            "closeness": 0.5 * rank01([m.closeness for m in self.moments]) + 0.5 * rank01(face),
            "vocal": rank01([m.mouth for m in self.moments]),
        }
        self.motion_sorted = np.sort([m.motion for m in self.moments])
        self.mouth_top = float(np.percentile([m.mouth for m in self.moments], 90)) + 1e-6
        blur = 1.0 - rank01([m.sharpness for m in self.moments])
        self.flaw = np.array([1.1 * m.clutter for m in self.moments]) + 0.7 * np.clip(blur - 0.6, 0.0, 1.0)
        # No readable subject: motion blur, fabric, floor. Faces are always readable.
        self.flaw += np.array([0.0 if m.face else 1.4 * float(np.clip((-m.subject - 0.005) / 0.02, 0.0, 1.0)) for m in self.moments])
        self.position = {id(m): i for i, m in enumerate(self.moments)}

        self.scenes: dict[int, _Scene] = {}
        for clip, m in zip(owners, self.moments):
            scene = self.scenes.setdefault(m.scene, _Scene(m.scene))
            last = scene.shots[-1] if scene.shots else None
            if last and last.clip is clip and last.moments[-1].shot_start == m.shot_start and m.start <= last.end + 0.01:
                last.moments.append(m)
                last.end = m.end
            else:
                scene.shots.append(_Shot(clip, m.start, m.end, [m]))
        for scene in self.scenes.values():
            idx = [self.position[id(m)] for s in scene.shots for m in s.moments]
            scene.profile = {k: float(v[idx].mean()) for k, v in self.ranks.items()}
            centre = self.vectors[idx].mean(0)
            scene.vector = centre / (np.linalg.norm(centre) + 1e-9)
            scene.penalty = float(self.flaw[idx].mean())

        self.curves = {
            c.clip_id: tuple(np.array(v, dtype=np.float32) for v in (c.motion_curve, c.accent_curve, c.mouth_curve)) for c in index.clips
        }
        self.used = {c.clip_id: np.zeros(len(c.motion_curve) + 1, dtype=np.float32) for c in index.clips}

    def reset_usage(self) -> None:
        for u in self.used.values():
            u[:] = 0.0


# ---------------------------------------------------------------------------------------------- slots


def _frame(t: float) -> float:
    return round(round(t * FPS) / FPS, 4)


def _mean_curve(times: list[float], values: list[float], a: float, b: float) -> float:
    return float(np.interp(np.linspace(a, b, 8), times, values).mean()) if times else 0.0


def _section_at(sections: list[AudioSection], t: float) -> AudioSection:
    return next((s for s in sections if s.start <= t < s.end), sections[-1])


def _lyric_between(lyrics: list[LyricLine], a: float, b: float) -> str:
    return " ".join(ln.text for ln in lyrics if min(b, ln.end) - max(a, ln.start) >= min(0.25, (b - a) * 0.5))


def _with_song(slot: Slot, song: AudioMap) -> Slot:
    lyric = _lyric_between(song.lyrics, slot.start, slot.end)
    level = _mean_curve(song.energy_times, song.vocal_curve, slot.start, slot.end)
    # Transcription misses sung lines over loud drums, so the vocal band still counts where there is no lyric.
    return replace(slot, lyric=lyric, vocal=1.0 if lyric else 0.7 * level)


def _reference_slots(song: AudioMap, ref: ReferenceEditAST, limit: float) -> list[Slot]:
    """Rebuild the reference cut list on the song's own timeline."""
    ranks = {
        "motion": rank01([s.motion for s in ref.shots]),
        "energy": rank01([s.energy for s in ref.shots]),
        "valence": rank01([s.valence for s in ref.shots]),
        "closeness": 0.5 * rank01([s.closeness for s in ref.shots]) + 0.5 * rank01([s.face.h if s.face else 0.0 for s in ref.shots]),
    }

    def slot(shot: ReferenceShot, a: float, b: float) -> Slot:
        i = shot.shot_index
        return Slot(
            start=a,
            end=b,
            group=shot.group,
            face_h=shot.face.h if shot.face else None,
            black=shot.is_black,
            transition=shot.transition_in,
            palette=None if shot.is_black else shot.palette,
            shot=shot,
            **{k: float(v[i]) for k, v in ranks.items()},
        )

    slots: list[Slot] = []
    covered = 0.0
    if ref.song_offset is not None:
        # Same recording: the reference's own cut times are already right for this song.
        for shot in ref.shots:
            a, b = _frame(max(0.0, shot.start - ref.song_offset)), _frame(min(limit, shot.end - ref.song_offset))
            if b - a >= 2 / FPS:
                slots.append(slot(shot, a, b))
        if slots:
            covered = slots[-1].end
            slots[0] = replace(slots[0], start=0.0)
    if limit - covered < _MIN_SLOT:
        if slots:
            slots[-1] = replace(slots[-1], end=_frame(limit))
        return slots

    beats = np.array(song.beats)
    sections = ref.audio.sections if ref.audio else [AudioSection(label="verse", start=0.0, end=ref.duration, avg_energy=0.5, peak_energy=0.5)]
    ref_level = rank01([s.avg_energy for s in sections])
    song_level = rank01([s.avg_energy for s in song.sections])
    per_beat = 60.0 / ref.bpm
    pointer = {i: 0 for i in range(len(sections))}

    def time_of(beat: float) -> float:
        whole = np.arange(len(beats))
        if beat > len(beats) - 1:
            return float(beats[-1] + (beat - len(beats) + 1) * song.beat_interval)
        return float(np.interp(beat, whole, beats))

    for si, section in enumerate(song.sections):
        a, b = max(_frame(section.start), covered), _frame(min(section.end, limit))
        if b - a < _MIN_SLOT:
            continue
        where = section.start / song.duration

        def mismatch(i: int) -> float:
            label = 0.0 if sections[i].label == section.label else 0.3
            return abs(float(ref_level[i] - song_level[si])) + label + 0.4 * abs(sections[i].start / ref.duration - where)

        ri = min(range(len(sections)), key=mismatch)
        inside = [s for s in ref.shots if min(s.end, sections[ri].end) - max(s.start, sections[ri].start) >= 0.15]
        cursor, beat = a, float(np.interp(a, beats, np.arange(len(beats))))
        while b - cursor >= _MIN_SLOT:
            shot = inside[pointer[ri] % len(inside)]
            pointer[ri] += 1
            seen = min(shot.end, sections[ri].end) - max(shot.start, sections[ri].start)
            # Keep the reference's length in beats, on the half-beat grid; the picture leads the beat by one frame.
            beat = max(math.floor(beat * 2 + 1.01) / 2, round((beat + seen / per_beat) * 2) / 2)
            end = _frame(time_of(beat) - 1 / FPS)
            if end - cursor < _MIN_SLOT:
                continue
            if b - end < _MIN_SLOT * 1.5:
                end = _frame(b)
            slots.append(slot(shot, cursor, end))
            cursor = end
        covered = b
    slots[-1] = replace(slots[-1], end=_frame(limit))
    return slots


def _song_slots(song: AudioMap, ref: ReferenceEditAST, limit: float) -> list[Slot]:
    """Phrase-first cutting. Pace comes from the reference or preset, boundaries from bars and lyric lines."""
    beats = [b for b in song.beats if b < limit - _MIN_SLOT]
    base = float(np.clip(60.0 / ref.cuts_per_min / song.beat_interval, 2.0, 8.0))
    level = rank01([s.avg_energy for s in song.sections])
    phrase_starts = {int(np.argmin(np.abs(np.array(song.beats) - ln.start))) for ln in song.lyrics}
    downbeats = {round(d, 3) for d in song.downbeats}

    bounds = [0.0]
    i = 0
    while i < len(beats):
        section = _section_at(song.sections, beats[i] + 0.01)
        lift = float(level[song.sections.index(section)])
        want = 2 ** round(math.log2(max(1.0, base * (1.9 - 1.3 * lift))))
        ahead = range(i + 1, min(len(beats), i + int(want * 1.5) + 1))
        if not ahead:
            break

        def fit(j: int) -> float:
            cost = abs(j - i - want) / want
            cost -= 0.55 if j in phrase_starts else 0.0
            cost -= 0.30 if round(song.beats[j], 3) in downbeats else 0.0
            return cost - (0.9 if any(abs(song.beats[j] - s.start) < 0.05 for s in song.sections) else 0.0)

        i = min(ahead, key=fit)
        at = _frame(song.beats[i] - 1 / FPS)
        if at - bounds[-1] >= _MIN_SLOT and limit - at >= _MIN_SLOT:
            bounds.append(at)
    bounds.append(_frame(limit))

    spans = list(zip(bounds[:-1], bounds[1:]))
    energy = rank01([_mean_curve(song.energy_times, song.energy_curve, a, b) for a, b in spans])
    slots: list[Slot] = []
    for k, ((a, b), e) in enumerate(zip(spans, energy)):
        lyric = _lyric_between(song.lyrics, a, b)
        loud = _section_at(song.sections, (a + b) / 2).label in ("drop", "chorus")
        # Singer on the words, movement on the hook, two alternating scenes in between.
        quiet = "CD"[k // 2 % 2]
        group = ("A" if k % 3 != 2 else quiet) if lyric else ("B" if loud or e > 0.6 else quiet)
        if loud and k % 2:
            group = "B"
        slots.append(
            Slot(
                start=a,
                end=b,
                group=group,
                motion=float(e),
                energy=float(0.7 * e + 0.3 * song.mood.energy),
                valence=song.mood.valence,
                closeness={"A": 0.8, "B": 0.3, "C": 0.5, "D": 0.3}[group],
            )
        )
    return slots


# -------------------------------------------------------------------------------------------- casting


def _cast(slots: list[Slot], lib: _Library, hero_clip: str | None, avoid: dict[str, int], song: AudioMap) -> dict[str, int]:
    """Assign one library scene to every group; busier groups are served first and repeats cost extra."""
    live = [s for s in slots if not s.black]
    need: dict[str, float] = {}
    for s in live:
        need[s.group] = need.get(s.group, 0.0) + s.duration
    groups = sorted(need, key=need.__getitem__, reverse=True)
    scenes = list(lib.scenes.values())
    # Motion is measured on the frames; energy and valence are a model's guess from stills, so they weigh less.
    weights = {"motion": 2.0, "energy": 0.5, "valence": 0.4, "closeness": 1.0}

    cost = np.zeros((len(groups), len(scenes)))
    for gi, g in enumerate(groups):
        mine = [s for s in live if s.group == g]
        w = np.array([s.duration for s in mine]) / need[g]
        want = {k: float(np.dot(w, [getattr(s, k) for s in mine])) for k in weights}
        vocal = float(np.dot(w, [s.vocal for s in mine]))
        embeddings = [unpack(s.shot.embedding) for s in mine if s.shot]
        look = np.mean(embeddings, axis=0) if embeddings else None
        for ci, scene in enumerate(scenes):
            c = sum(wk * abs(want[k] - scene.profile[k]) for k, wk in weights.items())
            c += 0.6 * vocal * (1.0 - scene.profile["vocal"])
            c += 0.9 * scene.penalty + 1.6 * max(0.0, 1.0 - scene.seconds / need[g])
            # Matching motion never makes up for a picture nobody can read.
            c += 4.0 * max(0.0, scene.penalty - 0.7)
            # A role with a lot of screen time needs footage worth looking at.
            c += 0.8 * (need[g] / sum(need.values())) * (1.0 - max(scene.profile["motion"], scene.profile["vocal"]))
            if look is not None:
                c -= 1.5 * float(look @ scene.vector)
            cost[gi, ci] = c * (1.0 + need[g] / sum(need.values()))
        if g in avoid:
            cost[gi, [s.id for s in scenes].index(avoid[g])] += 1.5

    if hero_clip:
        key = hero_clip.lower()
        hero = [ci for ci, s in enumerate(scenes) if any(key == sh.clip.clip_id or key in sh.clip.file_name.lower() for sh in s.shots)]
        loud = {g: sum(s.duration for s in live if s.group == g and _section_at(song.sections, (s.start + s.end) / 2).label in ("drop", "chorus")) for g in groups}
        if hero:
            cost[groups.index(max(loud, key=loud.__getitem__)), hero] -= 10.0

    rounds = math.ceil(len(groups) / len(scenes))
    tiled = np.concatenate([cost + 0.7 * r for r in range(rounds)], axis=1)
    rows, cols = linear_sum_assignment(tiled)
    return {groups[r]: scenes[c % len(scenes)].id for r, c in zip(rows, cols)}


# ------------------------------------------------------------------------------------------ placement


@dataclass(frozen=True)
class _Pick:
    score: float
    shot: _Shot
    src_in: float
    speed: float
    moment: Moment
    beat_fit: float


def _window_mean(curve: np.ndarray, starts: np.ndarray, length: int) -> np.ndarray:
    total = np.concatenate([[0.0], np.cumsum(curve)])
    hi = np.minimum(starts + length, len(curve))
    return (total[hi] - total[starts]) / np.maximum(hi - starts, 1)


def _best_source(slot: Slot, scene: _Scene, lib: _Library, beats: np.ndarray, lyric_sim: np.ndarray | None, last_end: dict[str, float]) -> _Pick | None:
    inside = beats[(beats >= slot.start - 0.05) & (beats < slot.end - 0.08)] - slot.start
    if slot.duration < 1.2:
        # A short shot has one job: land one movement right after the cut.
        inside = np.array([0.10]) if inside.size == 0 else inside[:1] + (0.07 if inside[0] < 0.07 else 0.0)
    best: _Pick | None = None
    for shot in scene.shots:
        motion, accent, mouth = lib.curves[shot.clip.clip_id]
        fps = shot.clip.curve_fps
        starts_of = np.array([m.start for m in shot.moments])
        for speed in _SPEEDS:
            need = slot.duration * speed
            if shot.end - shot.start < need:
                continue
            src = np.arange(shot.start, shot.end - need + 1e-6, 1 / fps)
            at = np.minimum((src * fps).astype(int), len(motion) - 1)
            length = max(1, int(need * fps))
            level = _window_mean(motion, at, length)
            hits = np.zeros(len(src))
            for b in inside:
                k = np.clip(np.round((src + b * speed) * fps).astype(int), 0, len(accent) - 1)
                hits += np.maximum(accent[k], 0.7 * np.maximum(accent[np.maximum(k - 1, 0)], accent[np.minimum(k + 1, len(accent) - 1)]))
            background = _window_mean(accent, at, length) + 0.0008
            fit = np.clip((hits / max(1, len(inside))) / (background * 3.0), 0.0, 1.5)

            owner = np.clip(np.searchsorted(starts_of, src + need * 0.4, "right") - 1, 0, len(shot.moments) - 1)
            ids = np.array([lib.position[id(m)] for m in shot.moments])[owner]
            motion_rank = np.searchsorted(lib.motion_sorted, level) / len(lib.motion_sorted)
            score = 1.3 * fit - 1.3 * np.abs(motion_rank - slot.motion)
            score -= 0.6 * np.abs(lib.ranks["energy"][ids] - slot.energy) + 0.4 * np.abs(lib.ranks["valence"][ids] - slot.valence)
            score -= 0.6 * np.abs(lib.ranks["closeness"][ids] - slot.closeness)
            score += 1.2 * slot.vocal * np.clip(_window_mean(mouth, at, length) / lib.mouth_top, 0.0, 1.0)
            score -= 1.0 * lib.flaw[ids] + 1.6 * np.clip(_window_mean(lib.used[shot.clip.clip_id], at, length), 0.0, 1.5)
            score -= 2.0 * abs(speed - 1.0)
            ahead = src - last_end.get(shot.clip.clip_id, -99.0)
            score += np.where((ahead >= 0.15) & (ahead < 6.0), 0.25, 0.0)
            if lyric_sim is not None:
                score += 0.5 * lyric_sim[ids]
            i = int(np.argmax(score))
            if best is None or score[i] > best.score:
                best = _Pick(float(score[i]), shot, float(src[i]), speed, shot.moments[owner[i]], float(fit[i]))
    return best


def _frame_crop(moment: Moment, clip: IndexedClip, slot: Slot, aspect: float) -> CropBox:
    """Largest clean region at the output aspect, tightened toward the reference's face size."""
    base = moment.crop
    pw, ph = base.w * clip.width, base.h * clip.height
    w, h = (ph * aspect, ph) if pw / ph > aspect else (pw, pw / aspect)
    if moment.face and slot.face_h:
        have = moment.face.h * clip.height / h
        zoom = float(np.clip(slot.face_h / max(have, 1e-3), 1.0, _MAX_ZOOM))
        w, h = w / zoom, h / zoom
    fw, fh = w / clip.width, h / clip.height
    cx = moment.face.cx if moment.face else moment.focus_x
    # Eyes sit a little above centre.
    cy = moment.face.cy + 0.10 * fh if moment.face else base.y + base.h / 2
    x = float(np.clip(cx - fw / 2, base.x, max(base.x, base.x + base.w - fw)))
    y = float(np.clip(cy - fh / 2, base.y, max(base.y, base.y + base.h - fh)))
    return CropBox(x=round(x, 5), y=round(y, 5), w=round(min(fw, 1.0), 5), h=round(min(fh, 1.0), 5), note=base.note)


def _split(slot: Slot, longest: float, beats: np.ndarray) -> list[Slot]:
    """Break a slot that no source shot can fill, on the beat nearest to equal parts."""
    parts = math.ceil(slot.duration / max(longest * 0.95, 0.4))
    edges = [slot.start]
    for k in range(1, parts):
        ideal = slot.start + slot.duration * k / parts
        near = beats[np.abs(beats - ideal) < 0.35]
        at = _frame((near[np.argmin(np.abs(near - ideal))] - 1 / FPS) if near.size else ideal)
        if at - edges[-1] >= _MIN_SLOT and slot.end - at >= _MIN_SLOT:
            edges.append(at)
    edges.append(slot.end)
    return [replace(slot, start=a, end=b, transition=slot.transition if i == 0 else "hard") for i, (a, b) in enumerate(zip(edges[:-1], edges[1:]))]


def _role(slot: Slot, moment: Moment, motion_rank: float) -> ShotRole:
    if slot.vocal >= 0.5 and moment.face:
        return "performer_vocal"
    if motion_rank >= 0.55:
        return "dance_rhythm"
    return "establishing_wide" if slot.closeness < 0.3 else "reaction_cutaway"


def _tone_shift(slot: Slot, tone: ToneMode) -> Slot:
    if tone == "cinematic":
        return replace(slot, motion=slot.motion * 0.7, energy=slot.energy * 0.7)
    if tone == "dance_hype":
        return replace(slot, motion=0.4 + 0.6 * slot.motion, energy=0.4 + 0.6 * slot.energy)
    if tone == "ironic_meme":
        return replace(slot, valence=0.5 + 0.5 * slot.valence, closeness=0.3 + 0.7 * slot.closeness)
    return slot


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
    tone: ToneMode = "auto",
    hero_clip: str | None = None,
    keep_clip_audio: bool = True,
    enable_micro_loops: bool = True,
) -> list[TimelineIR]:
    lib = _Library(clip_index)
    limit = _frame(min(audio_map.duration, target_duration or audio_map.duration))
    beats = np.array(audio_map.beats)
    final_aspect: AspectRatio = aspect or ref_ast.aspect
    width, height = resolution_for_aspect(final_aspect, target_long=long_edge)
    # A new seed is a new roll: it nudges casting and placement, never the timing.
    rng = np.random.default_rng(seed)
    if seed != 42:
        for scene in lib.scenes.values():
            scene.penalty += float(rng.uniform(0.0, 0.5))
        lib.flaw = lib.flaw + rng.uniform(0.0, 0.35, len(lib.flaw))

    timelines: list[TimelineIR] = []
    first_cast: dict[str, int] = {}
    for variant in VARIANTS[: max(1, n_variants)]:
        lib.reset_usage()
        follows = variant.follow_reference and bool(ref_ast.shots)
        slots = _reference_slots(audio_map, ref_ast, limit) if follows else _song_slots(audio_map, ref_ast, limit)
        slots = [_tone_shift(_with_song(s, audio_map), tone) for s in slots]
        cast = _cast(slots, lib, hero_clip, first_cast if variant.recast else {}, audio_map)
        if not variant.recast:
            first_cast = cast
        texts = sorted({s.lyric or story_prompt for s in slots if s.lyric or story_prompt})
        similarity: dict[str, np.ndarray] = {}
        if texts:
            raw = embed_texts(texts) @ lib.vectors.T
            similarity = {t: rank01(row) - 0.5 for t, row in zip(texts, raw)}
        segments = _place(slots, cast, lib, beats, similarity, audio_map, width / height, dance_loops=enable_micro_loops and tone == "dance_hype")
        if keep_clip_audio and tone == "ironic_meme":
            _punch_in_voice(segments, audio_map, clip_index)

        counts = {g: sum(s.ref_group == g and not s.blackout for s in segments) for g in cast}
        casting = []
        for g in sorted(cast, key=lambda g: next((s.index for s in segments if s.ref_group == g), 10**6)):
            shown = [s for s in segments if s.ref_group == g and not s.blackout]
            if shown:
                lead = max({s.clip_id for s in shown}, key=lambda c: sum(s.duration for s in shown if s.clip_id == c))
                name = next(s.source_name for s in shown if s.clip_id == lead)
                casting.append(CastEntry(group=g, clip_id=lead, source_name=name, scene=cast[g], shot_count=counts[g]))

        timeline = TimelineIR(
            project_name=project_name,
            variant_id=variant.id,
            variant_title=variant.title,
            variant_tagline=variant.tagline if ref_ast.shots or not variant.follow_reference else "프리셋 속도에 맞춘 컷",
            director_style="reference" if follows else "song",
            tone=tone,
            aspect=final_aspect,
            width=width,
            height=height,
            fps=FPS,
            music_path=audio_map.source_path,
            target_duration=limit,
            bpm=audio_map.bpm,
            look=ref_ast.preferred_look,
            segments=segments,
            casting=casting,
            titles=[TitleCard(text=project_name, subtitle=story_prompt[:46], start=0.4, duration=min(2.6, limit * 0.2))] if project_name else [],
            lyrics=[ln.model_copy(update={"end": min(ln.end, limit)}) for ln in audio_map.lyrics if ln.start < limit - 0.2],
        )
        repaired, report = validate_and_repair_timeline(timeline, clip_index)
        if not report.ok:
            raise RuntimeError(f"Timeline validation failed: {report.errors}")
        timelines.append(repaired)
    return timelines


def _same_motif(a: Slot, b: Slot) -> bool:
    """The reference shows the same short image again, so the remake repeats the same moment too."""
    if not a.shot or not b.shot or b.duration > a.duration + 0.5 / FPS or a.duration - b.duration > 0.12 or a.duration > 2.5:
        return False
    colour = max(abs(x - y) for x, y in zip(a.shot.palette.rgb, b.shot.palette.rgb))
    return colour < 0.06 and float(unpack(a.shot.embedding) @ unpack(b.shot.embedding)) > 0.95



def _place(
    slots: list[Slot],
    cast: dict[str, int],
    lib: _Library,
    beats: np.ndarray,
    similarity: dict[str, np.ndarray],
    song: AudioMap,
    aspect: float,
    dance_loops: bool,
) -> list[TimelineSegment]:
    segments: list[TimelineSegment] = []
    last_end: dict[str, float] = {}
    motifs: list[tuple[Slot, _Pick]] = []
    loudest = max(cast, key=lambda g: sum(s.duration for s in slots if s.group == g and _section_at(song.sections, s.start).label in ("drop", "chorus")))
    queue = list(slots)
    while queue:
        slot = queue.pop(0)
        section = _section_at(song.sections, (slot.start + slot.end) / 2).label
        common = dict(
            index=len(segments),
            section=section,
            timeline_in=slot.start,
            timeline_out=slot.end,
            duration=round(slot.duration, 4),
            transition_in="hard" if slot.black else slot.transition,
            has_vocal=slot.vocal >= 0.5,
            lyric_text=slot.lyric,
            beat_aligned=bool(beats.size and np.abs(np.concatenate([beats, beats + song.beat_interval / 2]) - slot.start).min() <= 0.06),
            ref_shot_index=slot.shot.shot_index if slot.shot else None,
            ref_start=slot.shot.start if slot.shot else None,
            ref_end=slot.shot.end if slot.shot else None,
            ref_group=slot.group,
        )
        if slot.black:
            any_shot = next(iter(lib.scenes.values())).shots[0]
            clip = any_shot.clip
            segments.append(
                TimelineSegment(**common, clip_id=clip.clip_id, source_path=clip.file_path, source_name=clip.file_name,
                                src_in=0.0, src_out=round(slot.duration, 4), blackout=True, story_note="암전")
            )
            continue

        scene = lib.scenes[cast[slot.group]]
        longest = max(s.end - s.start for s in scene.shots)
        loop: LoopMode = "none"
        cycle = 0.0
        again = next((p for s, p in motifs if s.group == slot.group and _same_motif(s, slot)), None)
        pick = again or _best_source(slot, scene, lib, beats, similarity.get(slot.lyric), last_end)
        if pick and slot.shot and not again:
            motifs.append((slot, pick))
        if pick is None and slot.duration >= 2 * _MIN_SLOT:
            parts = _split(slot, longest, beats)
            if len(parts) > 1:
                queue[:0] = parts
                continue
        if pick is None:
            # The only footage for this role is shorter than the shot: bounce it.
            cycle = round(longest, 4)
            pick = _best_source(replace(slot, end=slot.start + longest * 0.9), scene, lib, beats, None, last_end)
            if pick is None:
                raise RuntimeError(f"No footage fits the shot at {slot.start:.2f}s.")
            loop, cycle = "ping_pong", round(longest * 0.9 * pick.speed, 4)
        elif dance_loops and section in ("drop", "chorus") and pick.moment.periodicity >= 0.35 and slot.duration >= 3 * song.beat_interval:
            loop, cycle = "ping_pong", round(song.beat_interval * pick.speed, 4)

        clip = pick.shot.clip
        span = cycle if loop != "none" else slot.duration * pick.speed
        src_in = round(pick.src_in, 4)
        src_out = round(min(src_in + span, clip.duration), 4)
        a, b = int(src_in * clip.curve_fps), max(int(src_in * clip.curve_fps) + 1, int(src_out * clip.curve_fps))
        lib.used[clip.clip_id][a:b] += 1.0
        last_end[clip.clip_id] = src_out
        motion_rank = float(lib.ranks["motion"][lib.position[id(pick.moment)]])
        segments.append(
            TimelineSegment(
                **common,
                clip_id=clip.clip_id,
                source_path=clip.file_path,
                source_name=clip.file_name,
                src_in=src_in,
                src_out=src_out,
                crop_box=_frame_crop(pick.moment, clip, slot, aspect),
                logos=[
                    (round(b.x * clip.width), round(b.y * clip.height), max(2, round(b.w * clip.width)), max(2, round(b.h * clip.height)))
                    for b in clip.logos
                ],
                speed=pick.speed,
                loop_mode=loop,
                loop_cycle_sec=cycle,
                is_hero_motif=slot.group == loudest and section in ("drop", "chorus"),
                shot_role=_role(slot, pick.moment, motion_rank),
                source_palette=pick.moment.palette,
                target_palette=slot.palette,
                beat_fit=round(pick.beat_fit, 3),
                story_note=f"{slot.group} 역할" + (f" · {slot.lyric[:24]}" if slot.lyric else ""),
            )
        )
    return segments


def _punch_in_voice(segments: list[TimelineSegment], song: AudioMap, index: ClipIndex) -> None:
    """Let the source clip's own shout play over a ducked song in the shot that leads into the main lift."""
    clips = {c.clip_id: c for c in index.clips}
    for drop in sorted(song.drops, reverse=True):
        before = next((s for s in reversed(segments) if s.timeline_out <= drop + 0.1 and s.duration >= 0.8 and not s.blackout), None)
        if before and drop - before.timeline_out < 0.2 and clips[before.clip_id].has_audio:
            hook = max((m.voice_hook for m in clips[before.clip_id].moments if m.start < before.src_out and m.end > before.src_in), default=0.0)
            if hook >= 0.35:
                before.punch_in_audio = True
                return


def render_storyboard_markdown(timelines: list[TimelineIR]) -> str:
    lines = ["# STORYBOARD", ""]
    for tl in timelines:
        lines += [
            f"## {tl.variant_title} (`{tl.variant_id}`)",
            f"{tl.variant_tagline}. {len(tl.segments)} cuts, {tl.target_duration:.1f}s, {tl.bpm:.1f} BPM.",
            "",
            "Cast: " + ", ".join(f"{c.group} = `{c.clip_id}` {c.source_name} ({c.shot_count})" for c in tl.casting),
            "",
            "| # | Section | Time | Group | Ref shot | Clip | Source | Speed | Lyric |",
            "|---:|---|---|---|---|---|---|---:|---|",
        ]
        for s in tl.segments:
            ref = f"{s.ref_start:.2f}-{s.ref_end:.2f}s" if s.ref_start is not None and s.ref_end is not None else "-"
            clip = "black" if s.blackout else f"`{s.clip_id}`"
            loop = f" {s.loop_mode}" if s.loop_mode != "none" else ""
            lines.append(
                f"| {s.index + 1} | {s.section} | {s.timeline_in:.2f}-{s.timeline_out:.2f}s | {s.ref_group} | {ref} | {clip} "
                f"| {s.src_in:.2f}-{s.src_out:.2f}s{loop} | {s.speed:.2f} | {s.lyric_text[:40]} |"
            )
        lines.append("")
    return "\n".join(lines)
