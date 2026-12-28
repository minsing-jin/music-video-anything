"""Core Pydantic data models (v3 — generalized Vocal/Lyric/ShotRole/SyncMode MV architecture)."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


SectionLabel = Literal["intro", "verse", "build", "drop", "chorus", "bridge", "outro"]
TransitionType = Literal["hard", "flash", "dissolve", "dip_black", "wipe_left"]
ColorLook = Literal["neutral", "warm_film", "cool_noir", "vivid_pop", "vintage_fade"]
ColorTemp = Literal["warm", "cool", "neutral"]
ShotSize = Literal["closeup", "medium", "wide"]
ShotRole = Literal["performer_vocal", "dance_rhythm", "reaction_cutaway", "establishing_wide"]
SyncMode = Literal["phrase_sync", "hybrid_sync", "ai_lipsync_ready"]
MotionPreset = Literal["none", "push_in", "pull_out", "punch_beat", "pan_right"]
AspectRatio = Literal["16:9", "9:16", "1:1"]


class LyricLine(BaseModel):
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    text: str
    has_vocal: bool = True
    energy: float = Field(default=0.5, ge=0.0, le=1.0)


class AudioSection(BaseModel):
    label: SectionLabel
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    avg_energy: float = Field(ge=0.0, le=1.0)
    peak_energy: float = Field(ge=0.0, le=1.0)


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


class ReferenceShot(BaseModel):
    shot_index: int
    start: float
    end: float
    duration: float
    avg_brightness: float
    avg_saturation: float
    motion_score: float
    shot_role: ShotRole = "performer_vocal"
    transition_in: TransitionType = "hard"
    on_beat: bool = False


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
    motion_style: MotionPreset = "none"
    shots: list[ReferenceShot] = Field(default_factory=list)
    patterns: list[EditPattern] = Field(default_factory=list)


class CropBox(BaseModel):
    """Normalized [0..1] clean content region excluding detected stream chat sidebars / black bars."""
    x: float = Field(default=0.0, ge=0.0, le=0.5)
    y: float = Field(default=0.0, ge=0.0, le=0.5)
    w: float = Field(default=1.0, gt=0.2, le=1.0)
    h: float = Field(default=1.0, gt=0.2, le=1.0)
    has_sidebar: bool = False
    sidebar_note: str = ""


class ClipWindow(BaseModel):
    start: float = Field(ge=0.0)
    end: float = Field(gt=0.0)
    peak_time: float = Field(default=0.0, ge=0.0)
    motion_score: float = Field(ge=0.0, le=1.0)
    periodicity_score: float = Field(default=0.0, ge=0.0, le=1.0)
    estimated_motion_bpm: float = Field(default=0.0, ge=0.0)
    speech_activity: float = Field(default=0.0, ge=0.0, le=1.0)
    mouth_activity: float = Field(default=0.0, ge=0.0, le=1.0)
    shot_role: ShotRole = "reaction_cutaway"
    sharpness: float = Field(ge=0.0, le=1.0)
    brightness: float = Field(ge=0.0, le=1.0)
    is_static_talk: bool = False
    energy_rank: Literal["low", "mid", "high"] = "mid"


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
    sharpness: float = Field(ge=0.0, le=1.0)
    brightness: float = Field(ge=0.0, le=1.0)
    contrast: float = Field(ge=0.0, le=1.0)
    saturation: float = Field(ge=0.0, le=1.0)
    motion_score: float = Field(ge=0.0, le=1.0)
    peak_motion_score: float = Field(default=0.0, ge=0.0, le=1.0)
    action_peaks: list[float] = Field(default_factory=list)
    crop_box: CropBox = Field(default_factory=CropBox)
    face_score: float = Field(ge=0.0, le=1.0)
    color_temp: ColorTemp = "neutral"
    dominant_rgb: list[int] = Field(default_factory=lambda: [128, 128, 128])
    shot_size: ShotSize = "medium"
    energy_bucket: Literal["low", "mid", "high"] = "mid"
    usable: bool = True
    contact_sheet_path: str | None = None
    windows: list[ClipWindow] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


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
    transition_dur: float = Field(default=0.0, ge=0.0)
    motion: MotionPreset = "none"
    look: ColorLook = "neutral"
    crop_box: CropBox = Field(default_factory=CropBox)
    speed: float = Field(default=1.0, ge=0.75, le=1.35)
    shot_role: ShotRole = "performer_vocal"
    shot_size: ShotSize = "medium"
    luma_offset: float = Field(default=0.0, ge=-0.18, le=0.18)
    has_vocal: bool = False
    lyric_text: str = ""
    action_peak_offset: float = Field(default=0.0, ge=0.0)
    beat_aligned: bool = True
    story_note: str = ""


class TitleCard(BaseModel):
    text: str
    subtitle: str = ""
    start: float = Field(ge=0.0)
    duration: float = Field(gt=0.0)
    position: Literal["center", "lower_third"] = "center"


class TimelineIR(BaseModel):
    schema_version: str = "2.1"
    project_name: str
    variant_id: str
    variant_title: str
    variant_tagline: str
    director_style: str
    sync_mode: SyncMode = "phrase_sync"
    aspect: AspectRatio = "16:9"
    width: int = 1920
    height: int = 1080
    fps: float = 30.0
    music_path: str
    music_offset: float = 0.0
    target_duration: float = Field(gt=0.0)
    bpm: float = 120.0
    look: ColorLook = "neutral"
    letterbox_239: bool = False
    segments: list[TimelineSegment] = Field(default_factory=list)
    titles: list[TitleCard] = Field(default_factory=list)
    lyrics: list[LyricLine] = Field(default_factory=list)
    validation_notes: list[str] = Field(default_factory=list)


class ValidationReport(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    repairs: list[str] = Field(default_factory=list)
    segment_count: int = 0
    total_duration: float = 0.0
    unique_clips_used: int = 0
    beat_aligned_ratio: float = 0.0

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


class CriticAxisScore(BaseModel):
    name: str
    score: float
    max_score: float
    passed: bool
    metrics: dict[str, float | str | bool] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)


class CriticReport(BaseModel):
    ok: bool
    total_score: float
    pass_threshold: float = 80.0
    grade: Literal["S", "A", "B", "C", "FAIL"] = "FAIL"
    fatal_failures: list[str] = Field(default_factory=list)
    axes: list[CriticAxisScore] = Field(default_factory=list)
    recommendations: list[str] = Field(default_factory=list)
    audit_sheet_path: str | None = None
