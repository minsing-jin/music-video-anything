"""Low-token footage indexer (v3 — generalized Performer/Dance/Reaction/Wide role classifier):
- Auto-crops livestream chat sidebars & black pillarboxes cleanly (both right AND left edges)
- Measures per-window:
  * `speech_activity` (from source clip's own audio vocal-band VAD 300-3400 Hz -> detects talking/singing!)
  * `mouth_activity` (visual localized motion inside upper-center face/mouth ROI vs outer background)
  * `periodicity_score` & `estimated_motion_bpm` (FFT autocorrelation of motion curve -> detects rhythmic dancing/grooving!)
  * `shot_role`: `performer_vocal` | `dance_rhythm` | `reaction_cutaway` | `establishing_wide`
- Builds clean 4x4 JPEG contact sheets for token-efficient agent peeking
"""

from __future__ import annotations

import hashlib
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from scipy.signal import find_peaks

from .media import extract_pcm_mono, extract_rgb_frames, parse_fps, probe_media
from .models import ClipIndex, ClipWindow, ColorTemp, CropBox, IndexedClip, ShotRole, ShotSize

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


def _file_hash_short(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        h.update(f.read(256 * 1024))
    h.update(str(path.stat().st_size).encode())
    return h.hexdigest()[:12]


def _laplacian_sharpness(gray: np.ndarray) -> float:
    lap = (
        -4.0 * gray[1:-1, 1:-1]
        + gray[:-2, 1:-1]
        + gray[2:, 1:-1]
        + gray[1:-1, :-2]
        + gray[1:-1, 2:]
    )
    return float(min(1.0, float(np.var(lap)) / 0.018))


def detect_clean_crop_box(frames: np.ndarray) -> CropBox:
    """Detect livestream chat sidebars (bright white/gray right or left columns) or black pillarboxes."""
    _, _, w, _ = frames.shape
    luma = 0.299 * frames[:, :, :, 0] + 0.587 * frames[:, :, :, 1] + 0.114 * frames[:, :, :, 2]
    sat = np.max(frames, axis=3) - np.min(frames, axis=3)

    col_sat = np.mean(sat, axis=(0, 1))
    col_white_frac = np.mean((luma > 0.78) & (sat < 0.14), axis=(0, 1))
    col_black_frac = np.mean(luma < 0.05, axis=(0, 1))

    is_chat_col = (col_white_frac > 0.48) & (col_sat < 0.15)
    is_black_col = col_black_frac > 0.88
    is_bad_col = is_chat_col | is_black_col

    right_cut = w
    bad_run = 0
    for c in range(w - 1, w - 1 - int(w * 0.36), -1):
        if is_bad_col[c]:
            bad_run += 1
            right_cut = c
        elif bad_run >= 4:
            break
        else:
            right_cut = w
            break

    left_cut = 0
    bad_run_l = 0
    for c in range(0, int(w * 0.32)):
        if is_bad_col[c]:
            bad_run_l += 1
            left_cut = c + 1
        elif bad_run_l >= 4:
            break
        else:
            left_cut = 0
            break

    notes = []
    if (w - right_cut) / w >= 0.07:
        right_cut = max(int(w * 0.58), right_cut - max(2, int(w * 0.02)))
        kind = "chat_right" if np.mean(is_chat_col[right_cut:]) > 0.3 else "pillar_right"
        notes.append(f"{kind}({round((1 - right_cut / w) * 100)}%)")
    else:
        right_cut = w

    if left_cut / w >= 0.07:
        left_cut = min(int(w * 0.35), left_cut + max(2, int(w * 0.02)))
        kind = "chat_left" if np.mean(is_chat_col[:left_cut]) > 0.3 else "pillar_left"
        notes.append(f"{kind}({round((left_cut / w) * 100)}%)")
    else:
        left_cut = 0

    x = round(left_cut / w, 4)
    cw = round((right_cut - left_cut) / w, 4)
    if cw < 0.55:
        return CropBox()
    return CropBox(x=x, y=0.0, w=cw, h=1.0, has_sidebar=bool(notes), sidebar_note=", ".join(notes))


def _estimate_face_and_shot_size(rgb: np.ndarray) -> tuple[float, ShotSize]:
    h, w, _ = rgb.shape
    cy0, cy1 = int(h * 0.12), int(h * 0.85)
    cx0, cx1 = int(w * 0.20), int(w * 0.80)
    center = rgb[cy0:cy1, cx0:cx1]
    r, g, b = center[:, :, 0], center[:, :, 1], center[:, :, 2]

    skin_mask = (r > 0.30) & (g > 0.18) & (b > 0.10) & (r > g) & (g > b) & ((r - b) > 0.06)
    skin_ratio = float(np.mean(skin_mask))

    gray_c = 0.299 * r + 0.587 * g + 0.114 * b
    gray_all = 0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]
    focus_ratio = min(1.0, float(np.var(gray_c)) / (float(np.var(gray_all)) * 1.3 + 1e-5))

    face_score = round(min(1.0, skin_ratio * 2.8 + focus_ratio * 0.35), 3)
    if skin_ratio > 0.20 or face_score > 0.68:
        shot_size: ShotSize = "closeup"
    elif skin_ratio > 0.07 or focus_ratio > 0.50:
        shot_size = "medium"
    else:
        shot_size = "wide"
    return face_score, shot_size


def _extract_clip_speech_curve(video_path: Path, duration: float, has_audio: bool) -> tuple[np.ndarray, np.ndarray]:
    """Compute speech/singing vocal-band energy curve (0..1) from the clip's own audio track."""
    if not has_audio:
        t = np.linspace(0.0, max(0.5, duration), 10)
        return t, np.zeros_like(t)
    try:
        sr = 8000
        pcm = extract_pcm_mono(video_path, sample_rate=sr, max_seconds=duration)
        y = np.frombuffer(pcm, dtype=np.float32)
        if y.size < 800:
            t = np.linspace(0.0, max(0.5, duration), 10)
            return t, np.zeros_like(t)
        hop = 400  # 20 Hz (50ms bins)
        win = 800
        n = 1 + (y.size - win) // hop
        stride = y.strides[0]
        frames = np.lib.stride_tricks.as_strided(y, shape=(n, win), strides=(hop * stride, stride))
        spec = np.abs(np.fft.rfft(frames * np.hanning(win), axis=1))
        freqs = np.fft.rfftfreq(win, d=1.0 / sr)
        v_mask = (freqs >= 250.0) & (freqs <= 3200.0)
        v_e = np.mean(spec[:, v_mask], axis=1)
        # Normalize relative to absolute floor so quiet rooms don't fake speech
        scale = max(float(np.percentile(v_e, 95)), 1.2)
        speech_norm = np.clip(v_e / (scale + 1e-6), 0.0, 1.0)
        times = (np.arange(n) * hop) / float(sr)
        return times, speech_norm
    except Exception:
        t = np.linspace(0.0, max(0.5, duration), 10)
        return t, np.zeros_like(t)


def _measure_periodicity_and_bpm(seg_motion: np.ndarray, sample_fps: float) -> tuple[float, float]:
    """Detect rhythmic dance/grooving loops via normalized autocorrelation of the motion curve."""
    if seg_motion.size < 8 or float(np.std(seg_motion)) < 0.02:
        return 0.0, 0.0
    centered = seg_motion - float(np.mean(seg_motion))
    ac = np.correlate(centered, centered, mode="full")[centered.size - 1 :]
    if ac[0] <= 1e-8:
        return 0.0, 0.0
    ac = ac / ac[0]
    # Search 0.35s..1.25s period (48..170 BPM visual motion cadence)
    min_lag = max(1, int(round(0.35 * sample_fps)))
    max_lag = min(ac.size - 1, int(round(1.25 * sample_fps)))
    if max_lag <= min_lag:
        return 0.0, 0.0
    sub = ac[min_lag : max_lag + 1]
    best_i = int(np.argmax(sub))
    peak_val = float(max(0.0, sub[best_i]))
    lag = min_lag + best_i
    est_bpm = round(60.0 / (lag / sample_fps), 1)
    return round(min(1.0, peak_val), 3), est_bpm


def _classify_window_role(
    w_motion: float,
    periodicity: float,
    speech: float,
    mouth: float,
    face_score: float,
    shot_size: ShotSize,
) -> ShotRole:
    """Generalized visual/audio role classification applicable to ANY footage."""
    # 1. Rhythmic full/upper-body dancing or high-energy physical movement
    if w_motion >= 0.36 or (w_motion >= 0.22 and periodicity >= 0.35):
        return "dance_rhythm"
    # 2. Person actively talking/singing/moving mouth on camera (great for vocal lyric phrases!)
    if (speech >= 0.32 or mouth >= 0.24) and (face_score >= 0.30 or shot_size in ("closeup", "medium")):
        return "performer_vocal"
    # 3. Wide establishing / atmospheric scene
    if shot_size == "wide" and w_motion < 0.26:
        return "establishing_wide"
    # 4. Expressive reaction / cutaway shot
    return "reaction_cutaway"


def _build_contact_sheet(frames_u8: np.ndarray, timestamps: list[float], clip_label: str, out_path: Path) -> None:
    cols, rows = 4, 4
    tw, th = 192, 108
    sheet = Image.new("RGB", (cols * tw, rows * th), (14, 16, 22))
    draw = ImageDraw.Draw(sheet)

    n = frames_u8.shape[0]
    pick_idxs = np.linspace(0, max(0, n - 1), min(cols * rows, n)).astype(int)
    for slot, idx in enumerate(pick_idxs):
        r, c = divmod(slot, cols)
        tile = Image.fromarray(frames_u8[idx]).resize((tw, th), Image.Resampling.BILINEAR)
        x0, y0 = c * tw, r * th
        sheet.paste(tile, (x0, y0))
        ts = timestamps[idx] if idx < len(timestamps) else 0.0
        draw.rectangle([x0 + 4, y0 + 4, x0 + 92, y0 + 20], fill=(0, 0, 0))
        draw.text((x0 + 8, y0 + 6), f"#{slot + 1} {ts:05.2f}s", fill=(245, 247, 255))

    draw.rectangle([0, rows * th - 18, cols * tw, rows * th], fill=(10, 12, 18))
    draw.text((8, rows * th - 15), clip_label, fill=(180, 210, 255))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path, format="JPEG", quality=82)


def index_single_clip(
    video_path: Path,
    clip_id: str,
    sheets_dir: Path | None = None,
    max_scan_seconds: float = 120.0,
) -> IndexedClip:
    info = probe_media(video_path)
    v_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "video"]
    a_streams = [s for s in info.get("streams", []) if s.get("codec_type") == "audio"]
    if not v_streams:
        raise ValueError(f"No video stream found in {video_path}")

    vs = v_streams[0]
    width = int(vs.get("width", 1920))
    height = int(vs.get("height", 1080))
    fps = parse_fps(vs)
    duration = float(info.get("format", {}).get("duration") or vs.get("duration") or 0.0)
    if duration <= 0.25:
        raise ValueError(f"Clip too short ({duration:.2f}s): {video_path}")

    scan_dur = min(duration, max_scan_seconds)
    sample_fps = 4.0 if scan_dur <= 60.0 else 2.0
    sw, sh = 192, 108
    raw = extract_rgb_frames(video_path, fps=sample_fps, width=sw, height=sh, max_seconds=scan_dur)
    fb = sw * sh * 3
    n_frames = len(raw) // fb
    if n_frames < 1:
        raise ValueError(f"Failed to sample frames from {video_path}")

    frames_u8 = np.frombuffer(raw[: n_frames * fb], dtype=np.uint8).reshape(n_frames, sh, sw, 3)
    frames_full = frames_u8.astype(np.float32) / 255.0
    timestamps = [round(i / sample_fps, 3) for i in range(n_frames)]

    crop_box = detect_clean_crop_box(frames_full)
    cx0 = int(round(crop_box.x * sw))
    cx1 = max(cx0 + 16, int(round((crop_box.x + crop_box.w) * sw)))
    frames = frames_full[:, :, cx0:cx1, :]

    gray_frames = 0.299 * frames[:, :, :, 0] + 0.587 * frames[:, :, :, 1] + 0.114 * frames[:, :, :, 2]
    sharp_vals = [_laplacian_sharpness(g) for g in gray_frames]
    sharpness = round(float(np.mean(sharp_vals)), 3)

    mean_rgb = np.mean(frames, axis=(0, 1, 2))
    brightness = round(float(0.299 * mean_rgb[0] + 0.587 * mean_rgb[1] + 0.114 * mean_rgb[2]), 3)
    contrast = round(min(1.0, float(np.std(gray_frames)) * 2.8), 3)
    cmax = np.max(frames, axis=3)
    cmin = np.min(frames, axis=3)
    saturation = round(float(np.mean(np.where(cmax > 1e-5, (cmax - cmin) / (cmax + 1e-5), 0.0))), 3)

    # Full-frame motion & localized face/mouth ROI motion (center upper-middle region)
    fh, fw = gray_frames.shape[1], gray_frames.shape[2]
    face_roi = gray_frames[:, int(fh * 0.18) : int(fh * 0.68), int(fw * 0.26) : int(fw * 0.74)]

    if n_frames > 2:
        raw_diffs = np.mean(np.abs(frames[1:] - frames[:-1]), axis=(1, 2, 3))
        clamped = np.where(raw_diffs > 0.32, np.median(raw_diffs), raw_diffs)
        motion_curve = np.clip(clamped * 6.5, 0.0, 1.0)
        motion_score = round(float(np.mean(motion_curve)), 3)
        peak_motion_score = round(float(np.percentile(motion_curve, 92)), 3)

        face_diffs = np.mean(np.abs(face_roi[1:] - face_roi[:-1]), axis=(1, 2))
        mouth_curve = np.clip(face_diffs * 8.0, 0.0, 1.0)

        min_dist = max(2, int(round(sample_fps * 1.2)))
        pk_idxs, _ = find_peaks(motion_curve, distance=min_dist, height=max(0.18, float(np.mean(motion_curve)) * 1.15))
        action_peaks = [round(float((i + 1) / sample_fps), 3) for i in pk_idxs] or [
            round(float((int(np.argmax(motion_curve)) + 1) / sample_fps), 3)
        ]
    else:
        motion_curve = np.array([0.25], dtype=np.float32)
        mouth_curve = np.array([0.20], dtype=np.float32)
        motion_score = peak_motion_score = 0.25
        action_peaks = [round(duration * 0.5, 3)]

    speech_t, speech_curve = _extract_clip_speech_curve(video_path, duration=scan_dur, has_audio=bool(a_streams))
    mid_frame = frames[n_frames // 2]
    face_score, shot_size = _estimate_face_and_shot_size(mid_frame)

    warmth = float(mean_rgb[0] - mean_rgb[2])
    color_temp: ColorTemp = "warm" if warmth > 0.045 else ("cool" if warmth < -0.045 else "neutral")
    dominant_rgb = [int(round(float(x) * 255)) for x in mean_rgb]

    effective_energy = 0.45 * motion_score + 0.55 * peak_motion_score
    energy_bucket = "high" if effective_energy >= 0.45 else ("mid" if effective_energy >= 0.22 else "low")

    # Build 3.0s overlapping windows (stride 2.5s) -> long enough to hold a full sung lyric phrase or dance groove!
    win_step = 2.5 if duration >= 8.0 else max(1.0, duration / 3.0)
    win_span = min(duration, max(3.2, win_step * 1.4))
    windows: list[ClipWindow] = []
    t_cur = 0.0
    while t_cur < duration - 0.6 and len(windows) < 16:
        ws = round(t_cur, 3)
        we = round(min(duration, t_cur + win_span), 3)
        f_lo = int(round(ws * sample_fps))
        f_hi = max(f_lo + 1, min(n_frames, int(round(we * sample_fps))))
        w_sharp = round(float(np.mean(sharp_vals[f_lo:f_hi])), 3)
        w_luma = round(float(np.mean(gray_frames[f_lo:f_hi])), 3)

        m_lo = min(f_lo, max(0, motion_curve.size - 1))
        m_hi = max(m_lo + 1, min(f_hi, motion_curve.size))
        seg_m = motion_curve[m_lo:m_hi]
        w_motion = round(float(np.mean(seg_m)), 3)
        w_mouth = round(float(np.mean(mouth_curve[m_lo:m_hi])), 3)
        peak_time = round(min(we - 0.05, ws + (int(np.argmax(seg_m)) + 0.5) / sample_fps), 3)
        periodicity, est_bpm = _measure_periodicity_and_bpm(seg_m, sample_fps=sample_fps)

        s_mask = (speech_t >= ws) & (speech_t <= we)
        w_speech = round(float(np.mean(speech_curve[s_mask])), 3) if np.any(s_mask) else 0.0

        w_face, w_size = _estimate_face_and_shot_size(frames[min(n_frames - 1, (f_lo + f_hi) // 2)])
        role = _classify_window_role(w_motion, periodicity, w_speech, w_mouth, w_face, w_size)

        is_static = w_motion < 0.14 and w_speech < 0.20
        w_rank = "high" if w_motion >= 0.40 else ("mid" if w_motion >= 0.18 else "low")
        windows.append(
            ClipWindow(
                start=ws,
                end=we,
                peak_time=peak_time,
                motion_score=w_motion,
                periodicity_score=periodicity,
                estimated_motion_bpm=est_bpm,
                speech_activity=w_speech,
                mouth_activity=w_mouth,
                shot_role=role,
                sharpness=w_sharp,
                brightness=w_luma,
                is_static_talk=is_static,
                energy_rank=w_rank,
            )
        )
        t_cur += win_step

    sheet_path: str | None = None
    if sheets_dir is not None:
        out_sheet = sheets_dir / f"{clip_id}_{video_path.stem}.jpg"
        crop_tag = f" | auto-crop:{crop_box.sidebar_note}" if crop_box.has_sidebar else ""
        clean_u8 = frames_u8[:, :, cx0:cx1, :]
        _build_contact_sheet(clean_u8, timestamps, f"{clip_id} | {video_path.name} ({duration:.1f}s){crop_tag}", out_sheet)
        sheet_path = str(out_sheet)

    roles_found = sorted({w.shot_role for w in windows})
    usable = sharpness >= 0.04 and brightness >= 0.05 and duration >= 0.5
    tags = roles_found + [energy_bucket + "_motion", color_temp + "_tone"]
    if crop_box.has_sidebar:
        tags.append("auto_cropped")

    return IndexedClip(
        clip_id=clip_id,
        file_name=video_path.name,
        file_path=str(video_path.resolve()),
        file_hash=_file_hash_short(video_path),
        duration=round(duration, 4),
        fps=fps,
        width=width,
        height=height,
        has_audio=bool(a_streams),
        sharpness=sharpness,
        brightness=brightness,
        contrast=contrast,
        saturation=saturation,
        motion_score=motion_score,
        peak_motion_score=peak_motion_score,
        action_peaks=action_peaks[:12],
        crop_box=crop_box,
        face_score=face_score,
        color_temp=color_temp,
        dominant_rgb=dominant_rgb,
        shot_size=shot_size,
        energy_bucket=energy_bucket,
        usable=usable,
        contact_sheet_path=sheet_path,
        windows=windows,
        tags=tags,
    )


def index_clips_folder(clips_dir: str | Path, sheets_dir: Path | None = None) -> ClipIndex:
    root = Path(clips_dir).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Clips directory not found: {root}")
    files = sorted(
        p for p in root.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not p.name.startswith(".")
    )
    if not files:
        raise ValueError(f"No video clips ({', '.join(sorted(VIDEO_EXTS))}) found in {root}")
    clips = [index_single_clip(f, clip_id=f"c{i:02d}", sheets_dir=sheets_dir) for i, f in enumerate(files, start=1)]
    return ClipIndex(
        clips_dir=str(root),
        clip_count=len(clips),
        total_source_duration=round(sum(c.duration for c in clips), 3),
        clips=clips,
    )


def render_clip_index_summary(index: ClipIndex) -> str:
    lines = [
        f"# Clip Index Summary ({index.clip_count} clips, {index.total_source_duration:.1f}s total)",
        "",
        "| ID | File | Dur | Avg/Peak Motion | Roles Detected | Clean Crop |",
        "|---|---|---:|---|---|---|",
    ]
    for c in index.clips:
        crop_s = c.crop_box.sidebar_note if c.crop_box.has_sidebar else "full"
        roles = ", ".join(sorted({w.shot_role for w in c.windows}))
        lines.append(
            f"| `{c.clip_id}` | {c.file_name} | {c.duration:.1f}s | "
            f"{c.motion_score:.2f} / **{c.peak_motion_score:.2f}** | `{roles}` | `{crop_s}` |"
        )
    return "\n".join(lines) + "\n"
