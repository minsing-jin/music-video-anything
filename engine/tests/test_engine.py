"""End-to-end deterministic tests for mva-engine (audio, reference AST, indexer, director,
validator anti-hallucination invariants, FFmpeg render QA, and OTIO/FCPXML/EDL exports).
"""

from __future__ import annotations

import json
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from mva.audio import analyze_audio
from mva.critic import critique_rendered_mv
from mva.demo import generate_demo_assets
from mva.director import direct_variants
from mva.exporters import export_edl, export_fcpxml, export_otio
from mva.indexer import index_clips_folder
from mva.presets import get_preset, list_presets
from mva.reference import analyze_reference_video, render_direction_markdown
from mva.renderer import render_timeline
from mva.validator import validate_and_repair_timeline

@pytest.fixture(scope="module")
def demo_bundle(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    root = tmp_path_factory.mktemp("mva_demo")
    info = generate_demo_assets(root, duration=12.0)
    return {
        "root": Path(info["root"]),
        "clips_dir": Path(info["clips_dir"]),
        "song": Path(info["song_path"]),
        "ref": Path(info["reference_path"]),
    }


def test_presets_available() -> None:
    presets = list_presets()
    assert len(presets) >= 5
    ast = get_preset("kpop_hype_drop")
    assert ast.is_preset is True
    assert ast.cuts_per_min > 40


def test_audio_analyzer_detects_bpm_and_sections(demo_bundle: dict[str, Path]) -> None:
    amap = analyze_audio(demo_bundle["song"])
    assert 110.0 <= amap.bpm <= 130.0
    assert len(amap.beats) >= 16
    assert amap.sections[0].start == 0.0
    assert abs(amap.sections[-1].end - amap.duration) < 0.05


def test_reference_ast_and_direction_md(demo_bundle: dict[str, Path]) -> None:
    ast = analyze_reference_video(demo_bundle["ref"])
    assert len(ast.shots) >= 4
    assert ast.cuts_per_min > 15
    assert ast.drop_acceleration_ratio >= 1.0
    md = render_direction_markdown(ast)
    assert "MV_DIRECTION" in md
    assert "No frames, footage, or audio are copied" in md


def test_clip_indexer_creates_contact_sheets(demo_bundle: dict[str, Path], tmp_path: Path) -> None:
    sheets = tmp_path / "sheets"
    cidx = index_clips_folder(demo_bundle["clips_dir"], sheets_dir=sheets)
    assert cidx.clip_count == 6
    assert all(c.duration >= 3.0 for c in cidx.clips)
    assert all(c.contact_sheet_path and Path(c.contact_sheet_path).exists() for c in cidx.clips)


def test_validator_repairs_hallucinated_timecodes(demo_bundle: dict[str, Path]) -> None:
    amap = analyze_audio(demo_bundle["song"])
    ast = get_preset("kpop_hype_drop")
    cidx = index_clips_folder(demo_bundle["clips_dir"])
    tl = direct_variants(amap, ast, cidx, n_variants=1, target_duration=8.0)[0]

    # Inject classic LLM hallucinations: out-of-bounds src_out & oversized transition
    broken = tl.model_copy(deep=True)
    broken.segments[0].src_out = 999.0
    if len(broken.segments) > 1:
        broken.segments[1].transition_in = "dissolve"
        broken.segments[1].transition_dur = 50.0

    repaired, report = validate_and_repair_timeline(broken, clip_index=cidx)
    assert report.ok is True
    assert len(report.repairs) >= 1
    clip0 = next(c for c in cidx.clips if c.clip_id == repaired.segments[0].clip_id)
    assert repaired.segments[0].src_out <= clip0.duration


def test_full_pipeline_render_and_nle_exports(demo_bundle: dict[str, Path], tmp_path: Path) -> None:
    amap = analyze_audio(demo_bundle["song"])
    ast = analyze_reference_video(demo_bundle["ref"])
    cidx = index_clips_folder(demo_bundle["clips_dir"])

    variants = direct_variants(amap, ast, cidx, n_variants=3, project_name="QA Test MV", target_duration=8.0)
    assert len(variants) == 3
    # Verify anti-"Known Clip Trap": multiple unique clips used and distinct variant styles
    assert len({v.director_style for v in variants}) == 3
    assert len({s.clip_id for s in variants[0].segments}) >= 3

    tl = variants[0]
    mp4 = tmp_path / "out.mp4"
    qa = render_timeline(tl, mp4, preview_mode=True)
    assert qa.ok is True
    assert qa.has_video and qa.has_audio
    assert qa.duration_delta <= 0.6

    otio_p = export_otio(tl, tmp_path / "out.otio")
    fcp_p = export_fcpxml(tl, tmp_path / "out.fcpxml")
    edl_p = export_edl(tl, tmp_path / "out.edl")

    otio_doc = json.loads(otio_p.read_text(encoding="utf-8"))
    assert otio_doc["OTIO_SCHEMA"] == "Timeline.1"
    assert len(otio_doc["tracks"]["children"][0]["children"]) == len(tl.segments)

    critic = critique_rendered_mv(
        mp4_path=mp4,
        timeline=tl,
        audio_map=amap,
        ref_ast=ast,
        audit_sheet_out=tmp_path / "audit.jpg",
        pass_threshold=70.0,
    )
    assert len(critic.axes) == 5
    assert critic.total_score >= 70.0
    assert critic.audit_sheet_path and Path(critic.audit_sheet_path).exists()

    xml_root = ET.fromstring(fcp_p.read_bytes())
    assert xml_root.tag == "fcpxml"
    assert len(xml_root.findall(".//spine/asset-clip")) == len(tl.segments)

    edl_text = edl_p.read_text(encoding="utf-8")
    assert "FCM: NON-DROP FRAME" in edl_text
    assert "FROM CLIP NAME:" in edl_text
