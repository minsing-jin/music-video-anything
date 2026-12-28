"""CLI entrypoint (`mva`) shared by Claude Code Agent Skill and '1-Cup MV' Web App."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .audio import analyze_audio
from .critic import critique_rendered_mv, render_critic_markdown
from .demo import generate_demo_assets
from .director import DEFAULT_PROFILES, direct_single_variant, direct_variants, render_storyboard_markdown
from .exporters import export_edl, export_fcpxml, export_otio, export_preview_html
from .fetcher import fetch_audio_url, fetch_video_url, is_url
from .indexer import index_clips_folder, render_clip_index_summary
from .models import AspectRatio, AudioMap, ClipIndex, CriticReport, ReferenceEditAST, TimelineIR
from .presets import get_preset, list_presets
from .reference import analyze_reference_video, render_direction_markdown, render_video_md_blueprint
from .renderer import render_side_by_side_compare, render_timeline
from .validator import validate_and_repair_timeline


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _cmd_presets(_args: argparse.Namespace) -> int:
    print(json.dumps(list_presets(), indent=2, ensure_ascii=False))
    return 0


def _cmd_demo_assets(args: argparse.Namespace) -> int:
    res = generate_demo_assets(args.out, duration=args.duration)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


def _cmd_analyze_audio(args: argparse.Namespace) -> int:
    out = Path(args.out)
    music_src = fetch_audio_url(args.music, out.parent / "_fetched", max_seconds=args.max_seconds) if is_url(args.music) else args.music
    amap = analyze_audio(music_src, max_seconds=args.max_seconds, transcribe_lyrics=not args.no_lyrics)
    _write_json(out, amap.model_dump())
    print(json.dumps({"out": str(out), "bpm": amap.bpm, "duration": amap.duration, "drops": amap.drops, "lyric_lines": len(amap.lyrics), "sections": [s.label for s in amap.sections]}, ensure_ascii=False))
    return 0


def _cmd_analyze_ref(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    if args.preset:
        ast = get_preset(args.preset)
    elif args.video:
        vid_src = fetch_video_url(args.video, out_dir / "_fetched", prefix="ref", start_sec=0, end_sec=min(90, int(args.max_seconds))) if is_url(args.video) else args.video
        ast = analyze_reference_video(vid_src, max_seconds=args.max_seconds)
    else:
        raise SystemExit("Provide either --video <file|url> or --preset <id>.")

    ast_path = out_dir / "reference_ast.json"
    dir_path = out_dir / "MV_DIRECTION.md"
    vmd_path = out_dir / "VIDEO.md"
    _write_json(ast_path, ast.model_dump())
    dir_path.write_text(render_direction_markdown(ast), encoding="utf-8")
    vmd_path.write_text(render_video_md_blueprint(ast), encoding="utf-8")
    print(json.dumps({"ast": str(ast_path), "direction_md": str(dir_path), "video_md": str(vmd_path), "shots": len(ast.shots), "cuts_per_min": ast.cuts_per_min, "look": ast.preferred_look}, ensure_ascii=False))
    return 0


def _cmd_index_clips(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    sheets_dir = None if args.no_sheets else (out_dir / "contact_sheets")
    idx = index_clips_folder(args.clips, sheets_dir=sheets_dir)
    idx_path = out_dir / "clip_index.json"
    sum_path = out_dir / "clip_index_summary.md"
    _write_json(idx_path, idx.model_dump())
    sum_path.write_text(render_clip_index_summary(idx), encoding="utf-8")
    print(json.dumps({"index": str(idx_path), "summary_md": str(sum_path), "clip_count": idx.clip_count, "total_duration": idx.total_source_duration}, ensure_ascii=False))
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    amap = AudioMap.model_validate_json(Path(args.audio_map).read_text(encoding="utf-8"))
    ref_ast = ReferenceEditAST.model_validate_json(Path(args.reference_ast).read_text(encoding="utf-8"))
    cidx = ClipIndex.model_validate_json(Path(args.clip_index).read_text(encoding="utf-8"))

    timelines = direct_variants(
        audio_map=amap,
        ref_ast=ref_ast,
        clip_index=cidx,
        n_variants=args.variants,
        project_name=args.title,
        story_prompt=args.story or "",
        aspect=args.aspect,
        target_duration=args.duration,
        seed=args.seed,
        long_edge=args.long_edge,
        tone=args.tone,
        hero_clip=args.hero_clip,
        keep_clip_audio=not args.no_clip_audio,
        enable_micro_loops=not args.no_micro_loops,
    )

    out_dir = Path(args.out)
    cuts_dir = out_dir / "cuts"
    cuts_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for tl in timelines:
        tp = cuts_dir / f"{tl.variant_id}.timeline.json"
        _write_json(tp, tl.model_dump())
        export_otio(tl, cuts_dir / f"{tl.variant_id}.otio")
        export_fcpxml(tl, cuts_dir / f"{tl.variant_id}.fcpxml")
        export_edl(tl, cuts_dir / f"{tl.variant_id}.edl")
        written.append(str(tp))

    sb_path = out_dir / "STORYBOARD.md"
    sb_path.write_text(render_storyboard_markdown(timelines), encoding="utf-8")
    print(json.dumps({"storyboard_md": str(sb_path), "timelines": written}, ensure_ascii=False))
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    tl = TimelineIR.model_validate_json(Path(args.timeline).read_text(encoding="utf-8"))
    cidx = ClipIndex.model_validate_json(Path(args.clip_index).read_text(encoding="utf-8")) if args.clip_index else None
    repaired, rep = validate_and_repair_timeline(tl, clip_index=cidx, strict=args.strict)
    if args.in_place and rep.ok:
        _write_json(Path(args.timeline), repaired.model_dump())
    print(json.dumps(rep.model_dump(), indent=2, ensure_ascii=False))
    return 0 if rep.ok else 1


def _cmd_render(args: argparse.Namespace) -> int:
    tl = TimelineIR.model_validate_json(Path(args.timeline).read_text(encoding="utf-8"))
    qa = render_timeline(tl, output_path=args.out, preview_mode=args.preview, watermark_text=args.watermark)
    print(json.dumps(qa.model_dump(), indent=2, ensure_ascii=False))
    return 0 if qa.ok else 1


def _cmd_export(args: argparse.Namespace) -> int:
    tl = TimelineIR.model_validate_json(Path(args.timeline).read_text(encoding="utf-8"))
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    otio_p = export_otio(tl, out_dir / f"{tl.variant_id}.otio")
    fcp_p = export_fcpxml(tl, out_dir / f"{tl.variant_id}.fcpxml")
    edl_p = export_edl(tl, out_dir / f"{tl.variant_id}.edl")
    print(json.dumps({"otio": str(otio_p), "fcpxml": str(fcp_p), "edl": str(edl_p)}, ensure_ascii=False))
    return 0

def _cmd_critique(args: argparse.Namespace) -> int:
    tl = TimelineIR.model_validate_json(Path(args.timeline).read_text(encoding="utf-8"))
    amap = AudioMap.model_validate_json(Path(args.audio_map).read_text(encoding="utf-8"))
    ref_ast = ReferenceEditAST.model_validate_json(Path(args.reference_ast).read_text(encoding="utf-8"))
    rep = critique_rendered_mv(
        mp4_path=args.mp4,
        timeline=tl,
        audio_map=amap,
        ref_ast=ref_ast,
        audit_sheet_out=args.audit_sheet,
        pass_threshold=args.min_score,
    )
    if args.report_md:
        Path(args.report_md).write_text(render_critic_markdown({tl.variant_id: rep}), encoding="utf-8")
    print(json.dumps(rep.model_dump(), indent=2, ensure_ascii=False))
    return 0 if rep.ok else 1


def _cmd_auto(args: argparse.Namespace) -> int:
    """Full end-to-end deterministic pipeline: audio -> ref -> index -> 3 cuts -> render -> NLE exports -> preview.html."""
    out_dir = Path(args.out).resolve()
    cuts_dir = out_dir / "cuts"
    fetched_dir = out_dir / "_fetched"
    cuts_dir.mkdir(parents=True, exist_ok=True)

    music_src = fetch_audio_url(args.music, fetched_dir, max_seconds=args.duration) if is_url(args.music) else args.music
    amap = analyze_audio(music_src, max_seconds=args.duration, transcribe_lyrics=not args.no_lyrics)
    _write_json(out_dir / "audio_map.json", amap.model_dump())

    if args.reference:
        ref_src = (
            fetch_video_url(args.reference, fetched_dir, prefix="ref", start_sec=0, end_sec=90)
            if is_url(args.reference)
            else args.reference
        )
        ref_ast = analyze_reference_video(ref_src)
    else:
        ref_ast = get_preset(args.preset or "kpop_hype_drop")
    _write_json(out_dir / "reference_ast.json", ref_ast.model_dump())
    (out_dir / "MV_DIRECTION.md").write_text(render_direction_markdown(ref_ast), encoding="utf-8")
    (out_dir / "VIDEO.md").write_text(render_video_md_blueprint(ref_ast), encoding="utf-8")
    cidx = index_clips_folder(args.clips, sheets_dir=out_dir / "contact_sheets")
    _write_json(out_dir / "clip_index.json", cidx.model_dump())
    (out_dir / "clip_index_summary.md").write_text(render_clip_index_summary(cidx), encoding="utf-8")
    timelines = direct_variants(
        audio_map=amap,
        ref_ast=ref_ast,
        clip_index=cidx,
        n_variants=args.variants,
        project_name=args.title,
        story_prompt=args.story or "",
        aspect=args.aspect,
        target_duration=args.duration,
        seed=args.seed,
        long_edge=args.long_edge,
        tone=args.tone,
        hero_clip=args.hero_clip,
        keep_clip_audio=not args.no_clip_audio,
        enable_micro_loops=not args.no_micro_loops,
    )
    (out_dir / "STORYBOARD.md").write_text(render_storyboard_markdown(timelines), encoding="utf-8")

    rendered_map: dict[str, Path] = {}
    qa_results = []
    critic_reports: dict[str, CriticReport] = {}
    manifest_cuts = []
    final_timelines: list[TimelineIR] = []

    for v_idx, tl in enumerate(timelines):
        profile = DEFAULT_PROFILES[v_idx]
        mp4_p = cuts_dir / f"{tl.variant_id}.mp4"
        audit_p = cuts_dir / f"{tl.variant_id}_audit_sheet.jpg"
        qa = None
        critic_rep: CriticReport | None = None
        curr_tl = tl

        max_attempts = 1 if (args.skip_render or args.no_critique) else 2
        action_boost = 1.0
        drop_boost = 1.0

        for attempt in range(max_attempts):
            if attempt > 0:
                # Feedback-guided automatic re-directing when critic flagged low sync/motion
                curr_tl = direct_single_variant(
                    audio_map=amap,
                    ref_ast=ref_ast,
                    clip_index=cidx,
                    profile=profile,
                    project_name=args.title,
                    story_prompt=args.story or "",
                    aspect=args.aspect,
                    target_duration=args.duration,
                    seed=args.seed + attempt * 29,
                    long_edge=args.long_edge,
                    tone=args.tone,
                    hero_clip=args.hero_clip,
                    keep_clip_audio=not args.no_clip_audio,
                    enable_micro_loops=not args.no_micro_loops,
                    strict_action_boost=action_boost,
                    drop_pace_boost=drop_boost,
                )
            if not args.skip_render:
                qa = render_timeline(curr_tl, mp4_p, preview_mode=args.preview, watermark_text=args.watermark)
                rendered_map[curr_tl.variant_id] = mp4_p
                if not args.no_critique:
                    critic_rep = critique_rendered_mv(
                        mp4_path=mp4_p,
                        timeline=curr_tl,
                        audio_map=amap,
                        ref_ast=ref_ast,
                        audit_sheet_out=audit_p,
                        pass_threshold=args.min_score,
                    )
                    if critic_rep.ok or attempt == max_attempts - 1:
                        break
                    action_boost = 2.0
                    drop_boost = 1.5

        final_timelines.append(curr_tl)
        tl_path = cuts_dir / f"{curr_tl.variant_id}.timeline.json"
        _write_json(tl_path, curr_tl.model_dump())
        otio_p = export_otio(curr_tl, cuts_dir / f"{curr_tl.variant_id}.otio")
        fcp_p = export_fcpxml(curr_tl, cuts_dir / f"{curr_tl.variant_id}.fcpxml")
        edl_p = export_edl(curr_tl, cuts_dir / f"{curr_tl.variant_id}.edl")
        if qa is not None:
            qa_results.append(qa.model_dump())
        if critic_rep is not None:
            critic_reports[curr_tl.variant_id] = critic_rep

        manifest_cuts.append(
            {
                "variant_id": curr_tl.variant_id,
                "variant_title": curr_tl.variant_title,
                "variant_tagline": curr_tl.variant_tagline,
                "director_style": curr_tl.director_style,
                "look": curr_tl.look,
                "aspect": curr_tl.aspect,
                "duration": curr_tl.target_duration,
                "segment_count": len(curr_tl.segments),
                "bpm": curr_tl.bpm,
                "timeline_json": str(tl_path),
                "mp4": str(mp4_p) if not args.skip_render else None,
                "otio": str(otio_p),
                "fcpxml": str(fcp_p),
                "edl": str(edl_p),
                "qa_ok": qa.ok if qa else None,
                "critic_score": critic_rep.total_score if critic_rep else None,
                "critic_grade": critic_rep.grade if critic_rep else None,
                "critic_ok": critic_rep.ok if critic_rep else None,
                "audit_sheet": critic_rep.audit_sheet_path if critic_rep else None,
                "segments": [s.model_dump() for s in curr_tl.segments],
            }
        )

    (out_dir / "STORYBOARD.md").write_text(render_storyboard_markdown(final_timelines), encoding="utf-8")
    critic_md_path = out_dir / "CRITIC_REPORT.md"
    if critic_reports:
        critic_md_path.write_text(render_critic_markdown(critic_reports), encoding="utf-8")
    compare_mp4: Path | None = None
    if not args.skip_render and ref_ast.source_path and Path(ref_ast.source_path).exists() and final_timelines:
        first_mp4 = rendered_map.get(final_timelines[0].variant_id)
        if first_mp4 and first_mp4.exists():
            try:
                compare_mp4 = render_side_by_side_compare(
                    ref_ast.source_path,
                    first_mp4,
                    cuts_dir / "compare_ref_vs_remake.mp4",
                    max_seconds=min(45.0, amap.duration),
                )
            except Exception:
                compare_mp4 = None
    preview_html = export_preview_html(final_timelines, amap, ref_ast, rendered_map, out_dir / "preview.html")
    manifest = {
        "ok": all(q["ok"] for q in qa_results) if qa_results else True,
        "critic_all_passed": all(r.ok for r in critic_reports.values()) if critic_reports else None,
        "video_md": str(out_dir / "VIDEO.md"),
        "compare_mp4": str(compare_mp4) if compare_mp4 else None,
        "out_dir": str(out_dir),
        "audio": {
            "bpm": amap.bpm,
            "duration": amap.duration,
            "drops": amap.drops,
            "sections": [s.model_dump() for s in amap.sections],
            "energy_curve": amap.energy_curve,
        },
        "reference": {
            "source_name": ref_ast.source_name,
            "cuts_per_min": ref_ast.cuts_per_min,
            "drop_acceleration_ratio": ref_ast.drop_acceleration_ratio,
            "look": ref_ast.preferred_look,
            "patterns": [p.model_dump() for p in ref_ast.patterns],
        },
        "clip_count": cidx.clip_count,
        "preview_html": str(preview_html),
        "direction_md": str(out_dir / "MV_DIRECTION.md"),
        "storyboard_md": str(out_dir / "STORYBOARD.md"),
        "critic_md": str(critic_md_path) if critic_reports else None,
        "cuts": manifest_cuts,
        "qa": qa_results,
        "critic": {k: v.model_dump() for k, v in critic_reports.items()},
    }
    _write_json(out_dir / "manifest.json", manifest)
    print(json.dumps(manifest, indent=2, ensure_ascii=False))
    return 0 if manifest["ok"] else 1

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mva", description="music-video-anything deterministic MV editing engine")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("presets", help="List built-in director-grammar presets")
    sp.set_defaults(func=_cmd_presets)

    sp = sub.add_parser("demo-assets", help="Generate offline synthetic clips, song, and reference video")
    sp.add_argument("out", help="Output folder")
    sp.add_argument("--duration", type=float, default=16.0)
    sp.set_defaults(func=_cmd_demo_assets)

    sp = sub.add_parser("analyze-audio", help="Analyze song BPM, beat grid, drops, and sections")
    sp.add_argument("music")
    sp.add_argument("-o", "--out", default="audio_map.json")
    sp.add_argument("--max-seconds", type=float, default=None)
    sp.add_argument("--no-lyrics", action="store_true")
    sp.set_defaults(func=_cmd_analyze_audio)

    sp = sub.add_parser("analyze-ref", help="Extract Edit AST & MV_DIRECTION.md from a reference video or preset")
    sp.add_argument("--video", default=None)
    sp.add_argument("--preset", default=None)
    sp.add_argument("-o", "--out", default=".")
    sp.add_argument("--max-seconds", type=float, default=90.0)
    sp.set_defaults(func=_cmd_analyze_ref)

    sp = sub.add_parser("index-clips", help="Index existing footage folder + generate 4x4 contact sheets")
    sp.add_argument("clips")
    sp.add_argument("-o", "--out", default=".")
    sp.add_argument("--no-sheets", action="store_true")
    sp.set_defaults(func=_cmd_index_clips)

    sp = sub.add_parser("plan", help="Direct 1..3 beat-locked TimelineIR variants + NLE timelines")
    sp.add_argument("--audio-map", required=True)
    sp.add_argument("--reference-ast", required=True)
    sp.add_argument("--clip-index", required=True)
    sp.add_argument("-o", "--out", default=".")
    sp.add_argument("--variants", type=int, default=3)
    sp.add_argument("--title", default="My Music Video")
    sp.add_argument("--story", default="")
    sp.add_argument("--aspect", choices=["16:9", "9:16", "1:1"], default=None)
    sp.add_argument("--duration", type=float, default=None)
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--long-edge", type=int, default=1280)
    sp.add_argument("--tone", choices=["cinematic", "ironic_meme", "dance_hype"], default="cinematic")
    sp.add_argument("--hero-clip", default=None, help="Clip ID or filename substring to anchor every Chorus/Drop")
    sp.add_argument("--no-clip-audio", action="store_true", help="Disable pre-drop diegetic audio punch-ins")
    sp.add_argument("--no-micro-loops", action="store_true", help="Disable 2-beat ping-pong bounce loops")
    sp.set_defaults(func=_cmd_plan)

    sp = sub.add_parser("validate", help="Validate and optionally repair a TimelineIR JSON")
    sp.add_argument("timeline")
    sp.add_argument("--clip-index", default=None)
    sp.add_argument("--strict", action="store_true")
    sp.add_argument("--in-place", action="store_true")
    sp.set_defaults(func=_cmd_validate)

    sp = sub.add_parser("render", help="Render a validated TimelineIR JSON to MP4 + QA check")
    sp.add_argument("timeline")
    sp.add_argument("-o", "--out", required=True)
    sp.add_argument("--preview", action="store_true")
    sp.add_argument("--watermark", default=None)
    sp.set_defaults(func=_cmd_render)

    sp = sub.add_parser("export", help="Export TimelineIR to .otio, .fcpxml, and .edl")
    sp.add_argument("timeline")
    sp.add_argument("-o", "--out", default=".")
    sp.set_defaults(func=_cmd_export)

    sp = sub.add_parser("critique", help="Run strict 5-axis 100pt verification on a rendered MP4")
    sp.add_argument("mp4")
    sp.add_argument("--timeline", required=True)
    sp.add_argument("--audio-map", required=True)
    sp.add_argument("--reference-ast", required=True)
    sp.add_argument("--audit-sheet", default=None)
    sp.add_argument("--report-md", default=None)
    sp.add_argument("--min-score", type=float, default=80.0)
    sp.set_defaults(func=_cmd_critique)

    sp = sub.add_parser("auto", help="Run full end-to-end MV editing pipeline")
    sp.add_argument("--clips", required=True)
    sp.add_argument("--music", required=True)
    sp.add_argument("--reference", default=None)
    sp.add_argument("--preset", default="kpop_hype_drop")
    sp.add_argument("-o", "--out", required=True)
    sp.add_argument("--variants", type=int, default=3)
    sp.add_argument("--title", default="My Music Video")
    sp.add_argument("--story", default="")
    sp.add_argument("--aspect", choices=["16:9", "9:16", "1:1"], default=None)
    sp.add_argument("--duration", type=float, default=None)
    sp.add_argument("--seed", type=int, default=42)
    sp.add_argument("--long-edge", type=int, default=1280)
    sp.add_argument("--preview", action="store_true")
    sp.add_argument("--watermark", default=None)
    sp.add_argument("--skip-render", action="store_true")
    sp.add_argument("--no-critique", action="store_true")
    sp.add_argument("--no-lyrics", action="store_true")
    sp.add_argument("--min-score", type=float, default=80.0)
    sp.add_argument("--tone", choices=["cinematic", "ironic_meme", "dance_hype"], default="cinematic")
    sp.add_argument("--hero-clip", default=None, help="Clip ID or filename substring to anchor every Chorus/Drop")
    sp.add_argument("--no-clip-audio", action="store_true", help="Disable pre-drop diegetic audio punch-ins")
    sp.add_argument("--no-micro-loops", action="store_true", help="Disable 2-beat ping-pong bounce loops")
    sp.set_defaults(func=_cmd_auto)

    return p


def main(argv: list[str] | None = None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
