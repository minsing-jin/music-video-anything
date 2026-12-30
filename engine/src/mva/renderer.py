"""FFmpeg renderer. Every segment is encoded to an exact frame count, so cuts stay on the planned frame."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from .media import probe_media, run_cmd
from .models import ColorLook, Palette, RenderQAReport, TimelineIR, TimelineSegment

# Used when there is no reference palette to match (presets).
LOOK_FILTERS: dict[ColorLook, str] = {
    "neutral": "eq=contrast=1.02:saturation=1.02",
    "warm_film": "eq=contrast=1.05:brightness=-0.01:saturation=0.95,colorbalance=rs=0.05:gs=0.01:bs=-0.04",
    "cool_noir": "eq=contrast=1.10:brightness=-0.02:saturation=0.90,colorbalance=rs=-0.04:gs=0.0:bs=0.07",
    "vivid_pop": "eq=contrast=1.08:saturation=1.16",
    "vintage_fade": "eq=contrast=0.94:brightness=0.02:saturation=0.82,colorbalance=rs=0.05:gs=0.02:bs=-0.04",
}
_FONTS = (
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
)
_GRADE = 0.45
_MAX_SHIFT = 0.11


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONTS:
        if Path(path).exists():
            # AppleSDGothicNeo index 6 is Bold.
            return ImageFont.truetype(path, size, index=6 if "AppleSDGothicNeo" in path else 0)
    return ImageFont.load_default(size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, limit: float) -> str:
    lines = [""]
    for word in text.split():
        trial = f"{lines[-1]} {word}".strip()
        if lines[-1] and draw.textlength(trial, font=font) > limit:
            lines.append(word)
        else:
            lines[-1] = trial
    return "\n".join(lines[:3])


_SUNG = (255, 255, 255, 255)
_AHEAD = (255, 255, 255, 120)


def _overlay_png(size: tuple[int, int], lyric: str, sung: int, title: tuple[str, str] | None, corner: str | None, out: Path) -> None:
    """Transparent overlay. Lyric words already sung are bright, the rest of the line is dimmed, karaoke style."""
    width, height = size
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    unit = min(width, height)
    if lyric:
        font = _font(int(unit * 0.058))
        rows = _wrap(draw, lyric, font, width * 0.86).split("\n")
        stroke = max(2, unit // 240)
        gap = int(unit * 0.058 * 1.25)
        bottom = height * (0.93 if width >= height else 0.80)
        space = draw.textlength(" ", font=font)
        n = 0
        for r, row in enumerate(rows):
            y = bottom - (len(rows) - 1 - r) * gap
            x = (width - draw.textlength(row, font=font)) / 2
            for word in row.split(" "):
                colour = _SUNG if n < sung else _AHEAD
                draw.text((x, y), word, font=font, anchor="ld", fill=colour, stroke_width=stroke, stroke_fill=(0, 0, 0, 235 if n < sung else 150))
                x += draw.textlength(word, font=font) + space
                n += 1
    if title:
        x, y = width * 0.05, height * 0.06
        draw.text((x, y), title[0][:40], font=_font(int(unit * 0.062)), fill="white", stroke_width=max(1, unit // 360), stroke_fill=(0, 0, 0, 200))
        if title[1]:
            draw.text((x, y + unit * 0.082), title[1], font=_font(int(unit * 0.034)), fill=(235, 235, 235, 255), stroke_width=1, stroke_fill=(0, 0, 0, 200))
    if corner:
        draw.text((width * 0.97, height * 0.04), corner, font=_font(int(unit * 0.030)), anchor="ra", fill=(255, 255, 255, 170), stroke_width=1, stroke_fill=(0, 0, 0, 120))
    img.save(out)


def _grade(source: Palette, target: Palette) -> str:
    """Move the shot's mean colour, contrast and saturation part of the way to the reference shot."""
    k = min(1.30, max(0.85, (target.contrast / max(source.contrast, 0.02)) ** _GRADE))
    channels = []
    for name, src, ref in zip("rgb", source.rgb, target.rgb):
        shift = min(_MAX_SHIFT, max(-_MAX_SHIFT, _GRADE * (ref - src)))
        channels.append(f"{name}='clip((val-{src * 255:.2f})*{k:.4f}+{(src + shift) * 255:.2f},0,255)'")
    sat = min(1.45, max(0.75, (target.saturation / max(source.saturation, 0.05)) ** _GRADE))
    return f"lutrgb={':'.join(channels)},eq=saturation={sat:.3f}"


def _filters(seg: TimelineSegment, timeline: TimelineIR, width: int, height: int) -> str:
    c = seg.crop_box
    # delogo fills the box from its border; it must run on the source frame, before crop and scale.
    parts = [f"delogo=x={max(1, x)}:y={max(1, y)}:w={w}:h={h}" for x, y, w, h in seg.logos]
    parts += [
        f"crop=w=iw*{c.w:.5f}:h=ih*{c.h:.5f}:x=iw*{c.x:.5f}:y=ih*{c.y:.5f}",
        f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height}",
        f"setpts=(PTS-STARTPTS)/{seg.speed:.4f}",
        f"fps={timeline.fps:g}",
        _grade(seg.source_palette, seg.target_palette) if seg.target_palette else LOOK_FILTERS[timeline.look],
    ]
    if seg.transition_in == "flash":
        parts.append("fade=t=in:st=0:d=0.10:color=white")
    elif seg.transition_in == "dip_black":
        parts.append("fade=t=in:st=0:d=0.16:color=black")
    return ",".join([*parts, "setsar=1", "format=yuv420p"])


def _render_segment(seg: TimelineSegment, timeline: TimelineIR, size: tuple[int, int], quality: list[str], out: Path) -> None:
    width, height = size
    frames = round(seg.timeline_out * timeline.fps) - round(seg.timeline_in * timeline.fps)
    encode = ["-frames:v", str(frames), "-r", f"{timeline.fps:g}", "-c:v", "libx264", *quality, "-pix_fmt", "yuv420p",
              "-video_track_timescale", "30000", str(out)]
    if seg.blackout:
        run_cmd(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=black:s={width}x{height}:r={timeline.fps:g}", *encode])
        return
    vf = _filters(seg, timeline, width, height)
    source = ["-ss", f"{seg.src_in:.4f}", "-t", f"{seg.src_out - seg.src_in + 0.10:.4f}", "-i", seg.source_path]
    if seg.loop_mode == "none":
        # tpad covers a source that ends a frame early.
        graph = ["-vf", f"{vf},tpad=stop_mode=clone:stop_duration=1"]
    else:
        once = max(2, round(seg.loop_cycle_sec / seg.speed * timeline.fps))
        body = f"[0:v]{vf},trim=end_frame={once},setpts=N/({timeline.fps:g}*TB)"
        if seg.loop_mode == "ping_pong":
            body += "[p];[p]split[f][r];[r]reverse,setpts=N/({0:g}*TB)[b];[f][b]concat=n=2".format(timeline.fps)
            once *= 2
        graph = ["-filter_complex", f"{body},loop=loop=-1:size={once}:start=0,setpts=N/({timeline.fps:g}*TB)[v]", "-map", "[v]"]
    run_cmd(["ffmpeg", "-y", "-v", "error", *source, "-an", *graph, *encode], timeout=300)


def _overlay_track(timeline: TimelineIR, size: tuple[int, int], corner: str | None, tmp: Path) -> Path | None:
    """One concat list of transparent stills, changing only where the on-screen text changes."""
    total = timeline.target_duration
    title = timeline.titles[0] if timeline.titles else None
    marks = {0.0, total}
    for item in timeline.lyrics:
        marks |= {item.start, item.end, *(w.start for w in item.words)}
    if title:
        marks |= {title.start, title.start + title.duration}
    edges = sorted({round(round(min(m, total) * timeline.fps) / timeline.fps, 5) for m in marks})
    stills: dict[tuple, Path] = {}
    rows: list[str] = []
    for a, b in zip(edges[:-1], edges[1:]):
        mid = (a + b) / 2
        line = next((ln for ln in timeline.lyrics if ln.start <= mid < ln.end), None)
        lyric = line.text if line else ""
        sung = sum(1 for w in line.words if w.start <= mid) if line and line.words else len(lyric.split())
        head = (title.text, title.subtitle) if title and title.start <= mid < title.start + title.duration else None
        key = (lyric, sung, head)
        if key not in stills:
            stills[key] = tmp / f"text_{len(stills):04d}.png"
            _overlay_png(size, lyric, sung, head, corner, stills[key])
        rows += [f"file '{stills[key].as_posix()}'", f"duration {b - a:.5f}"]
    if not corner and not any(lyric or head for lyric, _, head in stills):
        return None
    rows.append(rows[-2])
    listing = tmp / "text.ffconcat"
    listing.write_text("ffconcat version 1.0\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return listing


def _audio_graph(timeline: TimelineIR, first_input: int) -> tuple[list[str], str]:
    """Song, ducked under any punched-in source voices."""
    total = timeline.target_duration
    punches = [s for s in timeline.segments if s.punch_in_audio]
    inputs: list[str] = []
    windows = "+".join(f"between(t,{s.timeline_in:.3f},{s.timeline_in + min(1.5, s.duration):.3f})" for s in punches)
    duck = f"volume='if({windows},0.28,1)':eval=frame," if punches else ""
    graph = [f"[1:a]{duck}afade=t=out:st={max(0.0, total - 0.8):.3f}:d=0.8,aresample=44100[song]"]
    labels = "[song]"
    for i, s in enumerate(punches):
        length = min(1.5, s.duration)
        inputs += ["-ss", f"{s.src_in:.4f}", "-t", f"{length:.4f}", "-i", s.source_path]
        delay = round(s.timeline_in * 1000)
        graph.append(
            f"[{first_input + i}:a]highpass=f=150,aresample=44100,afade=t=in:d=0.04,afade=t=out:st={max(0.0, length - 0.12):.3f}:d=0.12,adelay={delay}:all=1[v{i}]"
        )
        labels += f"[v{i}]"
    if punches:
        graph.append(f"{labels}amix=inputs={len(punches) + 1}:duration=first:normalize=0,alimiter=limit=0.95[a]")
        return inputs, ";".join(graph)
    return inputs, ";".join(graph).replace("[song]", "[a]")


def render_timeline(
    timeline: TimelineIR,
    output_path: str | Path,
    preview_mode: bool = False,
    watermark_text: str | None = None,
    on_progress: Callable[[float], None] | None = None,
) -> RenderQAReport:
    out = Path(output_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    width, height = timeline.width, timeline.height
    if preview_mode:
        scale = min(1.0, 854.0 / max(width, height))
        width, height = int(width * scale) & ~1, int(height * scale) & ~1
    quality = ["-preset", "ultrafast", "-crf", "20"] if preview_mode else ["-preset", "veryfast", "-crf", "16"]

    tmp = Path(tempfile.mkdtemp(prefix="mva_render_"))
    try:
        files = [tmp / f"seg_{s.index:04d}.mp4" for s in timeline.segments]
        workers = max(2, min(6, (os.cpu_count() or 4) // 2))
        with ThreadPoolExecutor(workers) as pool:
            jobs = [pool.submit(_render_segment, s, timeline, (width, height), quality, f) for s, f in zip(timeline.segments, files)]
            for done, job in enumerate(as_completed(jobs), start=1):
                job.result()
                if on_progress:
                    on_progress(0.8 * done / len(jobs))
        listing = tmp / "video.ffconcat"
        listing.write_text("ffconcat version 1.0\n" + "".join(f"file '{f.as_posix()}'\n" for f in files), encoding="utf-8")

        text = _overlay_track(timeline, (width, height), watermark_text, tmp)
        total = timeline.target_duration
        cmd = ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(listing), "-t", f"{total:.4f}", "-i", timeline.music_path]
        if text:
            cmd += ["-f", "concat", "-safe", "0", "-i", str(text)]
        voice_inputs, audio = _audio_graph(timeline, first_input=3 if text else 2)
        video = f"[2:v]fps={timeline.fps:g},format=rgba[t];[0:v][t]overlay=0:0:eof_action=repeat,format=yuv420p[v]" if text else "[0:v]null[v]"
        run_cmd(
            [*cmd, *voice_inputs, "-filter_complex", f"{video};{audio}", "-map", "[v]", "-map", "[a]", "-r", f"{timeline.fps:g}",
             "-frames:v", str(round(total * timeline.fps)), "-c:v", "libx264", "-preset", "veryfast", "-crf", "24" if preview_mode else "19",
             "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(out)],
            timeout=1800,
        )
        if on_progress:
            on_progress(1.0)
        return run_render_qa(out, expected_duration=total)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def render_side_by_side_compare(ref_path: str | Path, timeline: TimelineIR, remake: str | Path, output_path: str | Path, ref_offset: float) -> Path:
    """Reference (left) and remake (right) on the same song position."""
    out = Path(output_path).resolve()
    box = "scale=640:360:force_original_aspect_ratio=decrease,pad=640:360:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30"
    run_cmd(
        ["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, ref_offset):.4f}", "-i", str(ref_path), "-i", str(remake),
         "-filter_complex", f"[0:v]{box}[l];[1:v]{box}[r];[l][r]hstack,format=yuv420p[v]", "-map", "[v]", "-map", "1:a:0",
         "-t", f"{timeline.target_duration:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-shortest",
         "-movflags", "+faststart", str(out)],
        timeout=600,
    )
    return out


def run_render_qa(output_path: Path, expected_duration: float) -> RenderQAReport:
    info = probe_media(output_path)
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    actual = float(info.get("format", {}).get("duration", 0.0))
    delta = round(abs(actual - expected_duration), 3)
    notes = []
    if video is None:
        notes.append("Missing video stream.")
    if not audio:
        notes.append("Missing audio stream.")
    if delta > 0.15:
        notes.append(f"Duration is {actual:.2f}s, expected {expected_duration:.2f}s.")
    return RenderQAReport(
        ok=not notes,
        output_path=str(output_path),
        expected_duration=round(expected_duration, 3),
        actual_duration=round(actual, 3),
        duration_delta=delta,
        width=int(video.get("width", 0)) if video else 0,
        height=int(video.get("height", 0)) if video else 0,
        has_video=video is not None,
        has_audio=audio,
        file_size_bytes=output_path.stat().st_size,
        notes=notes,
    )
