---
name: music-video-anything
description: Edit existing user video clips and a song into a beat-locked, story-driven music video by reverse-engineering an optional reference video's editing grammar. Produces 3 director cuts (MP4) plus Premiere/DaVinci/Final Cut timelines (FCPXML, EDL, OTIO) with zero AI video generation cost.
---

# music-video-anything (`mva`) — Agent Runbook

You are directing a **footage-editing music video** from the user's **existing video clips** and a **song**, optionally borrowing the editing grammar (pacing, drop acceleration, transitions, color mood) of a **reference video**.

## Golden Rules (Non-Negotiable)

1. **NEVER generate AI diffusion video clips** unless the user explicitly asks to leave this skill's scope. You are editing **real existing footage**.
2. **NEVER hand-write raw FFmpeg timecodes or guess clip durations.** Always run `mva` deterministic tools and validate every `TimelineIR` JSON via `mva validate` before rendering.
3. **NEVER copy reference video pixels or audio.** Only extract structural editing grammar (`reference_ast.json` + `MV_DIRECTION.md`).
4. **Token efficiency (`vidx` rule):** Never inspect raw videos frame-by-frame. Read `clip_index_summary.md` (~600 tokens) and only inspect `contact_sheets/*.jpg` when you want to verify subject framing or narrative ordering.
5. **Storyboard gate:** Before final 1080p rendering, show the user `MV_DIRECTION.md` and `STORYBOARD.md` (or `preview.html`) unless they explicitly asked for one-shot `--auto`.

---

## Prerequisites Check

Verify `ffmpeg`, `ffprobe`, and `mva` are available:

```bash
which ffmpeg ffprobe
# Inside repo:
uv run --directory engine mva presets
# Or globally installed:
mva presets
```

---

## 6-Step Directing Workflow

### Step 1 — Intake
Gather (or infer from the user's prompt):
- `clips_dir`: folder of existing `.mp4` / `.mov` / `.mkv` footage
- `music_path`: song `.mp3` / `.wav`
- `reference`: optional reference video file path OR one of the built-in presets (`kpop_hype_drop`, `indie_cinema_film`, `tokyo_night_vlog`, `amv_flash_velocity`, `retro_nostalgia_tape`)
- `story`: optional 1-sentence mood/narrative arc (e.g., *"Quiet summer goodbye turning into a hopeful midnight run"*)
- `aspect`: `16:9` (YouTube/landscape), `9:16` (Shorts/Reels/TikTok), or `1:1`
- `duration`: full song or highlight cut (e.g., `30` seconds)

### Step 2 — Analyze Song & Reverse-Engineer Reference
```bash
mva analyze-audio <music_path> -o work/audio_map.json
# With a local reference video:
mva analyze-ref --video <ref_path> -o work/
# Or with a curated director preset:
mva analyze-ref --preset <preset_id> -o work/
```
Read `work/MV_DIRECTION.md` and `work/audio_map.json` to internalize BPM, drop timestamps, and the reference's cutting grammar.

### Step 3 — Low-Token Clip Indexing (`vidx` pattern)
```bash
mva index-clips <clips_dir> -o work/
```
Read `work/clip_index_summary.md`. If the user wants specific story ordering (e.g., *"start with ocean wide shots, save the neon street dance for the drop"*), open only the relevant `work/contact_sheets/cXX_*.jpg` images to confirm exact timestamps.

### Step 4 — Direct 3 Director Cuts & Customize Narrative
Generate 3 baseline beat-locked director cuts (Reference Clone, Slow-Burn 35mm Cinema, Drop Velocity Flash):
```bash
mva plan \
  --audio-map work/audio_map.json \
  --reference-ast work/reference_ast.json \
  --clip-index work/clip_index.json \
  --title "<Project Title>" \
  --story "<One-line narrative arc>" \
  --aspect 16:9 \
  --variants 3 \
  -o work/
```
Review `work/STORYBOARD.md`. You may refine `work/cuts/*.timeline.json` (swapping `clip_id`, `src_in`/`src_out`, `transition_in`, `story_note`, or `titles`) to elevate narrative payoff — **always follow any manual edit with:**
```bash
mva validate work/cuts/cut_01_reference.timeline.json --clip-index work/clip_index.json --in-place
```
Consult `references/pro-mv-craft.md`, `references/editing-grammar.md`, and `references/story-arcs.md` when fine-tuning.

### Step 5 — Fast Preview Gate
Render fast 480p previews or run `mva auto --preview` so the user can inspect pacing before spending time on 1080p masters:
```bash
mva render work/cuts/cut_01_reference.timeline.json -o work/cuts/cut_01_reference.mp4 --preview
```

### Step 6 — Final Master Render, Strict 5-Axis Critique & NLE Export
Render full quality (1080p), run the strict 5-axis verification layer (`mva critique` — 100pt audit on the actual MP4 for beat sync, motion-to-energy alignment, sidebar/framing cleanliness, reference rhythm fidelity, and story arc), and inspect `cuts/*_audit_sheet.jpg`:
```bash
mva render work/cuts/cut_01_reference.timeline.json -o work/cuts/cut_01_reference.mp4
mva critique work/cuts/cut_01_reference.mp4 \
  --timeline work/cuts/cut_01_reference.timeline.json \
  --audio-map work/audio_map.json \
  --reference-ast work/reference_ast.json \
  --audit-sheet work/cuts/cut_01_audit_sheet.jpg \
  --report-md work/CRITIC_REPORT.md
mva export work/cuts/cut_01_reference.timeline.json -o work/cuts/
```
If `critic.total_score < 80` or `fatal_failures` is non-empty, follow `recommendations` (or run `mva auto` which auto-refines on critic failure) before delivering.
Deliver to the user:
- Final `.mp4` director cut(s)
- Editable NLE timelines: `.otio` (OpenTimelineIO), `.fcpxml` (Final Cut Pro / DaVinci Resolve), `.edl` (Premiere Pro)
- `work/MV_DIRECTION.md`, `work/STORYBOARD.md`, `work/CRITIC_REPORT.md`, and `work/preview.html`
- Summary of `RenderQAReport` and `CriticReport` (see `references/qa-checklist.md`).

---

## One-Shot Fast Mode
When the user says *"just make 3 cuts right now"*:
```bash
mva auto \
  --clips <clips_dir> \
  --music <music_path> \
  --reference <ref_path> \
  --title "<Title>" \
  --story "<Story>" \
  --variants 3 \
  -o work/
```
