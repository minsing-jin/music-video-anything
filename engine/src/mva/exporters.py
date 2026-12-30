"""Pro NLE timeline exporters (OpenTimelineIO .otio, FCPXML 1.9, CMX 3600 EDL)
and interactive HTML visual review board (preview.html).
"""

from __future__ import annotations

import html
import json
from pathlib import Path
from urllib.parse import quote
from xml.etree.ElementTree import Element, SubElement, tostring

from .models import AudioMap, ReferenceEditAST, TimelineIR


def _seconds_to_smpte(sec: float, fps: int = 30) -> str:
    total_frames = max(0, int(round(sec * fps)))
    ff = total_frames % fps
    total_s = total_frames // fps
    ss = total_s % 60
    total_m = total_s // 60
    mm = total_m % 60
    hh = total_m // 60
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def export_otio(timeline: TimelineIR, out_path: str | Path) -> Path:
    """Export standard OpenTimelineIO 0.16 JSON (.otio) without native C++ build dependency."""
    fps = timeline.fps
    video_children = []
    for seg in timeline.segments:
        source_range = {
            "OTIO_SCHEMA": "TimeRange.1",
            "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": round(seg.src_in * fps, 2)},
            "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": round(seg.duration * fps, 2)},
        }
        if seg.blackout:
            video_children.append({"OTIO_SCHEMA": "Gap.1", "name": "black", "source_range": source_range})
            continue
        video_children.append(
            {
                "OTIO_SCHEMA": "Clip.2",
                "name": f"{seg.clip_id}_{seg.section}",
                "metadata": {
                    "mva": {
                        "section": seg.section,
                        "transition_in": seg.transition_in,
                        "loop_mode": seg.loop_mode,
                        "ref_group": seg.ref_group,
                        "story_note": seg.story_note,
                    }
                },
                "source_range": source_range,
                "effects": [{"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "speed", "effect_name": "LinearTimeWarp", "time_scalar": seg.speed}]
                if seg.speed != 1.0
                else [],
                "media_reference": {
                    "OTIO_SCHEMA": "ExternalReference.1",
                    "target_url": Path(seg.source_path).resolve().as_uri(),
                },
            }
        )

    audio_clip = {
        "OTIO_SCHEMA": "Clip.2",
        "name": Path(timeline.music_path).name,
        "source_range": {
            "OTIO_SCHEMA": "TimeRange.1",
            "start_time": {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": 0.0},
            "duration": {"OTIO_SCHEMA": "RationalTime.1", "rate": fps, "value": round(timeline.target_duration * fps, 2)},
        },
        "media_reference": {
            "OTIO_SCHEMA": "ExternalReference.1",
            "target_url": Path(timeline.music_path).resolve().as_uri(),
        },
    }

    doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": f"{timeline.project_name} - {timeline.variant_title}",
        "metadata": {
            "mva_schema_version": timeline.schema_version,
            "director_style": timeline.director_style,
            "bpm": timeline.bpm,
            "look": timeline.look,
        },
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "name": "tracks",
            "children": [
                {"OTIO_SCHEMA": "Track.1", "name": "V1", "kind": "Video", "children": video_children},
                {"OTIO_SCHEMA": "Track.1", "name": "A1", "kind": "Audio", "children": [audio_clip]},
            ],
        },
    }
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return p


def export_fcpxml(timeline: TimelineIR, out_path: str | Path) -> Path:
    """Export Final Cut Pro XML v1.9 (compatible with Final Cut Pro & DaVinci Resolve)."""
    fps_int = max(1, int(round(timeline.fps)))

    def rt(sec: float) -> str:
        frames = max(0, int(round(sec * fps_int)))
        return f"{frames}/{fps_int}s"

    root = Element("fcpxml", version="1.9")
    resources = SubElement(root, "resources")
    SubElement(
        resources,
        "format",
        id="r1",
        name=f"FFVideoFormat{timeline.height}p{fps_int}",
        frameDuration=f"1/{fps_int}s",
        width=str(timeline.width),
        height=str(timeline.height),
    )

    asset_ids: dict[str, str] = {}
    next_id = 2
    for seg in timeline.segments:
        if seg.source_path not in asset_ids:
            rid = f"r{next_id}"
            next_id += 1
            asset_ids[seg.source_path] = rid
            a = SubElement(
                resources,
                "asset",
                id=rid,
                name=seg.source_name,
                hasVideo="1",
                format="r1",
            )
            SubElement(a, "media-rep", kind="original-media", src=Path(seg.source_path).resolve().as_uri())

    music_rid = f"r{next_id}"
    ma = SubElement(
        resources,
        "asset",
        id=music_rid,
        name=Path(timeline.music_path).name,
        hasAudio="1",
        duration=rt(timeline.target_duration),
    )
    SubElement(ma, "media-rep", kind="original-media", src=Path(timeline.music_path).resolve().as_uri())

    lib = SubElement(root, "library")
    evt = SubElement(lib, "event", name="music-video-anything")
    proj = SubElement(evt, "project", name=f"{timeline.project_name} ({timeline.variant_id})")
    seq = SubElement(proj, "sequence", format="r1", duration=rt(timeline.target_duration), tcStart="0s", tcFormat="NDF")
    spine = SubElement(seq, "spine")

    for seg in timeline.segments:
        if seg.blackout:
            clip_el = SubElement(spine, "gap", name="black", offset=rt(seg.timeline_in), start=rt(seg.src_in), duration=rt(seg.duration))
        else:
            clip_el = SubElement(
                spine,
                "asset-clip",
                name=f"{seg.clip_id}_{seg.section}",
                ref=asset_ids[seg.source_path],
                offset=rt(seg.timeline_in),
                start=rt(seg.src_in),
                duration=rt(seg.duration),
            )
        if seg.index == 0:
            # Attach master music track on lane -1 anchored to opening clip
            SubElement(
                clip_el,
                "asset-clip",
                lane="-1",
                name=Path(timeline.music_path).name,
                ref=music_rid,
                offset=rt(seg.src_in),
                start="0s",
                duration=rt(timeline.target_duration),
            )

    xml_bytes = b'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + tostring(root, encoding="utf-8")
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(xml_bytes)
    return p


def export_edl(timeline: TimelineIR, out_path: str | Path) -> Path:
    """Export CMX 3600 EDL (Premiere Pro, DaVinci Resolve, Avid)."""
    fps_int = max(1, int(round(timeline.fps)))
    lines = [
        f"TITLE: {timeline.project_name.upper()} - {timeline.variant_id.upper()}",
        "FCM: NON-DROP FRAME",
        "",
    ]
    for i, seg in enumerate(timeline.segments, start=1):
        reel = "BL      " if seg.blackout else seg.clip_id.upper()[:8].ljust(8)
        s_in = _seconds_to_smpte(seg.src_in, fps_int)
        s_out = _seconds_to_smpte(seg.src_in + seg.duration, fps_int)
        r_in = _seconds_to_smpte(seg.timeline_in, fps_int)
        r_out = _seconds_to_smpte(seg.timeline_out, fps_int)
        lines.append(f"{i:03d}  {reel} V     C        {s_in} {s_out} {r_in} {r_out}")
        if seg.speed != 1.0:
            lines.append(f"M2   {reel} {seg.speed * fps_int:05.1f}                {s_in}")
        if not seg.blackout:
            lines.append(f"* FROM CLIP NAME: {seg.source_name}")
        lines.append(f"* COMMENT: section={seg.section} trans={seg.transition_in} loop={seg.loop_mode} | {seg.story_note}")
        lines.append("")

    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def export_preview_html(
    timelines: list[TimelineIR],
    audio_map: AudioMap,
    ref_ast: ReferenceEditAST,
    rendered_mp4_map: dict[str, Path],
    out_path: str | Path,
) -> Path:
    """Build a standalone HTML visual review board comparing all 3 director cuts & timelines."""
    out_p = Path(out_path).resolve()
    out_dir = out_p.parent

    section_colors = {
        "intro": "#38bdf8",
        "verse": "#818cf8",
        "build": "#f59e0b",
        "drop": "#f43f5e",
        "chorus": "#ec4899",
        "bridge": "#2dd4bf",
        "outro": "#94a3b8",
    }

    cards_html = []
    for tl in timelines:
        mp4 = rendered_mp4_map.get(tl.variant_id)
        rel_mp4 = quote(str(mp4.relative_to(out_dir))) if mp4 and mp4.exists() and str(mp4).startswith(str(out_dir)) else ""
        video_block = (
            f'<video controls preload="metadata" src="{rel_mp4}"></video>'
            if rel_mp4
            else '<div class="placeholder">Not rendered yet</div>'
        )
        bars = []
        total = max(tl.target_duration, 0.1)
        for seg in tl.segments:
            pct = max(1.2, (seg.duration / total) * 100.0)
            col = section_colors.get(seg.section, "#6366f1")
            tip = html.escape(f"#{seg.index + 1} [{seg.section}] {seg.clip_id} ({seg.duration:.2f}s, {seg.transition_in})")
            bars.append(f'<span class="seg" style="width:{pct:.2f}%;background:{col}" title="{tip}"></span>')

        rows = []
        for seg in tl.segments[:14]:
            rows.append(
                f"<tr><td>{seg.index + 1}</td><td><code>{seg.section}</code></td>"
                f"<td>{seg.timeline_in:.2f}–{seg.timeline_out:.2f}s</td>"
                f"<td><code>{seg.clip_id}</code></td><td>{seg.transition_in}</td>"
                f"<td>{html.escape(seg.story_note)}</td></tr>"
            )
        more_note = f"<p class='muted'>… +{len(tl.segments) - 14} more cuts</p>" if len(tl.segments) > 14 else ""

        cards_html.append(
            f"""
            <article class="card">
              <div class="card-head">
                <div>
                  <h2>{html.escape(tl.variant_title)}</h2>
                  <p class="muted">{html.escape(tl.variant_tagline)}</p>
                </div>
                <span class="badge">{html.escape(tl.look)}</span>
              </div>
              {video_block}
              <div class="meta">
                <span><b>{len(tl.segments)}</b> cuts</span>
                <span><b>{tl.target_duration:.1f}s</b></span>
                <span><b>{tl.bpm:.0f}</b> BPM</span>
                <span><b>{tl.aspect}</b></span>
              </div>
              <div class="timeline-bar">{''.join(bars)}</div>
              <table>
                <thead><tr><th>#</th><th>Section</th><th>Time</th><th>Clip</th><th>Trans</th><th>Story Beat</th></tr></thead>
                <tbody>{''.join(rows)}</tbody>
              </table>
              {more_note}
            </article>
            """
        )

    patterns_li = "".join(
        f"<li><code>{html.escape(p.kind)}</code>: {html.escape(p.description)}</li>" for p in ref_ast.patterns
    )

    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>music-video-anything — Director Cuts Review</title>
  <style>
    :root {{ color-scheme: dark; --bg:#0b0e14; --card:#131823; --border:#232b3e; --fg:#f1f5f9; --muted:#94a3b8; --accent:#6366f1; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; font-family: ui-sans-serif, system-ui, -apple-system, sans-serif; background:var(--bg); color:var(--fg); padding:28px; }}
    header {{ max-width:1360px; margin:0 auto 24px; display:flex; justify-content:space-between; align-items:flex-end; gap:16px; border-bottom:1px solid var(--border); padding-bottom:16px; }}
    h1 {{ margin:0; font-size:24px; }}
    .summary {{ max-width:1360px; margin:0 auto 24px; background:var(--card); border:1px solid var(--border); border-radius:14px; padding:16px 20px; }}
    .grid {{ max-width:1360px; margin:0 auto; display:grid; grid-template-columns:repeat(auto-fit, minmax(380px, 1fr)); gap:18px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:16px; display:flex; flex-direction:column; gap:12px; }}
    .card-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:8px; }}
    .card-head h2 {{ margin:0; font-size:17px; }}
    .muted {{ color:var(--muted); font-size:13px; margin:4px 0 0; }}
    .badge {{ background:#1e293b; border:1px solid #334155; padding:3px 9px; border-radius:999px; font-size:12px; white-space:nowrap; }}
    video {{ width:100%; border-radius:10px; background:#000; max-height:300px; }}
    .meta {{ display:flex; gap:14px; font-size:13px; color:var(--muted); }}
    .meta b {{ color:var(--fg); }}
    .timeline-bar {{ display:flex; height:12px; border-radius:6px; overflow:hidden; gap:1px; background:#020617; }}
    .seg {{ display:block; height:100%; }}
    table {{ width:100%; border-collapse:collapse; font-size:12px; }}
    th, td {{ text-align:left; padding:5px 6px; border-bottom:1px solid #1e293b; }}
    th {{ color:var(--muted); font-weight:600; }}
    code {{ background:#1e293b; padding:1px 5px; border-radius:4px; font-size:11px; }}
  </style>
</head>
<body>
  <header>
    <div>
      <h1>music-video-anything — Director Cuts Review</h1>
      <p class="muted">Audio: {html.escape(Path(audio_map.source_path).name)} ({audio_map.bpm:.1f} BPM, {audio_map.duration:.1f}s) · Reference: {html.escape(ref_ast.source_name)}</p>
    </div>
    <span class="badge">Zero AI Video Generation · Deterministic IR</span>
  </header>
  <section class="summary">
    <strong>Extracted Reference Grammar ({ref_ast.cuts_per_min:.0f} cuts/min · {ref_ast.drop_acceleration_ratio:.1f}x drop accel)</strong>
    <ul>{patterns_li}</ul>
  </section>
  <main class="grid">
    {''.join(cards_html)}
  </main>
</body>
</html>
"""
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(page, encoding="utf-8")
    return out_p
