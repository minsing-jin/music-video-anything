"""`mva` command line, shared by the agent skill and the web app.

`mva auto` prints the manifest to stdout and progress lines (`@@mva {json}`) to stderr.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .audio import analyze_audio, find_song_offset
from .critic import critique_rendered_mv, render_critic_markdown
from .demo import generate_demo_assets
from .director import direct_variants, render_storyboard_markdown
from .exporters import export_edl, export_fcpxml, export_otio, export_preview_html
from .fetcher import fetch_audio_url, fetch_video_url, is_url
from .indexer import VIDEO_EXTS, index_clips_folder, render_clip_index_summary
from .media import save_thumbs
from .models import AudioMap, ClipIndex, CriticReport, ReferenceEditAST, RenderQAReport, TimelineIR
from .presets import get_preset, list_presets
from .reference import analyze_reference_video, render_direction_markdown
from .renderer import render_side_by_side_compare, render_timeline
from .validator import validate_and_repair_timeline

_MAX_REFERENCE_SECONDS = 240
# Bump when analysis output changes, so an old out/ folder is not reused.
_ANALYSIS_VERSION = "8"


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _print_json(data: object) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _load(model, path: str | Path):
    return model.model_validate_json(Path(path).read_text(encoding="utf-8"))


_last_progress: tuple[str, int, str] | None = None


def _progress(stage: str, pct: float, detail: str = "") -> None:
    global _last_progress
    current = (stage, round(pct), detail)
    if current != _last_progress:
        _last_progress = current
        print("@@mva " + json.dumps({"stage": stage, "pct": current[1], "detail": detail}, ensure_ascii=False), file=sys.stderr, flush=True)


def _export_nle(tl: TimelineIR, out_dir: Path) -> dict[str, str]:
    return {
        "otio": str(export_otio(tl, out_dir / f"{tl.variant_id}.otio")),
        "fcpxml": str(export_fcpxml(tl, out_dir / f"{tl.variant_id}.fcpxml")),
        "edl": str(export_edl(tl, out_dir / f"{tl.variant_id}.edl")),
    }


def _direct(args: argparse.Namespace, song: AudioMap, ref: ReferenceEditAST, clips: ClipIndex) -> list[TimelineIR]:
    return direct_variants(
        song,
        ref,
        clips,
        n_variants=args.variants,
        project_name=args.title,
        story_prompt=args.story,
        aspect=args.aspect,
        target_duration=args.duration,
        seed=args.seed,
        long_edge=args.long_edge,
        tone=args.tone,
        hero_clip=args.hero_clip,
        keep_clip_audio=not args.no_clip_audio,
        enable_micro_loops=not args.no_micro_loops,
    )


def _cmd_presets(_args: argparse.Namespace) -> int:
    _print_json(list_presets())
    return 0


def _cmd_demo_assets(args: argparse.Namespace) -> int:
    _print_json(generate_demo_assets(args.out, duration=args.duration))
    return 0


def _cmd_analyze_audio(args: argparse.Namespace) -> int:
    out = Path(args.out)
    music = fetch_audio_url(args.music, out.parent / "_fetched", max_seconds=args.max_seconds) if is_url(args.music) else args.music
    official = Path(args.lyrics).read_text(encoding="utf-8") if args.lyrics else None
    song = analyze_audio(music, max_seconds=args.max_seconds, transcribe_lyrics=not args.no_lyrics, official_lyrics=official)
    _write_json(out, song.model_dump())
    _print_json({"out": str(out), "bpm": song.bpm, "duration": song.duration, "drops": song.drops, "lyric_lines": len(song.lyrics), "sections": [s.label for s in song.sections], "mood": song.mood.model_dump()})
    return 0


def _cmd_analyze_ref(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    if args.preset:
        ref = get_preset(args.preset)
    elif args.video:
        seconds = min(_MAX_REFERENCE_SECONDS, int(args.max_seconds))
        video = fetch_video_url(args.video, out_dir / "_fetched", prefix="ref", start_sec=0, end_sec=seconds) if is_url(args.video) else args.video
        ref = analyze_reference_video(video, max_seconds=args.max_seconds)
    else:
        raise SystemExit("Provide either --video <file|url> or --preset <id>.")
    if args.music and ref.source_path:
        ref.song_offset = find_song_offset(args.music, ref.source_path)
    _write_json(out_dir / "reference_ast.json", ref.model_dump())
    (out_dir / "MV_DIRECTION.md").write_text(render_direction_markdown(ref), encoding="utf-8")
    _print_json({"ast": str(out_dir / "reference_ast.json"), "direction_md": str(out_dir / "MV_DIRECTION.md"), "shots": len(ref.shots), "groups": len(ref.groups), "cuts_per_min": ref.cuts_per_min, "look": ref.preferred_look, "song_offset": ref.song_offset})
    return 0


def _cmd_index_clips(args: argparse.Namespace) -> int:
    out_dir = Path(args.out)
    index = index_clips_folder(args.clips, sheets_dir=None if args.no_sheets else out_dir / "contact_sheets")
    _write_json(out_dir / "clip_index.json", index.model_dump())
    (out_dir / "clip_index_summary.md").write_text(render_clip_index_summary(index), encoding="utf-8")
    _print_json({"index": str(out_dir / "clip_index.json"), "summary_md": str(out_dir / "clip_index_summary.md"), "clip_count": index.clip_count, "total_duration": index.total_source_duration})
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    timelines = _direct(args, _load(AudioMap, args.audio_map), _load(ReferenceEditAST, args.reference_ast), _load(ClipIndex, args.clip_index))
    out_dir = Path(args.out)
    written = []
    for tl in timelines:
        path = out_dir / "cuts" / f"{tl.variant_id}.timeline.json"
        _write_json(path, tl.model_dump())
        _export_nle(tl, out_dir / "cuts")
        written.append(str(path))
    (out_dir / "STORYBOARD.md").write_text(render_storyboard_markdown(timelines), encoding="utf-8")
    _print_json({"storyboard_md": str(out_dir / "STORYBOARD.md"), "timelines": written})
    return 0


def _cmd_validate(args: argparse.Namespace) -> int:
    index = _load(ClipIndex, args.clip_index) if args.clip_index else None
    repaired, report = validate_and_repair_timeline(_load(TimelineIR, args.timeline), clip_index=index, strict=args.strict)
    if args.in_place and report.ok:
        _write_json(Path(args.timeline), repaired.model_dump())
    _print_json(report.model_dump())
    return 0 if report.ok else 1


def _cmd_render(args: argparse.Namespace) -> int:
    qa = render_timeline(_load(TimelineIR, args.timeline), args.out, preview_mode=args.preview, watermark_text=args.watermark)
    _print_json(qa.model_dump())
    return 0 if qa.ok else 1


def _cmd_export(args: argparse.Namespace) -> int:
    _print_json(_export_nle(_load(TimelineIR, args.timeline), Path(args.out)))
    return 0


def _cmd_critique(args: argparse.Namespace) -> int:
    tl = _load(TimelineIR, args.timeline)
    report = critique_rendered_mv(args.mp4, tl, _load(AudioMap, args.audio_map), _load(ReferenceEditAST, args.reference_ast), audit_sheet_out=args.audit_sheet)
    if args.report_md:
        Path(args.report_md).write_text(render_critic_markdown({tl.variant_id: report}), encoding="utf-8")
    _print_json(report.model_dump())
    return 0 if report.ok else 1


def _fingerprint(*parts: object) -> str:
    h = hashlib.sha256(_ANALYSIS_VERSION.encode())
    for part in parts:
        if isinstance(part, Path):
            stat = part.stat()
            part = (str(part), stat.st_size, stat.st_mtime_ns)
        h.update(repr(part).encode())
    return h.hexdigest()


def _analyze_all(args: argparse.Namespace, out_dir: Path) -> tuple[AudioMap, ReferenceEditAST, ClipIndex]:
    """Analyze the three inputs, reusing the last run's results for any input that has not changed (rerolls, unlocks)."""
    fetched = out_dir / "_fetched"
    stamp_path = out_dir / "_analysis.json"
    stamps: dict[str, str] = json.loads(stamp_path.read_text(encoding="utf-8")) if stamp_path.exists() else {}

    def cached(name: str, model, path: Path, stamp: str, build):
        if stamps.get(name) == stamp and path.exists():
            return _load(model, path)
        value = build()
        _write_json(path, value.model_dump())
        stamps[name] = stamp
        _write_json(stamp_path, stamps)
        return value

    _progress("listen", 2, "노래 듣는 중")
    music = Path(fetch_audio_url(args.music, fetched, max_seconds=args.duration) if is_url(args.music) else args.music).resolve()
    official = Path(args.lyrics).read_text(encoding="utf-8") if args.lyrics else None
    song = cached(
        "song", AudioMap, out_dir / "audio_map.json", _fingerprint(music, args.duration, args.no_lyrics, official),
        lambda: analyze_audio(music, max_seconds=args.duration, transcribe_lyrics=not args.no_lyrics, official_lyrics=official),
    )

    _progress("watch", 18, "레퍼런스 보는 중")
    if args.reference:
        video = Path(
            fetch_video_url(args.reference, fetched, prefix="ref", start_sec=0, end_sec=_MAX_REFERENCE_SECONDS) if is_url(args.reference) else args.reference
        ).resolve()

        def watch() -> ReferenceEditAST:
            ref = analyze_reference_video(video, max_seconds=_MAX_REFERENCE_SECONDS)
            if ref.audio:
                ref.song_offset = find_song_offset(music, video)
            return ref

        ref = cached("reference", ReferenceEditAST, out_dir / "reference_ast.json", _fingerprint(video, music), watch)
    else:
        ref = get_preset(args.preset)
        _write_json(out_dir / "reference_ast.json", ref.model_dump())
        stamps.pop("reference", None)

    root = Path(args.clips).resolve()
    files = sorted(p for p in root.iterdir() if p.suffix.lower() in VIDEO_EXTS) if root.is_dir() else []
    clips = cached(
        "clips", ClipIndex, out_dir / "clip_index.json", _fingerprint(root, *files),
        lambda: index_clips_folder(root, out_dir / "contact_sheets", on_clip=lambda i, n, name: _progress("index", 32 + 20 * (i - 1) / n, f"{i}/{n} {name}")),
    )
    return song, ref, clips


def _manifest(
    args: argparse.Namespace,
    out_dir: Path,
    song: AudioMap,
    ref: ReferenceEditAST,
    clips: ClipIndex,
    timelines: list[TimelineIR],
    rendered: dict[str, Path],
    qa: dict[str, RenderQAReport],
    critic: dict[str, CriticReport],
    nle: dict[str, dict[str, str]],
    compare: Path | None,
) -> dict[str, object]:
    def rel(p: Path | None) -> str | None:
        return str(p.relative_to(out_dir)) if p and p.exists() else None

    thumbs = out_dir / "thumbs"
    ref_thumbs: list[str | None] = []
    if ref.source_path and ref.shots:
        ref_thumbs = [rel(p) for p in save_thumbs(ref.source_path, [(s.start + s.end) / 2 for s in ref.shots], thumbs, "ref")]
    face_of: dict[str, str | None] = {}
    for g in ref.groups:
        lead = max((s for s in ref.shots if s.group == g.id and not s.is_black), key=lambda s: s.duration)
        face_of[g.id] = ref_thumbs[lead.shot_index]

    cuts = []
    for tl in timelines:
        mp4 = rendered.get(tl.variant_id)
        shots: list[str | None] = [None] * len(tl.segments)
        if mp4:
            shots = [rel(p) for p in save_thumbs(mp4, [(s.timeline_in + s.timeline_out) / 2 for s in tl.segments], thumbs, tl.variant_id)]
        segments = [{**s.model_dump(exclude={"source_palette", "target_palette"}), "thumb": t} for s, t in zip(tl.segments, shots)]
        casting = []
        for c in tl.casting:
            mine = [s for s in segments if s["ref_group"] == c.group and s["clip_id"] == c.clip_id and not s["blackout"]]
            casting.append({**c.model_dump(), "thumb": max(mine, key=lambda s: s["duration"])["thumb"], "ref_thumb": face_of.get(c.group) if tl.director_style == "reference" else None})
        report = critic.get(tl.variant_id)
        cuts.append(
            {
                "variant_id": tl.variant_id,
                "variant_title": tl.variant_title,
                "variant_tagline": tl.variant_tagline,
                "director_style": tl.director_style,
                "look": tl.look,
                "aspect": tl.aspect,
                "duration": tl.target_duration,
                "segment_count": len(tl.segments),
                "bpm": tl.bpm,
                "timeline_json": str(out_dir / "cuts" / f"{tl.variant_id}.timeline.json"),
                "mp4": str(mp4) if mp4 else None,
                **nle[tl.variant_id],
                "qa": qa[tl.variant_id].model_dump() if tl.variant_id in qa else None,
                "critic": report.model_dump() if report else None,
                "casting": casting,
                "segments": segments,
            }
        )
    return {
        "ok": all(q.ok for q in qa.values()),
        "title": args.title,
        "tone": args.tone,
        "aspect": timelines[0].aspect,
        "out_dir": str(out_dir),
        "audio": song.model_dump(include={"bpm", "duration", "drops", "sections", "energy_times", "energy_curve", "vocal_curve", "lyrics", "mood"}),
        "reference": {
            **ref.model_dump(include={"source_name", "source_path", "is_preset", "duration", "bpm", "cuts_per_min", "song_offset"}),
            "look": ref.preferred_look,
            "groups": [{**g.model_dump(), "thumb": face_of[g.id]} for g in ref.groups],
            "shots": [{"shot_index": s.shot_index, "start": s.start, "end": s.end, "group": s.group, "thumb": ref_thumbs[s.shot_index]} for s in ref.shots],
        },
        "clip_count": clips.clip_count,
        "compare_mp4": str(compare) if compare else None,
        "cuts": cuts,
    }


def _cmd_auto(args: argparse.Namespace) -> int:
    out_dir = Path(args.out).resolve()
    cuts_dir = out_dir / "cuts"
    cuts_dir.mkdir(parents=True, exist_ok=True)
    song, ref, clips = _analyze_all(args, out_dir)
    (out_dir / "MV_DIRECTION.md").write_text(render_direction_markdown(ref), encoding="utf-8")
    (out_dir / "clip_index_summary.md").write_text(render_clip_index_summary(clips), encoding="utf-8")

    _progress("cast", 53, "장면 고르는 중")
    timelines = _direct(args, song, ref, clips)
    (out_dir / "STORYBOARD.md").write_text(render_storyboard_markdown(timelines), encoding="utf-8")

    rendered: dict[str, Path] = {}
    qa: dict[str, RenderQAReport] = {}
    critic: dict[str, CriticReport] = {}
    nle: dict[str, dict[str, str]] = {}
    share = 34.0 / len(timelines)
    for i, tl in enumerate(timelines):
        _write_json(cuts_dir / f"{tl.variant_id}.timeline.json", tl.model_dump())
        nle[tl.variant_id] = _export_nle(tl, cuts_dir)
        if args.skip_render:
            continue
        label = f"{i + 1}/{len(timelines)} {tl.variant_title}"
        mp4 = cuts_dir / f"{tl.variant_id}.mp4"
        qa[tl.variant_id] = render_timeline(
            tl, mp4, preview_mode=args.preview, watermark_text=args.watermark,
            on_progress=lambda f, base=56 + share * i, text=label: _progress("render", base + share * f, text),
        )
        rendered[tl.variant_id] = mp4

    compare: Path | None = None
    if rendered:
        for i, tl in enumerate(timelines):
            _progress("check", 91 + 2 * i, tl.variant_title)
            critic[tl.variant_id] = critique_rendered_mv(rendered[tl.variant_id], tl, song, ref, cuts_dir / f"{tl.variant_id}_audit_sheet.jpg")
        (out_dir / "CRITIC_REPORT.md").write_text(render_critic_markdown(critic), encoding="utf-8")
        if ref.source_path and not args.preview:
            first = timelines[0]
            compare = render_side_by_side_compare(ref.source_path, first, rendered[first.variant_id], cuts_dir / "compare_ref_vs_remake.mp4", ref.song_offset or 0.0)
    export_preview_html(timelines, song, ref, rendered, out_dir / "preview.html")
    manifest = _manifest(args, out_dir, song, ref, clips, timelines, rendered, qa, critic, nle, compare)
    _write_json(out_dir / "manifest.json", manifest)
    _progress("done", 100)
    _print_json(manifest)
    return 0 if manifest["ok"] else 1


def _add_directing_options(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("-o", "--out", required=True)
    sp.add_argument("--variants", type=int, choices=[1, 2, 3], default=3)
    sp.add_argument("--title", default="", help="Title shown over the opening; empty for none")
    sp.add_argument("--story", default="", help="One line about the mood or story; steers shot choice where there are no lyrics")
    sp.add_argument("--aspect", choices=["16:9", "9:16", "1:1"], default=None, help="Default: same as the reference")
    sp.add_argument("--duration", type=float, default=None, help="Use only the first N seconds of the song")
    sp.add_argument("--seed", type=int, default=42, help="Change to reroll casting and shot choice")
    sp.add_argument("--long-edge", type=int, default=1280)
    sp.add_argument("--tone", choices=["auto", "cinematic", "ironic_meme", "dance_hype"], default="auto", help="auto follows the reference, or the song when there is none")
    sp.add_argument("--hero-clip", default=None, help="Clip ID or file name part that should play the chorus role")
    sp.add_argument("--no-clip-audio", action="store_true", help="Never let a source clip's own voice in (ironic_meme tone)")
    sp.add_argument("--no-micro-loops", action="store_true", help="No bounce loops (dance_hype tone)")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="mva", description="Re-edit existing footage into a music video that follows a reference")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("presets", help="List built-in pace and colour presets")
    sp.set_defaults(func=_cmd_presets)

    sp = sub.add_parser("demo-assets", help="Generate synthetic clips, song, and reference for offline testing")
    sp.add_argument("out")
    sp.add_argument("--duration", type=float, default=16.0)
    sp.set_defaults(func=_cmd_demo_assets)

    sp = sub.add_parser("analyze-audio", help="Beats, sections, energy, mood, lyrics")
    sp.add_argument("music")
    sp.add_argument("-o", "--out", default="audio_map.json")
    sp.add_argument("--max-seconds", type=float, default=None)
    sp.add_argument("--no-lyrics", action="store_true")
    sp.add_argument("--lyrics", default=None, help="Text file with the song's lyrics, one line per row")
    sp.set_defaults(func=_cmd_analyze_audio)

    sp = sub.add_parser("analyze-ref", help="Shots, recurring scenes, mood, and colour of a reference video")
    sp.add_argument("--video", default=None)
    sp.add_argument("--preset", default=None)
    sp.add_argument("--music", default=None, help="Song file; detects whether the reference uses the same recording")
    sp.add_argument("-o", "--out", default=".")
    sp.add_argument("--max-seconds", type=float, default=_MAX_REFERENCE_SECONDS)
    sp.set_defaults(func=_cmd_analyze_ref)

    sp = sub.add_parser("index-clips", help="Index a footage folder and write contact sheets")
    sp.add_argument("clips")
    sp.add_argument("-o", "--out", default=".")
    sp.add_argument("--no-sheets", action="store_true")
    sp.set_defaults(func=_cmd_index_clips)

    sp = sub.add_parser("plan", help="Plan 1 to 3 cuts from existing analysis files")
    sp.add_argument("--audio-map", required=True)
    sp.add_argument("--reference-ast", required=True)
    sp.add_argument("--clip-index", required=True)
    _add_directing_options(sp)
    sp.set_defaults(func=_cmd_plan)

    sp = sub.add_parser("validate", help="Validate and optionally repair a timeline JSON")
    sp.add_argument("timeline")
    sp.add_argument("--clip-index", default=None)
    sp.add_argument("--strict", action="store_true")
    sp.add_argument("--in-place", action="store_true")
    sp.set_defaults(func=_cmd_validate)

    sp = sub.add_parser("render", help="Render a timeline JSON to MP4")
    sp.add_argument("timeline")
    sp.add_argument("-o", "--out", required=True)
    sp.add_argument("--preview", action="store_true")
    sp.add_argument("--watermark", default=None)
    sp.set_defaults(func=_cmd_render)

    sp = sub.add_parser("export", help="Export a timeline JSON to .otio, .fcpxml, and .edl")
    sp.add_argument("timeline")
    sp.add_argument("-o", "--out", default=".")
    sp.set_defaults(func=_cmd_export)

    sp = sub.add_parser("critique", help="Measure a rendered MP4 against its plan, song, and reference")
    sp.add_argument("mp4")
    sp.add_argument("--timeline", required=True)
    sp.add_argument("--audio-map", required=True)
    sp.add_argument("--reference-ast", required=True)
    sp.add_argument("--audit-sheet", default=None)
    sp.add_argument("--report-md", default=None)
    sp.set_defaults(func=_cmd_critique)

    sp = sub.add_parser("auto", help="Full pipeline: analyze, cast, render, check, export")
    sp.add_argument("--clips", required=True)
    sp.add_argument("--music", required=True, help="File or URL")
    sp.add_argument("--reference", default=None, help="File or URL")
    sp.add_argument("--preset", default="kpop_hype_drop", help="Used only without --reference")
    _add_directing_options(sp)
    sp.add_argument("--preview", action="store_true", help="Fast low-resolution render")
    sp.add_argument("--watermark", default=None)
    sp.add_argument("--skip-render", action="store_true")
    sp.add_argument("--no-lyrics", action="store_true", help="No subtitles")
    sp.add_argument("--lyrics", default=None, help="Text file with the song's lyrics, one line per row; shown on the sung timing")
    sp.set_defaults(func=_cmd_auto)
    return p


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    sys.exit(args.func(args))


if __name__ == "__main__":
    main()
