"""Offline synthetic demo asset generator (8 varied clips + rhythmic beat song + reference MV).
Enables instant end-to-end testing and web 'Try Demo' experience without copyrighted footage.
"""

from __future__ import annotations

import math
import wave
from pathlib import Path
import numpy as np

from .media import run_cmd


def _generate_beat_song(out_wav: Path, duration: float = 18.0, bpm: float = 120.0, sr: int = 22050) -> None:
    """Synthesize a musical electronic track with clear Intro -> Build -> Drop -> Outro structure."""
    n = int(round(duration * sr))
    t = np.arange(n, dtype=np.float32) / float(sr)
    beat_sec = 60.0 / bpm
    y = np.zeros(n, dtype=np.float32)

    # Warm chord progression pad
    chord_freqs = [220.0, 261.63, 329.63, 392.0]  # Am7
    for f in chord_freqs:
        y += 0.08 * np.sin(2.0 * math.pi * f * t)

    # Section energy envelope: quiet intro (0..4s), build (4..7s), loud drop (7..14.5s), outro (14.5..18s)
    env = np.where(t < 4.0, 0.35, np.where(t < 7.0, 0.55 + 0.35 * (t - 4.0) / 3.0, np.where(t < 14.5, 1.0, 0.40)))
    y *= env

    # Percussive kick on every beat + snare/hihat stronger in drop
    n_beats = int(duration / beat_sec)
    for b in range(n_beats):
        bt = b * beat_sec
        start = int(bt * sr)
        k_len = min(int(0.14 * sr), n - start)
        if k_len <= 0:
            continue
        kt = np.arange(k_len, dtype=np.float32) / float(sr)
        # Pitch-dropping synth kick
        freq = 135.0 * np.exp(-kt * 24.0) + 42.0
        phase = 2.0 * math.pi * np.cumsum(freq) / float(sr)
        amp = 0.72 if bt >= 7.0 else (0.45 if bt >= 4.0 else 0.25)
        y[start : start + k_len] += amp * np.sin(phase) * np.exp(-kt * 18.0)

        # Bright lead synth hit during drop
        if 7.0 <= bt < 14.5:
            lead_f = [440.0, 523.25, 659.25, 587.33][b % 4]
            l_len = min(int(0.28 * sr), n - start)
            lt = np.arange(l_len, dtype=np.float32) / float(sr)
            y[start : start + l_len] += 0.22 * np.sin(2.0 * math.pi * lead_f * lt) * np.exp(-lt * 6.0)

    peak = float(np.max(np.abs(y))) + 1e-6
    y = (y / peak) * 0.88
    pcm16 = (y * 32767.0).astype(np.int16)

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


def generate_demo_assets(out_dir: str | Path, duration: float = 16.0) -> dict[str, str]:
    """Generate 6 varied synthetic clips, a beat-structured song, and a reference edit."""
    root = Path(out_dir).resolve()
    clips_dir = root / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    song_path = root / "song.wav"
    _generate_beat_song(song_path, duration=duration, bpm=120.0)

    specs = [
        ("01_golden_horizon.mp4", 4.5, "color=c=#d97706:s=640x360:r=30,geq=r='r(X,Y)+25*sin(T*2+X/40)':g='g(X,Y)+15*cos(T+Y/40)':b='b(X,Y)'"),
        ("02_midnight_neon.mp4", 4.0, "testsrc2=s=640x360:r=30,hue=h=210+t*30:s=1.4,eq=brightness=-0.12:contrast=1.2"),
        ("03_city_pulse.mp4", 4.0, "mandelbrot=s=640x360:r=30:start_scale=2.2:end_scale=0.35,eq=saturation=1.3"),
        ("04_warm_portrait_sim.mp4", 4.5, "color=c=#c08457:s=640x360:r=30,drawbox=x=210:y=60:w=220:h=240:color=#eab696:t=fill,drawbox=x=245:y=95:w=150:h=160:color=#d99b78:t=fill"),
        ("05_hyper_strobe.mp4", 3.5, "smptebars=s=640x360:r=30,hue=h=t*180,scroll=h=0.04:v=0.02"),
        ("06_ocean_calm.mp4", 4.5, "color=c=#0f4c81:s=640x360:r=30,geq=r='r(X,Y)':g='g(X,Y)+20*sin(Y/25+T*3)':b='b(X,Y)+30*cos(X/35-T*2)'"),
    ]

    clip_paths = []
    for fname, dur, vf_src in specs:
        cp = clips_dir / fname
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                vf_src,
                "-t",
                f"{dur:.2f}",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(cp),
            ],
            timeout=60,
        )
        clip_paths.append(cp)

    # Build a synthetic reference video with clear slow intro -> fast 0.5s drop cuts
    ref_path = root / "reference.mp4"
    ref_parts = [
        (clip_paths[0], 0.0, 3.0),
        (clip_paths[5], 0.0, 2.0),
        (clip_paths[1], 0.0, 1.0),
        (clip_paths[2], 0.0, 0.5),
        (clip_paths[4], 0.0, 0.5),
        (clip_paths[3], 0.0, 0.5),
        (clip_paths[1], 0.5, 0.5),
        (clip_paths[4], 0.5, 0.5),
        (clip_paths[2], 0.5, 0.5),
        (clip_paths[0], 1.0, 2.0),
    ]
    tmp_list = root / "_ref_concat.txt"
    tmp_segs: list[Path] = []
    for i, (src, ss, dur) in enumerate(ref_parts):
        sp = root / f"_ref_seg_{i:02d}.mp4"
        run_cmd(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-ss",
                f"{ss:.2f}",
                "-t",
                f"{dur:.2f}",
                "-i",
                str(src),
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(sp),
            ],
            timeout=60,
        )
        tmp_segs.append(sp)
    tmp_list.write_text("\n".join(f"file '{p.as_posix()}'" for p in tmp_segs) + "\n", encoding="utf-8")
    run_cmd(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(tmp_list),
            "-i",
            str(song_path),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-shortest",
            str(ref_path),
        ],
        timeout=60,
    )
    tmp_list.unlink(missing_ok=True)
    for sp in tmp_segs:
        sp.unlink(missing_ok=True)

    return {
        "root": str(root),
        "clips_dir": str(clips_dir),
        "song_path": str(song_path),
        "reference_path": str(ref_path),
        "clip_count": str(len(clip_paths)),
    }
