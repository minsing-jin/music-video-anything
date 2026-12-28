# Post-Render QA Checklist

Before handing an edit back to the user, verify every item:

- [ ] `mva validate <timeline.json> --clip-index <clip_index.json>` exited `0` with **zero errors**.
- [ ] Every segment satisfies `0 <= src_in < src_out <= source.duration` and `duration >= 0.25s`.
- [ ] `RenderQAReport.ok == true`:
  - Both video and audio streams exist.
  - `abs(actual_duration - expected_duration) <= 0.6s`.
  - Output resolution matches requested aspect (`16:9`, `9:16`, or `1:1`).
- [ ] Pro NLE exports (`.otio`, `.fcpxml`, `.edl`) generated cleanly alongside the `.mp4`.
- [ ] No reference video frames or audio were copied — only `MV_DIRECTION.md` structural grammar.
