---
name: music-video-anything
description: Re-edit existing user video clips and a song into a music video that follows a reference video's scene structure, rhythm, and color. Produces 3 cuts (MP4) plus Premiere/DaVinci/Final Cut timelines (FCPXML, EDL, OTIO). Edits real footage only; no AI video generation.
---

# music-video-anything (`mva`)

Turn the user's **existing clips** and a **song** into a music video. With a **reference video**, every recurring scene of the reference is played by one scene of the user's footage, at the reference's cut times.

## Rules

1. Edit real footage. Never generate video.
2. Never write FFmpeg timecodes by hand. Use `mva`, and run `mva validate` after any manual timeline edit.
3. Reference pixels and audio never go into the output.
4. Read `clip_index_summary.md` and `contact_sheets/*.jpg` instead of whole videos.
5. Look at the result before delivering it. `CRITIC_REPORT.md` finds defects; it cannot tell whether the edit feels right.

## Setup

```bash
which ffmpeg ffprobe
uv run --directory engine mva presets
```

The first run downloads the vision models (about 380 MB) and the lyric model (about 1.6 GB) once. `--no-lyrics` skips the second.

## 1. Collect inputs

Required: a clips folder and a song (file or URL). Ask for a reference video if none was given; it is the strongest control over mood. Do not ask about tone when there is a reference.

Ask only when the answer is not obvious:
- Which clip should carry the chorus? (`--hero-clip`)
- Without a reference: `--tone cinematic | ironic_meme | dance_hype`, or leave `auto` to follow the song.

If the reference is itself a music video for the same recording, use that recording as the song: cut times then match frame for frame. The engine detects this on its own.

For exact subtitles, ask for the lyrics and save them one line per row to a text file; pass it with `--lyrics <file>`. The engine shows that text on the sung timing and leaves out rows that are not sung. Without it, subtitles are transcribed and may contain mistakes.

## 2. Run

```bash
mva auto --clips <dir> --music <file|url> --reference <file|url> --duration 60 --preview --out work/
```

Without a reference, replace `--reference` with `--preset <id>`.

| Cut | What it is |
|---|---|
| `cut_01_reference` | The reference's order, lengths, and color |
| `cut_02_recast` | Same structure, different scenes in each role |
| `cut_03_song` | Built from lyric lines and beats |

## 3. Review

1. Open `work/cuts/cut_01_reference_audit_sheet.jpg`: reference frame on top, result below. Check that each role is played by a fitting, readable scene.
2. Read the cast line in `work/STORYBOARD.md`.
3. Read `work/CRITIC_REPORT.md`. Fix any listed defect. The metrics have no pass mark; `movement_on_beat_x` near 1.0 means movement ignores the beat.

To change the result, in order of cost:
- another roll: `--seed <n>` (analysis is reused)
- a different chorus actor: `--hero-clip <clip id or name>`
- one shot: edit `src_in`/`src_out` in `work/cuts/<cut>.timeline.json`, then
  `mva validate <timeline> --clip-index work/clip_index.json --in-place` and `mva render <timeline> -o <mp4>`

If a role has no fitting footage, say so and name what is missing (for example "no full-body dance clip for scene B"). More effects do not fix missing footage.

## 4. Deliver

Rerun without `--preview`, adding `--long-edge 1920` for 1080p. Hand over the MP4s, `compare_ref_vs_remake.mp4`, and the `.fcpxml`/`.edl`/`.otio` files. State which reference scene each clip plays, and any defect you did not fix.

Background reading: `references/pro-mv-craft.md`, `references/editing-grammar.md`, `references/story-arcs.md`. Checklist: `references/qa-checklist.md`.
