"""Pydantic data models shared by every engine stage."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

SectionLabel = Literal["intro", "verse", "build", "drop", "chorus", "bridge", "outro"]
TransitionType = Literal["hard", "flash", "dip_black"]
ColorLook = Literal["neutral", "warm_film", "cool_noir", "vivid_pop", "vintage_fade"]
ColorTemp = Literal["warm", "cool", "neutral"]
ShotRole = Literal["performer_vocal", "dance_rhythm", "reaction_cutaway", "establishing_wide"]
ToneMode = Literal["auto", "cinematic", "ironic_meme", "dance_hype"]
LoopMode = Literal["none", "ping_pong", "forward_loop"]
AspectRatio = Literal["16:9", "9:16", "1:1"]


class LyricWord(BaseModel):
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    text: str


class LyricLine(BaseModel):
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    text: str
    words: list[LyricWord] = Field(default_factory=list)


class AudioSection(BaseModel):
    label: SectionLabel
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    avg_energy: float = Field(ge=0.0, le=1.0)
    peak_energy: float = Field(ge=0.0, le=1.0)


class SongMood(BaseModel):
    energy: float = Field(default=0.5, ge=0.0, le=1.0)
    valence: float = Field(default=0.5, ge=0.0, le=1.0)
    tags: list[str] = Field(default_factory=list)


class AudioMap(BaseModel):
    source_path: str
    duration: float = Field(gt=0.0)
    sample_rate: int = 22050
    bpm: float = Field(gt=0.0)
    beat_interval: float = Field(gt=0.0)
    beats: list[float] = Field(default_factory=list)
    downbeats: list[float] = Field(default_factory=list)
    drops: list[float] = Field(default_factory=list)
    energy_times: list[float] = Field(default_factory=list)
    energy_curve: list[float] = Field(default_factory=list)
    vocal_curve: list[float] = Field(default_factory=list)
    lyrics: list[LyricLine] = Field(default_factory=list)
    sections: list[AudioSection] = Field(default_factory=list)
    mood: SongMood = Field(default_factory=SongMood)


class Palette(BaseModel):
    """Colour statistics of a shot, 0..1."""

    rgb: list[float] = Field(default_factory=lambda: [0.5, 0.5, 0.5])
    contrast: float = 0.2  # luma standard deviation
    saturation: float = 0.4


class CropBox(BaseModel):
    """Normalized region of the source frame to keep."""

    x: float = Field(default=0.0, ge=0.0, le=1.0)
    y: float = Field(default=0.0, ge=0.0, le=1.0)
    w: float = Field(default=1.0, gt=0.0, le=1.0)
    h: float = Field(default=1.0, gt=0.0, le=1.0)
    note: str = ""


class FaceBox(BaseModel):
    """Largest face, normalized to the full source frame."""

    cx: float
    cy: float
    h: float


class ShotLook(BaseModel):
    """What one stretch of footage looks and feels like. Shared by reference shots and user moments."""

    motion: float = 0.0
    energy: float = 0.0
    valence: float = 0.0
    closeness: float = 0.0
    face: FaceBox | None = None
    palette: Palette = Field(default_factory=Palette)
    embedding: str = ""


class ReferenceShot(ShotLook):
    shot_index: int
    start: float
    end: float
    group: str = "A"
    is_black: bool = False
    vocal: float = 0.0
    transition_in: TransitionType = "hard"
    on_beat: bool = False

    @property
    def duration(self) -> float:
        return self.end - self.start


class ReferenceGroup(BaseModel):
    """A recurring scene or character in the reference: everything that must be played by one actor."""

    id: str
    shot_count: int
    screen_time: float


class EditPattern(BaseModel):
    rule_id: str
    kind: str
    description: str
    value: float | str | bool


class ReferenceEditAST(BaseModel):
    source_name: str
    source_path: str | None = None
    is_preset: bool = False
    duration: float = Field(gt=0.0)
    fps: float = 30.0
    aspect: AspectRatio = "16:9"
    bpm: float = 120.0
    median_shot_sec: float = 1.6
    min_shot_sec: float = 0.5
    max_shot_sec: float = 4.5
    cuts_per_min: float = 36.0
    cut_on_beat_ratio: float = 0.85
    drop_acceleration_ratio: float = 2.0
    opening_hold_sec: float = 3.0
    preferred_look: ColorLook = "neutral"
    color_temp: ColorTemp = "neutral"
    avg_saturation: float = 0.45
    avg_brightness: float = 0.5
    transition_mix: dict[str, float] = Field(default_factory=dict)
    shots: list[ReferenceShot] = Field(default_factory=list)
    groups: list[ReferenceGroup] = Field(default_factory=list)
    patterns: list[EditPattern] = Field(default_factory=list)
    audio: AudioMap | None = None
    song_offset: float | None = Field(
        default=None, description="Set when the song is the reference's own recording: reference_time = song_time + offset."
    )


class Moment(ShotLook):
    """A usable stretch inside one continuous source shot; it never spans a cut that was already in the footage."""

    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    shot_start: float = Field(ge=0.0)
    shot_end: float = Field(gt=0.0)
    scene: int = 0
    mouth: float = 0.0
    speech: float = 0.0
    voice_hook: float = 0.0
    periodicity: float = 0.0
    clutter: float = 0.0
    sharpness: float = 0.0
    subject: float = 0.0
    focus_x: float = 0.5
    crop: CropBox = Field(default_factory=CropBox)


class IndexedClip(BaseModel):
    clip_id: str
    file_name: str
    file_path: str
    file_hash: str
    duration: float = Field(gt=0.0)
    fps: float = 30.0
    width: int = 1920
    height: int = 1080
    has_audio: bool = False
    contact_sheet_path: str | None = None
    moments: list[Moment] = Field(default_factory=list)
    curve_fps: float = 15.0
    motion_curve: list[float] = Field(default_factory=list)
    accent_curve: list[float] = Field(default_factory=list)
    mouth_curve: list[float] = Field(default_factory=list)
    logos: list[CropBox] = Field(default_factory=list, description="Burned-in logos that stay put over changing footage, normalized.")


class ClipIndex(BaseModel):
    clips_dir: str
    clip_count: int
    total_source_duration: float
    clips: list[IndexedClip] = Field(default_factory=list)


class TimelineSegment(BaseModel):
    index: int
    section: SectionLabel
    clip_id: str
    source_path: str
    source_name: str
    src_in: float = Field(ge=0.0)
    src_out: float = Field(gt=0.0)
    timeline_in: float = Field(ge=0.0)
    timeline_out: float = Field(gt=0.0)
    duration: float = Field(gt=0.0)
    transition_in: TransitionType = "hard"
    crop_box: CropBox = Field(default_factory=CropBox)
    speed: float = Field(default=1.0, ge=0.75, le=1.35)
    loop_mode: LoopMode = "none"
    loop_cycle_sec: float = Field(default=0.0, ge=0.0, description="Source seconds in one loop pass.")
    logos: list[tuple[int, int, int, int]] = Field(default_factory=list, description="Logo boxes to paint out, source pixels (x, y, w, h).")
    blackout: bool = False
    punch_in_audio: bool = False
    is_hero_motif: bool = False
    shot_role: ShotRole = "performer_vocal"
    source_palette: Palette = Field(default_factory=Palette)
    target_palette: Palette | None = None
    has_vocal: bool = False
    lyric_text: str = ""
    beat_aligned: bool = True
    beat_fit: float = 0.0
    ref_shot_index: int | None = None
    ref_start: float | None = None
    ref_end: float | None = None
    ref_group: str = "A"
    story_note: str = ""


class TitleCard(BaseModel):
    text: str
    subtitle: str = ""
    start: float = Field(ge=0.0)
    duration: float = Field(gt=0.0)


class CastEntry(BaseModel):
    """One reference group (or song role) and the user's scene that plays it."""

    group: str
    clip_id: str
    source_name: str
    scene: int
    shot_count: int = 0


class TimelineIR(BaseModel):
    schema_version: str = "4.0"
    project_name: str
    variant_id: str
    variant_title: str
    variant_tagline: str
    director_style: str
    tone: ToneMode = "auto"
    aspect: AspectRatio = "16:9"
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    music_path: str
    target_duration: float = Field(gt=0.0)
    bpm: float = 120.0
    look: ColorLook = "neutral"
    segments: list[TimelineSegment] = Field(default_factory=list)
    casting: list[CastEntry] = Field(default_factory=list)
    titles: list[TitleCard] = Field(default_factory=list)
    lyrics: list[LyricLine] = Field(default_factory=list)
    validation_notes: list[str] = Field(default_factory=list)


class ValidationReport(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)
    repairs: list[str] = Field(default_factory=list)
    segment_count: int = 0
    total_duration: float = 0.0


class RenderQAReport(BaseModel):
    ok: bool
    output_path: str
    expected_duration: float
    actual_duration: float
    duration_delta: float
    width: int
    height: int
    has_video: bool
    has_audio: bool
    file_size_bytes: int
    notes: list[str] = Field(default_factory=list)


class CriticReport(BaseModel):
    """Measurements taken from the rendered MP4. No composite score: each number stands on its own."""

    ok: bool
    failures: list[str] = Field(default_factory=list)
    metrics: dict[str, float] = Field(default_factory=dict)
    audit_sheet_path: str | None = None
