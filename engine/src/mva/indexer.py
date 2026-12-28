"""Viral-Grade Footage Indexer (v4):
1. High-FPS Motion-Beat Extraction (12 fps on 96x54 proxy -> 83ms precision, fast CPU)
   pinpointing exact internal physical impact frames (`motion_beats[]`: footfalls, claps, arm swings, head snaps)
2. 2D Dominant Motion Flow Vectors (`entry_flow_xy`, `exit_flow_xy`) for Match-Cut continuity across clips
3. Broadcast Clutter Detector (`clutter_score`: detects burned-in variety subtitles & high-edge text overlays in lower third)
4. Diegetic Audio Hook Detector (`audio_hook_score`: sharp laughs, shouts, iconic lines suitable for pre-drop punch-in)
5. Semantic Tagging (`semantic_tags`: automatic multimodal cue tags + optional VLM JSON hook via `semantics.json`)
"""

from __future__ import annotations

import hashlib
import json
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


def _estimate_subtitle_clutter(gray_seg: np.ndarray) -> float:
    """Detect heavy burned-in variety-show captions/text overlays (sharp white+black stroke bands in lower/mid-lower frame)."""
    if gray_seg.size == 0:
        return 0.0
    _, h, w = gray_seg.shape
    band = gray_seg[:, int(h * 0.56) : int(h * 0.94), int(w * 0.08) : int(w * 0.92)]
    upper = gray_seg[:, int(h * 0.08) : int(h * 0.45), int(w * 0.08) : int(w * 0.92)]
    if band.size < 16 or upper.size < 16:
        return 0.0
    # Horizontal & vertical high-contrast edge density (Korean variety captions have thick black stroke around bright white text!)
    gx_b = np.abs(band[:, :, 1:] - band[:, :, :-1])
    gx_u = np.abs(upper[:, :, 1:] - upper[:, :, :-1])
    strong_edges_b = float(np.mean(gx_b > 0.28))
    strong_edges_u = float(np.mean(gx_u > 0.28))
    # Bright white pixels sitting right next to dark stroke pixels in lower band
    excess = max(0.0, strong_edges_b - strong_edges_u * 0.75)
    return round(min(1.0, excess * 7.5), 3)


def _estimate_2d_flow(gray_a: np.ndarray, gray_b: np.ndarray) -> list[float]:
    """Fast coarse 2D translation/motion direction vector (dx, dy) in [-1, 1] via small-shift correlation."""
    h, w = gray_a.shape
    if h < 12 or w < 12:
        return [0.0, 0.0]
    pad = 4
    ref = gray_a[pad : h - pad, pad : w - pad]
    best_dx, best_dy = 0, 0
    best_err = float(np.mean(np.abs(ref - gray_b[pad : h - pad, pad : w - pad])))
    for dy in (-3, 0, 3):
        for dx in (-4, -2, 0, 2, 4):
            if dx == 0 and dy == 0:
                continue
            cand = gray_b[pad + dy : h - pad + dy, pad + dx : w - pad + dx]
            err = float(np.mean(np.abs(ref - cand)))
            if err < best_err * 0.96:
                best_err = err
                best_dx, best_dy = dx, dy
    return [round(best_dx / 4.0, 3), round(best_dy / 3.0, 3)]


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


def _extract_clip_audio_curves(video_path: Path, duration: float, has_audio: bool) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return (times, speech_norm, hook_burst_norm) from the clip's own audio track."""
    if not has_audio:
        t = np.linspace(0.0, max(0.5, duration), 10)
        z = np.zeros_like(t)
        return t, z, z
    try:
        sr = 8000
        pcm = extract_pcm_mono(video_path, sample_rate=sr, max_seconds=duration)
        y = np.frombuffer(pcm, dtype=np.float32)
        if y.size < 800:
            t = np.linspace(0.0, max(0.5, duration), 10)
            z = np.zeros_like(t)
            return t, z, z
        hop, win = 400, 800  # 20 Hz
        n = 1 + (y.size - win) // hop
        stride = y.strides[0]
        frames = np.lib.stride_tricks.as_strided(y, shape=(n, win), strides=(hop * stride, stride))
        rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
        spec = np.abs(np.fft.rfft(frames * np.hanning(win), axis=1))
        freqs = np.fft.rfftfreq(win, d=1.0 / sr)
        v_mask = (freqs >= 250.0) & (freqs <= 3200.0)
        v_e = np.mean(spec[:, v_mask], axis=1)

        scale = max(float(np.percentile(v_e, 95)), 1.2)
        speech_norm = np.clip(v_e / (scale + 1e-6), 0.0, 1.0)

        # Hook bursts: sharp spoken/shouted transients standing out clearly above clip median level
        med_r = float(np.median(rms)) + 1e-5
        burst = np.clip((rms / med_r - 1.2) / 2.2, 0.0, 1.0) * speech_norm
        times = (np.arange(n) * hop) / float(sr)
        return times, speech_norm, burst
    except Exception:
        t = np.linspace(0.0, max(0.5, duration), 10)
        z = np.zeros_like(t)
        return t, z, z


def _measure_periodicity_and_bpm(seg_motion: np.ndarray, sample_fps: float) -> tuple[float, float]:
    if seg_motion.size < 10 or float(np.std(seg_motion)) < 0.015:
        return 0.0, 0.0
    centered = seg_motion - float(np.mean(seg_motion))
    ac = np.correlate(centered, centered, mode="full")[centered.size - 1 :]
    if ac[0] <= 1e-8:
        return 0.0, 0.0
    ac = ac / ac[0]
    min_lag = max(2, int(round(0.35 * sample_fps)))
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
    if w_motion >= 0.36 or (w_motion >= 0.22 and periodicity >= 0.34):
        return "dance_rhythm"
    if (speech >= 0.30 or mouth >= 0.24) and (face_score >= 0.28 or shot_size in ("closeup", "medium")):
        return "performer_vocal"
    if shot_size == "wide" and w_motion < 0.26:
        return "establishing_wide"
    return "reaction_cutaway"


def _infer_semantic_tags(
    role: ShotRole,
    w_motion: float,
    w_luma: float,
    w_speech: float,
    w_hook: float,
    periodicity: float,
    shot_size: ShotSize,
    clutter: float,
) -> list[str]:
    """Generalized multimodal semantic cues for lyric-to-visual Kuleshov & irony matching."""
    tags: list[str] = [role, shot_size]
    if w_motion >= 0.50:
        tags += ["explosive", "crazy", "fast", "hot", "party", "dance"]
    elif w_motion >= 0.28:
        tags += ["grooving", "moving", "energetic", "dance"]
    else:
        tags += ["calm", "chill", "relaxed", "deadpan", "coffee", "quiet"]
    if periodicity >= 0.35:
        tags.append("loopable_dance")
    if w_speech >= 0.35:
        tags += ["talking", "singing", "vocal"]
    if w_hook >= 0.28:
        tags += ["shout_hook", "laugh_or_punchline"]
    if w_luma < 0.36:
        tags += ["night", "dark", "moody"]
    elif w_luma > 0.56:
        tags += ["day", "bright", "warm_light"]
    if clutter < 0.22:
        tags.append("clean_frame")
    else:
        tags.append("has_caption_clutter")
    return sorted(set(tags))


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
    vlm_overrides: dict[str, list[str]] | None = None,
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
    # 12 fps at compact 112x64 -> 83ms motion-beat precision (3x finer than v3!) while running in ~0.5s/clip on CPU!
    sample_fps = 12.0 if scan_dur <= 45.0 else 8.0
    sw, sh = 112, 64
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
    # Subsample sharpness at ~2 fps to keep CPU fast
    step_s = max(1, int(sample_fps // 2))
    sharp_vals = [_laplacian_sharpness(gray_frames[i]) for i in range(0, n_frames, step_s)]
    sharpness = round(float(np.mean(sharp_vals)), 3)

    mean_rgb = np.mean(frames, axis=(0, 1, 2))
    brightness = round(float(0.299 * mean_rgb[0] + 0.587 * mean_rgb[1] + 0.114 * mean_rgb[2]), 3)
    contrast = round(min(1.0, float(np.std(gray_frames)) * 2.8), 3)
    cmax = np.max(frames, axis=3)
    cmin = np.min(frames, axis=3)
    saturation = round(float(np.mean(np.where(cmax > 1e-5, (cmax - cmin) / (cmax + 1e-5), 0.0))), 3)

    fh, fw = gray_frames.shape[1], gray_frames.shape[2]
    face_roi = gray_frames[:, int(fh * 0.18) : int(fh * 0.68), int(fw * 0.26) : int(fw * 0.74)]

    if n_frames > 3:
        raw_diffs = np.mean(np.abs(frames[1:] - frames[:-1]), axis=(1, 2, 3))
        clamped = np.where(raw_diffs > 0.30, np.median(raw_diffs), raw_diffs)
        # Scale appropriately for 12fps delta (smaller per-frame step than 4fps)
        fps_gain = 6.5 * (sample_fps / 4.0) ** 0.65
        motion_curve = np.clip(clamped * fps_gain, 0.0, 1.0)
        motion_score = round(float(np.mean(motion_curve)), 3)
        peak_motion_score = round(float(np.percentile(motion_curve, 94)), 3)

        face_diffs = np.mean(np.abs(face_roi[1:] - face_roi[:-1]), axis=(1, 2))
        mouth_curve = np.clip(face_diffs * (fps_gain * 1.15), 0.0, 1.0)

        # High-precision internal motion-beats (footfall / clap / dance reversal hits, min 0.35s apart)
        min_dist = max(3, int(round(sample_fps * 0.38)))
        pk_idxs, _ = find_peaks(motion_curve, distance=min_dist, height=max(0.16, float(np.mean(motion_curve)) * 1.12))
        all_motion_beats = [round(float((i + 1) / sample_fps), 3) for i in pk_idxs]
        action_peaks = all_motion_beats[:16] or [round(float((int(np.argmax(motion_curve)) + 1) / sample_fps), 3)]
    else:
        motion_curve = np.array([0.25], dtype=np.float32)
        mouth_curve = np.array([0.20], dtype=np.float32)
        motion_score = peak_motion_score = 0.25
        all_motion_beats = [round(duration * 0.5, 3)]
        action_peaks = all_motion_beats

    speech_t, speech_curve, hook_curve = _extract_clip_audio_curves(video_path, duration=scan_dur, has_audio=bool(a_streams))
    mid_frame = frames[n_frames // 2]
    face_score, shot_size = _estimate_face_and_shot_size(mid_frame)

    warmth = float(mean_rgb[0] - mean_rgb[2])
    color_temp: ColorTemp = "warm" if warmth > 0.045 else ("cool" if warmth < -0.045 else "neutral")
    dominant_rgb = [int(round(float(x) * 255)) for x in mean_rgb]

    effective_energy = 0.45 * motion_score + 0.55 * peak_motion_score
    energy_bucket = "high" if effective_energy >= 0.45 else ("mid" if effective_energy >= 0.22 else "low")

    win_step = 2.5 if duration >= 8.0 else max(1.0, duration / 3.0)
    win_span = min(duration, max(3.2, win_step * 1.4))
    windows: list[ClipWindow] = []
    t_cur = 0.0
    extra_tags = (vlm_overrides or {}).get(video_path.name, [])

    while t_cur < duration - 0.6 and len(windows) < 16:
        ws = round(t_cur, 3)
        we = round(min(duration, t_cur + win_span), 3)
        f_lo = int(round(ws * sample_fps))
        f_hi = max(f_lo + 2, min(n_frames, int(round(we * sample_fps))))

        w_luma = round(float(np.mean(gray_frames[f_lo:f_hi])), 3)
        w_clutter = _estimate_subtitle_clutter(gray_frames[f_lo:f_hi:max(1, (f_hi - f_lo) // 4)])

        m_lo = min(f_lo, max(0, motion_curve.size - 1))
        m_hi = max(m_lo + 1, min(f_hi, motion_curve.size))
        seg_m = motion_curve[m_lo:m_hi]
        w_motion = round(float(np.mean(seg_m)), 3)
        w_mouth = round(float(np.mean(mouth_curve[m_lo:m_hi])), 3)
        peak_time = round(min(we - 0.05, ws + (int(np.argmax(seg_m)) + 0.5) / sample_fps), 3)
        win_mbeats = [mb for mb in all_motion_beats if ws + 0.05 <= mb <= we - 0.05] or [peak_time]

        # Coarse 2D entry/exit optical flow vectors for Pose/Motion Match-Cut continuity!
        e0 = min(n_frames - 2, f_lo)
        x0 = max(0, min(n_frames - 2, f_hi - 2))
        entry_flow = _estimate_2d_flow(gray_frames[e0], gray_frames[e0 + 1])
        exit_flow = _estimate_2d_flow(gray_frames[x0], gray_frames[x0 + 1])

        periodicity, est_bpm = _measure_periodicity_and_bpm(seg_m, sample_fps=sample_fps)

        s_mask = (speech_t >= ws) & (speech_t <= we)
        w_speech = round(float(np.mean(speech_curve[s_mask])), 3) if np.any(s_mask) else 0.0
        w_hook = round(float(np.max(hook_curve[s_mask])), 3) if np.any(s_mask) else 0.0

        w_face, w_size = _estimate_face_and_shot_size(frames[min(n_frames - 1, (f_lo + f_hi) // 2)])
        role = _classify_window_role(w_motion, periodicity, w_speech, w_mouth, w_face, w_size)
        sem_tags = _infer_semantic_tags(role, w_motion, w_luma, w_speech, w_hook, periodicity, w_size, w_clutter)
        if extra_tags:
            sem_tags = sorted(set(sem_tags + extra_tags))

        windows.append(
            ClipWindow(
                start=ws,
                end=we,
                peak_time=peak_time,
                motion_beats=win_mbeats[:8],
                entry_flow_xy=entry_flow,
                exit_flow_xy=exit_flow,
                motion_score=w_motion,
                periodicity_score=periodicity,
                estimated_motion_bpm=est_bpm,
                speech_activity=w_speech,
                mouth_activity=w_mouth,
                audio_hook_score=w_hook,
                clutter_score=w_clutter,
                semantic_tags=sem_tags,
                shot_role=role,
                sharpness=sharpness,
                brightness=w_luma,
                is_static_talk=(w_motion < 0.14 and w_speech < 0.20),
                energy_rank=("high" if w_motion >= 0.40 else ("mid" if w_motion >= 0.18 else "low")),
            )
        )
        t_cur += win_step

    avg_clutter = round(float(np.mean([w.clutter_score for w in windows])), 3) if windows else 0.0

    sheet_path: str | None = None
    if sheets_dir is not None:
        out_sheet = sheets_dir / f"{clip_id}_{video_path.stem}.jpg"
        crop_tag = f" | crop:{crop_box.sidebar_note}" if crop_box.has_sidebar else ""
        clean_u8 = frames_u8[:, :, cx0:cx1, :]
        _build_contact_sheet(clean_u8, timestamps, f"{clip_id} | {video_path.name} ({duration:.1f}s){crop_tag}", out_sheet)
        sheet_path = str(out_sheet)

    roles_found = sorted({w.shot_role for w in windows})
    usable = sharpness >= 0.04 and brightness >= 0.05 and duration >= 0.5
    tags = roles_found + [energy_bucket + "_motion", color_temp + "_tone"]
    if crop_box.has_sidebar:
        tags.append("auto_cropped")
    if avg_clutter >= 0.30:
        tags.append("broadcast_captions")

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
        clutter_score=avg_clutter,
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
    # Optional VLM semantic annotations file dropped next to clips by an agent/VLM pass
    vlm_file = root / "semantics.json"
    vlm_overrides: dict[str, list[str]] | None = None
    if vlm_file.exists():
        try:
            vlm_overrides = json.loads(vlm_file.read_text(encoding="utf-8"))
        except Exception:
            vlm_overrides = None

    files = sorted(
        p for p in root.iterdir() if p.is_file() and p.suffix.lower() in VIDEO_EXTS and not p.name.startswith(".")
    )
    if not files:
        raise ValueError(f"No video clips ({', '.join(sorted(VIDEO_EXTS))}) found in {root}")
    clips = [
        index_single_clip(f, clip_id=f"c{i:02d}", sheets_dir=sheets_dir, vlm_overrides=vlm_overrides)
        for i, f in enumerate(files, start=1)
    ]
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
        "| ID | File | Dur | Avg/Peak Motion | Clutter | Roles | Clean Crop |",
        "|---|---|---:|---|---:|---|---|",
    ]
    for c in index.clips:
        crop_s = c.crop_box.sidebar_note if c.crop_box.has_sidebar else "full"
        roles = ", ".join(sorted({w.shot_role for w in c.windows}))
        lines.append(
            f"| `{c.clip_id}` | {c.file_name} | {c.duration:.1f}s | "
            f"{c.motion_score:.2f} / **{c.peak_motion_score:.2f}** | {c.clutter_score:.2f} | `{roles}` | `{crop_s}` |"
        )
    return "\n".join(lines) + "\n"
