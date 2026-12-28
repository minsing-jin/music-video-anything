# Editing Grammar Reference (`mva` Director Guide)

## 1. Cut Cadence by Song Section
| Section | Musical Role | Typical Shot Length | Editorial Rule |
|---|---|---|---|
| `intro` | Establish world, hook viewer | 3.0–5.0s (4–8 beats) | Hold opening shot; prefer wide establishing or atmospheric low-motion clip. |
| `verse` | Build character & story context | 1.8–3.5s (2–4 beats) | Alternate wide/medium/subject shots; preserve color temperature continuity. |
| `build` | Tension escalation before drop | 0.8–1.8s (1–2 beats) | Progressively shorten shot durations and raise `motion_score`. |
| `drop` / `chorus` | Emotional & rhythmic payoff | 0.5–1.5s (1–2 beats) | Lock every cut strictly to beats; reserve crispest high-motion shots here. |
| `bridge` | Exhale, contrast, intimacy | 2.5–4.0s (4 beats) | Slow down, favor `face_score >= 0.45` or calm visual contrast, use `dissolve`. |
| `outro` | Resolution & lingering afterimage | 3.0–5.0s (4–8 beats) | Pull-out or calm hold with clean audio+video fadeout. |

## 2. Transition Discipline (`vidx` & `eisencut` Rules)
- **Hard cuts should remain ≥65% of all joins.** Overusing effects screams "cheap template."
- **Never place two non-hard transitions back-to-back.**
- Use `flash` (0.10–0.16s) only on drop entries or strong snare hits in high-energy cuts.
- Use `dissolve` (0.25–0.38s) or `dip_black` (0.28s) strictly on emotional section boundaries (`bridge`, `outro`, or slow-burn cinema style).

## 3. Avoiding the "Known Clip Trap" (Videoworks Lesson)
- Never reuse the same `clip_id` in consecutive segments (`seg[i].clip_id != seg[i-1].clip_id`).
- If a clip is reused in a later section, advance to a **different `src_in..src_out` window** from `clip.windows[]` so the viewer sees a fresh moment.
