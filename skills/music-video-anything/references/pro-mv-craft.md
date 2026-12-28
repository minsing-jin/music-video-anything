# Pro MV Editing Craft (Agent Reference — Mandatory Rules)

Apply these production-grade MV editing rules whenever directing or refining a `TimelineIR`:

1. **Pre-Beat Anticipatory Cutting (ITU-R BT.1359)**:
   - Place picture cuts **1–2 frames (`-40ms..-67ms`) BEFORE the musical beat**, never late. Audio leading video feels sloppy; video leading audio by 1–2 frames locks visually onto the hit.
2. **Phrase-First Cadence (Anti-Metronome)**:
   - Hold shots across full vocal phrases / 1–2 musical bars (`1.8s–4.5s`). Never chop an entire song into 0.4s confetti.
   - Vary shot duration across sections: `Intro (long)` → `Verse (2-4 bars)` → `Build (tightening)` → `Drop/Chorus (1 bar + high action)` → `Bridge (reset hold)` → `Outro (resolved hold)`.
3. **Rule of Six & Shot-Size Contrast**:
   - Priority: Emotion (35%) > Rhythm (25%) > Story/Lyric (20%) > Eye-Trace (10%) > 2D Direction (6%) > 3D Continuity (4%).
   - Alternate shot sizes (`wide ↔ medium ↔ closeup`) across cuts; penalize consecutive identical shot sizes unless intentional beat jump-cut.
   - Keep face/focal centroid (`eye-trace`) within `<= 0.25` normalized distance across fast cuts (`<= 1.5s`).
4. **A-Plot vs B-Plot Weave**:
   - Vocal lines → `performer_vocal` (active mouth/speech) alternating periodically with `reaction_cutaway` (shot-reverse-shot).
   - Chorus / Drop → `dance_rhythm` (high periodic motion, subtle tempo speed match `0.88x–1.14x`).
5. **Respect Original Camera & Restrained Polish**:
   - **85–95% clean hard cuts.** Camera stays **STATIC (`motion="none"`)** by default — zero fake drifting/sliding.
   - **Flash frames**: 1–3 frames (`<= 0.10s`) ONLY on major drop hits (max 2–4 per MV).
   - **Dissolves**: ONLY in quiet Intro/Bridge/Outro — **NEVER inside a Chorus/Drop**.
   - **Shot Matching + Section Color Pacing**: Normalize per-clip luma differences to avoid harsh brightness jumps; subtly lift contrast/saturation (`+0.08/+0.10`) in Chorus/Drop vs restrained Verse.
   - **2.39:1 Letterbox**: Allowed ONLY on `16:9` cinema cuts (never on `9:16` vertical).
