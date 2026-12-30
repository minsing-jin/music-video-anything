"""Footage indexer: turns a folder of clips into short, comparable moments.

Every moment lies inside one continuous source shot, carries a visual embedding, and is grouped into
library-wide scenes so the director can cast one scene as one character of the reference.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from .media import extract_pcm_mono, parse_fps, probe_media, sample_frames
from .models import ClipIndex, CropBox, FaceBox, IndexedClip, Moment
from .reference import SCENE_DISTANCE, face_box, faces_at, measure_palette
from .shots import detect_cuts
from .vision import axis_scores, cluster, embed_images, pack

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}
CURVE_FPS = 15.0
_W, _H = 256, 144
_SPAN = 2.0
_HOP = 1.0
_MAX_SCAN_SECONDS = 180.0


def _file_hash_short(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        h.update(f.read(256 * 1024))
    h.update(str(path.stat().st_size).encode())
    return h.hexdigest()[:12]


def detect_clean_crop(frames: np.ndarray) -> CropBox:
    """Trim black bars and chat columns that touch an edge of the frame. `frames` is uint8 RGB."""
    f = frames.astype(np.float32) / 255.0
    luma = f @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    sat = f.max(3) - f.min(3)
    _, h, w = luma.shape

    chat = (((luma > 0.78) & (sat < 0.14)).mean((0, 1)) > 0.45) & (sat.mean((0, 1)) < 0.15)
    bad_cols = chat | ((luma < 0.05).mean((0, 1)) > 0.95)

    def edge_run(bad: np.ndarray, limit: float) -> int:
        """Length of the bad run at the start, tolerating gaps narrower than 2%."""
        n, gap, end = len(bad), 0, 0
        for i in range(int(n * limit)):
            if bad[i]:
                end, gap = i + 1, 0
            else:
                gap += 1
                if gap > max(1, int(n * 0.02)):
                    break
        return end if end >= n * 0.02 else 0

    left, right = edge_run(bad_cols, 0.36), edge_run(bad_cols[::-1], 0.36)
    # Rows are judged without the trimmed columns: a white chat column hides the black bars next to it.
    bad_rows = (luma[:, :, left : w - right] < 0.05).mean((0, 2)) > 0.93
    top, bottom = edge_run(bad_rows, 0.30), edge_run(bad_rows[::-1], 0.30)
    cw, ch = (w - left - right) / w, (h - top - bottom) / h
    if cw < 0.5 or ch < 0.5 or (left + right + top + bottom) == 0:
        return CropBox()
    return CropBox(x=left / w, y=top / h, w=cw, h=ch, note=f"trim l{left / w:.0%} r{right / w:.0%} t{top / h:.0%} b{bottom / h:.0%}")


def _caption_clutter(gray: np.ndarray) -> float:
    """Burned-in captions show up as many hard vertical edges in the lower band."""
    _, h, w = gray.shape
    edges = np.abs(np.diff(gray, axis=2)) > 0.28
    lower = float(edges[:, int(h * 0.56) : int(h * 0.96), int(w * 0.08) : int(w * 0.92)].mean())
    upper = float(edges[:, int(h * 0.08) : int(h * 0.45), int(w * 0.08) : int(w * 0.92)].mean())
    return round(min(1.0, max(0.0, lower - 0.75 * upper) * 9.0), 3)


def _periodicity(curve: np.ndarray) -> float:
    if curve.size < 12 or float(curve.std()) < 1e-4:
        return 0.0
    c = curve - curve.mean()
    ac = np.correlate(c, c, "full")[c.size - 1 :]
    lo, hi = int(0.3 * CURVE_FPS), min(c.size - 2, int(1.25 * CURVE_FPS))
    return round(float(np.clip(ac[lo:hi].max() / ac[0], 0.0, 1.0)), 3) if hi > lo else 0.0


def _voice_curves(path: Path, seconds: float) -> tuple[np.ndarray, np.ndarray]:
    """Speech-band level and shout/laugh bursts at 20 Hz."""
    sr, hop, win = 8000, 400, 800
    y = np.frombuffer(extract_pcm_mono(path, sample_rate=sr, max_seconds=seconds), dtype=np.float32)
    if y.size <= win:
        return np.zeros(1), np.zeros(1)
    frames = np.lib.stride_tricks.sliding_window_view(y, win)[::hop]
    spec = np.abs(np.fft.rfft(frames * np.hanning(win), axis=1))
    freqs = np.fft.rfftfreq(win, 1.0 / sr)
    band = spec[:, (freqs >= 250) & (freqs <= 3200)].mean(1)
    speech = np.clip(band / max(float(np.percentile(band, 95)), 1.2), 0.0, 1.0)
    rms = np.sqrt((frames**2).mean(1) + 1e-12)
    burst = np.clip((rms / (float(np.median(rms)) + 1e-5) - 1.2) / 2.2, 0.0, 1.0) * speech
    return speech, burst


def _mouth_curve(gray: np.ndarray, faces: list[tuple[int, FaceBox | None]]) -> np.ndarray:
    """Mouth-area motion with head motion removed, relative to face size. Zero where no face is visible."""
    n, h, w = gray.shape
    out = np.zeros(n, dtype=np.float32)
    for (a, face), end in zip(faces, [i for i, _ in faces[1:]] + [n]):
        if face is None or face.h * h < 14:
            continue
        fh = face.h * h
        cx, cy = face.cx * w, face.cy * h
        x0, x1 = int(max(0, cx - fh * 0.28)), int(min(w, cx + fh * 0.28))

        def band(y0: float, y1: float) -> np.ndarray:
            part = gray[max(0, a - 1) : end, int(max(0, cy + y0 * fh)) : int(min(h, cy + y1 * fh)), x0:x1]
            return np.abs(np.diff(part, axis=0)).mean((1, 2)) if part.size else np.zeros(max(0, len(part) - 1))

        mouth, brow = band(0.12, 0.46), band(-0.42, -0.08)
        size = min(len(mouth), len(brow))
        start = a if a > 0 else 1
        out[start : start + size] = np.clip(np.nan_to_num(mouth[:size] - 0.8 * brow[:size]), 0.0, None)
    return out


def _contact_sheet(frames: np.ndarray, fps: float, label: str, out_path: Path) -> None:
    tw, th = 192, 108
    sheet = Image.new("RGB", (4 * tw, 4 * th + 18), (14, 16, 22))
    draw = ImageDraw.Draw(sheet)
    for slot, idx in enumerate(np.linspace(0, len(frames) - 1, min(16, len(frames))).astype(int)):
        x, y = slot % 4 * tw, slot // 4 * th
        sheet.paste(Image.fromarray(frames[idx]).resize((tw, th), Image.Resampling.BILINEAR), (x, y))
        draw.rectangle([x + 4, y + 4, x + 52, y + 18], fill=(0, 0, 0))
        draw.text((x + 7, y + 5), f"{idx / fps:.1f}s", fill=(245, 247, 255))
    draw.text((8, 4 * th + 3), label, fill=(200, 210, 230))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, quality=82)


def _webcam_inset(path: Path, duration: float, width: int, height: int) -> tuple[float, float, float, float] | None:
    """Region (x0, y0, x1, y1) of a small picture-in-picture that stays in one corner through the clip."""
    small: list[tuple[int, FaceBox]] = []
    for i, t in enumerate(np.linspace(0.05, 0.95, 10) * duration):
        for f in faces_at(path, float(t), width, height, min_score=0.5):
            if f.h < 0.10 and abs(f.cx - 0.5) > 0.2 and abs(f.cy - 0.5) > 0.2:
                small.append((i, f))
    for _, seed in small:
        same = [(i, f) for i, f in small if abs(f.cx - seed.cx) < 0.10 and abs(f.cy - seed.cy) < 0.05]
        if len({i for i, _ in same}) >= 5:
            x = [f.cx for _, f in same]
            y = [f.cy for _, f in same]
            pad_y = 1.4 * max(f.h for _, f in same)
            pad_x = pad_y * height / width * 1.3
            return min(x) - pad_x, min(y) - pad_y, max(x) + pad_x, max(y) + pad_y
    return None


def _without_inset(crop: CropBox, inset: tuple[float, float, float, float] | None) -> CropBox:
    """Trim the side of the crop that loses the least picture while removing the inset."""
    if inset is None:
        return crop
    x0, y0, x1, y1 = inset
    left, right, top, bottom = crop.x, crop.x + crop.w, crop.y, crop.y + crop.h
    if x0 >= right or x1 <= left or y0 >= bottom or y1 <= top:
        return crop
    options = [
        (left, top, right, y0) if y0 > 0.5 else (left, y1, right, bottom),
        (left, top, x0, bottom) if x0 > 0.5 else (x1, top, right, bottom),
    ]
    a, b, c, d = max(options, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
    if c - a < 0.4 or d - b < 0.4:
        return crop
    return CropBox(x=a, y=b, w=c - a, h=d - b, note=f"{crop.note} inset removed".strip())


def _logos(frames: np.ndarray) -> list[CropBox]:
    """Text-like marks whose strokes stay sharp in place while the footage under them changes (broadcaster logos).

    A translucent logo over a still background cannot be told from the room itself and is not found.
    """
    from scipy import ndimage

    step = max(1, int(CURVE_FPS))
    g = frames[::step].astype(np.float32).mean(3) / 255.0
    if len(g) < 6:
        return []
    _, h, w = g.shape
    e = np.maximum(np.abs(np.diff(g, axis=2))[:, :-1, :], np.abs(np.diff(g, axis=1))[:, :, :-1])
    still = (e > 0.10).mean(0) > 0.9
    around = ndimage.uniform_filter(g.std(0)[:-1, :-1], 15) > 0.05
    mask = still & around
    labels, _ = ndimage.label(ndimage.binary_dilation(mask, iterations=3))
    found: list[CropBox] = []
    for s in ndimage.find_objects(labels):
        bh, bw = s[0].stop - s[0].start, s[1].stop - s[1].start
        edge = s[0].start < 0.22 * h or s[0].stop > 0.78 * h
        if 0.04 * w < bw < 0.45 * w and bh < 0.2 * h and bw > 1.5 * bh and mask[s].mean() > 0.12 and edge:
            # Stroke detection misses a logo's thin first and last letters, so the box is widened sideways.
            pad_x, pad_y = max(3, bw // 6), 2
            x0, y0 = max(0, s[1].start - pad_x), max(0, s[0].start - pad_y)
            x1, y1 = min(w, s[1].stop + pad_x), min(h, s[0].stop + pad_y)
            found.append(CropBox(x=x0 / w, y=y0 / h, w=(x1 - x0) / w, h=(y1 - y0) / h, note="logo"))
    return found


def index_single_clip(path: Path, clip_id: str, sheets_dir: Path | None = None) -> tuple[IndexedClip, np.ndarray]:
    """Index one file. Returns the clip and the unit embedding of each of its moments."""
    info = probe_media(path)
    video = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError(f"No video stream found in {path}")
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    width, height = int(video.get("width", 1920)), int(video.get("height", 1080))
    rotation = next((abs(int(d["rotation"])) for d in video.get("side_data_list", []) if "rotation" in d), 0)
    if rotation in (90, 270):
        width, height = height, width

    cuts, duration = detect_cuts(path, max_seconds=_MAX_SCAN_SECONDS)
    frames = sample_frames(path, CURVE_FPS, _W, _H, max_seconds=_MAX_SCAN_SECONDS)
    n = len(frames)
    gray = np.empty((n, _H, _W), dtype=np.float32)
    for i in range(0, n, 256):
        gray[i : i + 256] = (frames[i : i + 256] @ np.array([0.299, 0.587, 0.114], dtype=np.float32)) / 255.0

    delta = np.zeros((n, _H, _W), dtype=np.float32)
    delta[1:] = np.abs(gray[1:] - gray[:-1])
    motion = delta.mean((1, 2))
    for c in cuts:
        i = min(n - 1, int(round(c.time * CURVE_FPS)))
        motion[max(0, i - 1) : i + 2] = motion[min(n - 1, i + 2)]
    # A movement "lands" where speed drops; those are the frames that should meet a beat.
    smooth = np.convolve(np.pad(motion, 1, mode="edge"), [0.25, 0.5, 0.25], "valid")
    accent = np.clip(np.concatenate([[0.0], smooth[:-1] - smooth[1:]]), 0.0, None)

    speech, burst = _voice_curves(path, duration) if has_audio else (np.zeros(1), np.zeros(1))
    bounds = [0.0, *[c.time for c in cuts], duration]
    moments: list[Moment] = []
    picked: list[np.ndarray] = []
    faces: list[tuple[int, FaceBox | None]] = []

    inset = _webcam_inset(path, duration, width, height)
    for a, b in zip(bounds[:-1], bounds[1:]):
        if b - a < 0.35:
            continue
        # Stay clear of the source's own cut so no foreign frame flashes at an edit point.
        a, b = a + (0.04 if a > 0 else 0.0), b - 0.05
        fa, fb = int(a * CURVE_FPS), max(int(a * CURVE_FPS) + 2, int(b * CURVE_FPS))
        crop = _without_inset(detect_clean_crop(frames[fa:fb:max(1, (fb - fa) // 12)]), inset)
        y0, y1 = int(crop.y * _H), int((crop.y + crop.h) * _H)
        x0, x1 = int(crop.x * _W), int((crop.x + crop.w) * _W)
        t = a
        while True:
            end = min(b, t + _SPAN)
            lo, hi = int(t * CURVE_FPS), min(n, max(int(t * CURVE_FPS) + 2, int(end * CURVE_FPS)))
            mid = min(n - 1, (lo + hi) // 2)
            face = face_box(path, mid / CURVE_FPS, width, height)
            faces.append((lo, face))
            view = gray[lo:hi, y0:y1, x0:x1]
            energy = delta[lo:hi, y0:y1, x0:x1].mean((0, 1))
            columns = np.arange(x0, x1) / _W
            focus = face.cx if face else float((energy * columns).sum() / (energy.sum() + 1e-6))
            lap = np.abs(4 * view[:, 1:-1, 1:-1] - view[:, :-2, 1:-1] - view[:, 2:, 1:-1] - view[:, 1:-1, :-2] - view[:, 1:-1, 2:])
            v0, v1 = int(t * 20), max(int(t * 20) + 1, int(end * 20))
            moments.append(
                Moment(
                    start=round(t, 3),
                    end=round(end, 3),
                    shot_start=round(a, 3),
                    shot_end=round(b, 3),
                    motion=round(float(motion[lo:hi].mean()), 5),
                    speech=round(float(speech[v0:v1].mean()) if v0 < speech.size else 0.0, 3),
                    voice_hook=round(float(burst[v0:v1].max()) if v0 < burst.size else 0.0, 3),
                    periodicity=_periodicity(motion[lo : min(n, lo + int(3 * CURVE_FPS))]),
                    clutter=_caption_clutter(view[:: max(1, len(view) // 4)]),
                    sharpness=round(float(lap.mean()), 5),
                    face=face,
                    focus_x=round(float(np.clip(focus, 0.0, 1.0)), 3),
                    palette=measure_palette(frames[lo:hi:6, y0:y1, x0:x1]),
                    crop=crop,
                )
            )
            picked.append(frames[mid, y0:y1, x0:x1])
            if end >= b - 0.35:
                break
            t += _HOP

    if not moments:
        raise ValueError(f"No usable footage in {path}")
    mouth = _mouth_curve(gray, faces)
    for m in moments:
        m.mouth = round(float(mouth[int(m.start * CURVE_FPS) : max(int(m.start * CURVE_FPS) + 1, int(m.end * CURVE_FPS))].mean()), 5)

    embeddings = embed_images(picked)
    axes = axis_scores(embeddings)
    for i, m in enumerate(moments):
        m.energy, m.valence, m.closeness, m.subject = (float(axes[k][i]) for k in ("energy", "valence", "closeness", "subject"))
        m.embedding = pack(embeddings[i])

    sheet: str | None = None
    if sheets_dir is not None:
        sheet_path = sheets_dir / f"{clip_id}_{path.stem}.jpg"
        _contact_sheet(frames, CURVE_FPS, f"{clip_id} {path.name} ({duration:.1f}s, {len(cuts) + 1} shots)", sheet_path)
        sheet = str(sheet_path)

    clip = IndexedClip(
        clip_id=clip_id,
        file_name=path.name,
        file_path=str(path.resolve()),
        file_hash=_file_hash_short(path),
        duration=round(duration, 4),
        fps=parse_fps(video),
        width=width,
        height=height,
        has_audio=has_audio,
        contact_sheet_path=sheet,
        moments=moments,
        curve_fps=CURVE_FPS,
        motion_curve=[round(float(v), 5) for v in motion],
        accent_curve=[round(float(v), 5) for v in accent],
        mouth_curve=[round(float(v), 5) for v in mouth],
        logos=_logos(frames),
    )
    return clip, embeddings


def index_clips_folder(clips_dir: str | Path, sheets_dir: Path | None = None, on_clip=None) -> ClipIndex:
    root = Path(clips_dir).resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Clips directory not found: {root}")
    files = sorted(p for p in root.iterdir() if p.suffix.lower() in VIDEO_EXTS and not p.name.startswith("."))
    if not files:
        raise ValueError(f"No video clips ({', '.join(sorted(VIDEO_EXTS))}) found in {root}")
    clips: list[IndexedClip] = []
    vectors: list[np.ndarray] = []
    for i, f in enumerate(files, start=1):
        if on_clip:
            on_clip(i, len(files), f.name)
        clip, emb = index_single_clip(f, clip_id=f"c{i:02d}", sheets_dir=sheets_dir)
        clips.append(clip)
        vectors.append(emb)
    labels = cluster(np.concatenate(vectors), SCENE_DISTANCE)
    for moment, label in zip((m for c in clips for m in c.moments), labels):
        moment.scene = int(label)
    return ClipIndex(
        clips_dir=str(root), clip_count=len(clips), total_source_duration=round(sum(c.duration for c in clips), 3), clips=clips
    )


def render_clip_index_summary(index: ClipIndex) -> str:
    lines = [
        f"# Clip index: {index.clip_count} clips, {index.total_source_duration:.1f}s",
        "",
        "| Clip | File | Dur | Source shots | Scenes | Faces | Captions |",
        "|---|---|---:|---:|---|---:|---:|",
    ]
    for c in index.clips:
        shots = len({m.shot_start for m in c.moments})
        scenes = ", ".join(str(s) for s in sorted({m.scene for m in c.moments}))
        faces = np.mean([m.face is not None for m in c.moments])
        clutter = np.mean([m.clutter for m in c.moments])
        lines.append(f"| `{c.clip_id}` | {c.file_name} | {c.duration:.1f}s | {shots} | {scenes} | {faces:.0%} | {clutter:.2f} |")
    return "\n".join(lines) + "\n"
