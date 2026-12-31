# music-video-anything (`mva`)

> Give an agent your existing video clips, a song, and an optional reference video. Get a music video that follows the reference's scenes, rhythm, and color, plus editable FCPXML / EDL / OTIO timelines. No AI video generation.

**music-video-anything** edits footage you already have (phone videos, B-roll, stream clips) instead of generating new video with a diffusion model. The repository contains a Python engine (`mva-engine`), an agent skill for Claude Code and other coding agents, and a small web studio (**1-Cup MV**).

## Demo

Left: the reference (a "Toca Toca" anime dance video). Right: the same structure re-cut from 6 livestream clips (`cut_01_reference`, 45 s). Turn the sound on.

https://github.com/user-attachments/assets/3791a96c-2b07-4ad6-bd27-62511ca9aa14

Measured on the rendered file: 100% of planned cuts are visible, cut drift is 0 frames (p90), and 74% of cuts land within 60 ms of a beat or half beat. Movement landing on beats is still weak at 1.09, where 1.0 is chance.

> The music, animation, and livestream footage in the demo belong to their respective owners. It is shown only to demonstrate the technique and is not covered by this repository's MIT license.

## How it works

1. **Song**: tempo, beats, sections, energy, mood, and lyrics.
2. **Reference**: cuts, recurring scenes, shot energy, and color.
3. **Your clips**: split at their original cuts into short moments, with motion curves and crop boxes (black bars, chat columns, webcam insets).
4. **Casting**: each recurring scene of the reference is played by one scene of your footage. If the song is the same recording as the reference, cut times match frame for frame.
5. **Render and check**: frame-accurate FFmpeg render, color nudged toward the reference, karaoke-style subtitles, then measurements taken from the finished MP4.

Reference pixels and audio never go into the output. Analysis and rendering run locally on the CPU.

## Quick start

Requirements: Python 3.10+, [`uv`](https://docs.astral.sh/uv/), FFmpeg, and [Bun](https://bun.sh/) for the web studio.

```bash
cd engine
uv sync
```

Try it offline with synthetic clips, a beat track, and a reference:

```bash
cd engine
uv run mva demo-assets ./workspace/demo
uv run mva auto \
  --clips ./workspace/demo/clips \
  --music ./workspace/demo/song.wav \
  --reference ./workspace/demo/reference.mp4 \
  --variants 3 \
  --out ./workspace/out
```

The first run downloads the vision models (about 380 MB) and the lyric model (about 1.6 GB) once.

`--music` and `--reference` accept a file or a URL. Without `--reference`, a built-in preset is used (`--preset`, list them with `uv run mva presets`). Pass the exact lyrics with `--lyrics lyrics.txt` (one line per row), or turn subtitles off with `--no-lyrics`.

### Output

| File | Contents |
|---|---|
| `cuts/cut_01_reference.mp4` | The reference's order, shot lengths, and color |
| `cuts/cut_02_recast.mp4` | Same structure, different casting |
| `cuts/cut_03_song.mp4` | Built from lyric lines and beats |
| `cuts/compare_ref_vs_remake.mp4` | Reference and result side by side |
| `cuts/*.otio`, `*.fcpxml`, `*.edl` | Timelines for Premiere Pro, DaVinci Resolve, and Final Cut Pro |
| `MV_DIRECTION.md`, `STORYBOARD.md` | Reference shot table and casting per cut |
| `CRITIC_REPORT.md` | Measurements from the finished MP4 (no overall score) |

## Agent skill

```bash
# Copy the skill
cp -r skills/music-video-anything ~/.claude/skills/music-video-anything

# Or, as a Claude Code plugin
# /plugin marketplace add minsing-jin/music-video-anything
# /plugin install music-video-anything@music-video-anything

# Or, with the skills.sh CLI
# npx skills add minsing-jin/music-video-anything
```

## Web studio

```bash
cd web
bun install
bun run dev
# http://localhost:3100
```

Upload clips, a song, and a reference, then compare the three cuts, watch the result next to the reference, and see which clip plays which scene. The UI is in Korean. The paywall is a simulation; no payment is processed.

## Limitations

- Dance moves do not land precisely on the beat.
- If no clip fits a role, effects cannot fill the gap. Add footage for that role.
- A translucent logo over a static background is not detected.
- Auto-transcribed subtitles can be wrong.
- The end-to-end web flow from a YouTube link alone has not been verified.
- Numbers cannot tell you whether an edit feels right. Watch it.

## Repository layout

```text
engine/                     Python engine and the `mva` CLI (src/mva/, tests/)
skills/music-video-anything/  Agent skill and editing references
web/                        Bun server and studio frontend
.claude-plugin/             Claude Code plugin manifests
docs/                       Design notes and research (Korean)
```

## Documentation (Korean)

- [Development log](docs/DEVLOG.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Product plan](docs/PLAN.md)
- [Strategy](docs/STRATEGY.md)
- [Market research](docs/MARKET_RESEARCH.md)
- [Professional music video editing notes](docs/PRO_MV_CRAFT.md)
- [Analysis of viral re-edit videos](docs/VIRAL_MV_GAP_ANALYSIS.md)

## License

[MIT](LICENSE)
