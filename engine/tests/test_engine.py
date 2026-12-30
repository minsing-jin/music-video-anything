"""Engine tests on synthetic footage. The first run downloads the vision models (about 380 MB)."""

from __future__ import annotations

import json
import subprocess
import wave
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import numpy as np
import pytest

from mva.audio import analyze_audio, find_song_offset
from mva.critic import critique_rendered_mv
from mva.demo import generate_demo_assets
from mva.director import direct_variants
from mva.exporters import export_edl, export_fcpxml, export_otio
from mva.indexer import index_clips_folder
from mva.presets import get_preset
from mva.reference import analyze_reference_video
from mva.renderer import render_timeline
from mva.validator import validate_and_repair_timeline

FRAME = 1 / 30


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    root = tmp_path_factory.mktemp("demo")
    info = generate_demo_assets(root, duration=16.0)
    song = analyze_audio(info["song_path"])
    ref = analyze_reference_video(info["reference_path"])
    return SimpleNamespace(root=root, song_path=info["song_path"], ref_path=info["reference_path"], song=song, ref=ref,
                           clips=index_clips_folder(info["clips_dir"]))


def _click_track(path: Path, bpm: float, seconds: float, sr: int = 22050) -> np.ndarray:
    y = np.zeros(int(seconds * sr), dtype=np.float32)
    beats = np.arange(0.3, seconds - 0.1, 60.0 / bpm)
    burst = np.random.default_rng(0).normal(size=int(0.03 * sr)) * np.exp(-np.linspace(0, 8, int(0.03 * sr)))
    for b in beats:
        i = int(b * sr)
        y[i : i + len(burst)] += burst[: len(y) - i] * 0.5
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((np.clip(y, -1, 1) * 32000).astype(np.int16).tobytes())
    return beats


@pytest.mark.parametrize("bpm", [100.2, 126.0, 132.0])
def test_beat_grid_does_not_drift_over_a_minute(tmp_path: Path, bpm: float) -> None:
    truth = _click_track(tmp_path / "click.wav", bpm, 60.0)
    song = analyze_audio(tmp_path / "click.wav")
    assert abs(song.bpm - bpm) < 0.15
    grid = np.array(song.beats)
    assert max(np.abs(grid - t).min() for t in truth[4:-4]) < 0.03


def test_reference_shots_and_recurring_scenes(demo: SimpleNamespace) -> None:
    starts = [s.start for s in demo.ref.shots]
    for cut in (3.0, 5.0, 6.0, 6.5, 7.0, 7.5, 9.0):
        assert min(abs(s - cut) for s in starts) <= 2 * FRAME, f"missed the cut at {cut}s"
    group_at = lambda t: next(s.group for s in demo.ref.shots if s.start <= t < s.end)
    assert group_at(1.0) == group_at(10.0), "the opening scene returns at the end"
    assert group_at(1.0) != group_at(4.0)


def test_reference_with_the_same_recording_is_aligned(demo: SimpleNamespace, tmp_path: Path) -> None:
    late = tmp_path / "late.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-ss", "2", "-i", demo.song_path, str(late)], check=True)
    assert find_song_offset(late, demo.song_path) == pytest.approx(2.0, abs=0.03)
    _click_track(tmp_path / "other.wav", 97.0, 16.0)
    assert find_song_offset(tmp_path / "other.wav", demo.song_path) is None


def test_moments_never_span_a_cut_in_the_source(demo: SimpleNamespace, tmp_path: Path) -> None:
    folder = tmp_path / "clips"
    folder.mkdir()
    (folder / "edited.mp4").symlink_to(demo.ref_path)
    for m in index_clips_folder(folder).clips[0].moments:
        for cut in (3.0, 5.0, 6.0, 6.5, 7.0):
            assert not (m.start < cut - FRAME and m.end > cut + FRAME)


def test_first_cut_reproduces_the_reference_cut_times(demo: SimpleNamespace) -> None:
    ref = demo.ref.model_copy(update={"song_offset": 0.0})
    tl = direct_variants(demo.song, ref, demo.clips, n_variants=1, target_duration=9.0)[0]
    planned = [s.timeline_in for s in tl.segments]
    for shot in ref.shots:
        if shot.start < 8.5:
            assert min(abs(shot.start - t) for t in planned) <= FRAME


@pytest.mark.parametrize("offset", [None, 0.0])
def test_every_variant_fills_the_song_without_gaps(demo: SimpleNamespace, offset: float | None) -> None:
    ref = demo.ref.model_copy(update={"song_offset": offset})
    variants = direct_variants(demo.song, ref, demo.clips)
    assert len({v.variant_id for v in variants}) == 3
    for tl in variants:
        assert tl.segments[0].timeline_in == 0.0
        assert tl.segments[-1].timeline_out == pytest.approx(demo.song.duration, abs=FRAME)
        for a, b in zip(tl.segments, tl.segments[1:]):
            assert a.timeline_out == b.timeline_in
        assert not tl.validation_notes
    lead = [{c.group: c.scene for c in v.casting} for v in variants[:2]]
    assert lead[0] != lead[1], "the second cut must recast the roles"


def test_one_short_clip_still_covers_the_song(demo: SimpleNamespace) -> None:
    one = demo.clips.model_copy(deep=True)
    one.clips = [c for c in one.clips if "city_pulse" in c.file_name]
    for tl in direct_variants(demo.song, demo.ref, one):
        assert tl.segments[-1].timeline_out == pytest.approx(demo.song.duration, abs=FRAME)


def test_validator_repairs_source_ranges_but_not_music_positions(demo: SimpleNamespace) -> None:
    tl = direct_variants(demo.song, get_preset("kpop_hype_drop"), demo.clips, n_variants=1, target_duration=8.0)[0]
    before = [(s.timeline_in, s.timeline_out) for s in tl.segments]
    broken = tl.model_copy(deep=True)
    broken.segments[1].src_out = 999.0
    fixed, report = validate_and_repair_timeline(broken, demo.clips)
    assert report.ok and report.repairs
    length = next(c.duration for c in demo.clips.clips if c.clip_id == fixed.segments[1].clip_id)
    assert fixed.segments[1].src_out <= length
    assert [(s.timeline_in, s.timeline_out) for s in fixed.segments] == before
    assert not validate_and_repair_timeline(broken, demo.clips, strict=True)[1].ok


def test_render_keeps_cuts_on_the_planned_frame_and_exports_open(demo: SimpleNamespace, tmp_path: Path) -> None:
    ref = demo.ref.model_copy(update={"song_offset": 0.0})
    tl = direct_variants(demo.song, ref, demo.clips, n_variants=1, project_name="QA")[0]
    mp4 = tmp_path / "out.mp4"
    qa = render_timeline(tl, mp4, preview_mode=True)
    assert qa.ok, qa.notes

    report = critique_rendered_mv(mp4, tl, demo.song, ref, tmp_path / "audit.jpg")
    assert report.metrics["cuts_visible_ratio"] >= 0.6
    assert report.metrics["cut_drift_frames_p90"] <= 1.0
    assert (tmp_path / "audit.jpg").exists()

    otio = json.loads(export_otio(tl, tmp_path / "out.otio").read_text(encoding="utf-8"))
    assert len(otio["tracks"]["children"][0]["children"]) == len(tl.segments)
    spine = ET.fromstring(export_fcpxml(tl, tmp_path / "out.fcpxml").read_bytes()).find(".//spine")
    assert spine is not None and len(spine) == len(tl.segments)
    assert export_edl(tl, tmp_path / "out.edl").read_text(encoding="utf-8").count(" V     C ") == len(tl.segments)


def test_pasted_lyrics_take_the_sung_timing() -> None:
    from mva.lyrics import align_lyrics
    from mva.models import LyricWord

    heard = [LyricWord(start=t, end=t + 0.4, text=w) for t, w in [(1.0, "낮에는"), (1.5, "따사로운"), (2.1, "인간적인"), (2.7, "여짜"), (5.0, "커피"), (5.5, "한잔의")]]
    lines = align_lyrics(heard, "낮에는 따사로운 인간적인 여자\n이 줄은 부르지 않음\n커피 한잔의 여유를")
    assert [ln.text for ln in lines] == ["낮에는 따사로운 인간적인 여자", "커피 한잔의 여유를"]
    assert lines[0].start == pytest.approx(1.0) and lines[1].start == pytest.approx(5.0)
    assert align_lyrics(heard, "전혀 다른 노래의 가사\n완전히 다른 줄") == []
