# QA checklist

- [ ] `mva validate <timeline.json> --clip-index <clip_index.json>` exits 0 with no errors.
- [ ] `manifest.json` has `"ok": true` (video and audio present, length within 0.15s).
- [ ] `CRITIC_REPORT.md` lists no defects.
- [ ] In the audit sheet, every recurring reference scene is played by the same clip, and the subject is readable in each tile.
- [ ] Watched `cut_01_reference.mp4` with sound at least once: cuts land with the music, and lyrics match what is sung.
- [ ] `.otio`, `.fcpxml`, and `.edl` exist next to each MP4.
