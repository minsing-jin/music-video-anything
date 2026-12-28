"""Curated director-grammar presets (pre-extracted Edit ASTs, zero copyright footage stored)."""

from __future__ import annotations

from .models import EditPattern, ReferenceEditAST


PRESET_REGISTRY: dict[str, ReferenceEditAST] = {
    "kpop_hype_drop": ReferenceEditAST(
        source_name="Preset: K-Pop Hype Drop",
        is_preset=True,
        duration=30.0,
        fps=30.0,
        aspect="9:16",
        bpm=128.0,
        median_shot_sec=0.95,
        min_shot_sec=0.45,
        max_shot_sec=3.2,
        cuts_per_min=62.0,
        cut_on_beat_ratio=0.94,
        drop_acceleration_ratio=2.8,
        opening_hold_sec=3.2,
        preferred_look="vivid_pop",
        color_temp="cool",
        avg_saturation=0.68,
        avg_brightness=0.56,
        transition_mix={"hard": 0.68, "flash": 0.22, "wipe_left": 0.10},
        motion_style="punch_beat",
        patterns=[
            EditPattern(
                rule_id="p1",
                kind="cut_every_n_beats",
                description="Drop cuts every 1-2 beats with punch zooms and occasional white flash on snares.",
                value=1.0,
            ),
            EditPattern(
                rule_id="p2",
                kind="pacing_accelerates_at_drop",
                description="Cutting density jumps 2.8x when the chorus/drop hits.",
                value=2.8,
            ),
            EditPattern(
                rule_id="p3",
                kind="opening_hook",
                description="Holds an establishing opening shot ~3.2s before first beat switch.",
                value=3.2,
            ),
        ],
    ),
    "indie_cinema_film": ReferenceEditAST(
        source_name="Preset: Indie 35mm Cinema",
        is_preset=True,
        duration=45.0,
        fps=24.0,
        aspect="16:9",
        bpm=96.0,
        median_shot_sec=2.6,
        min_shot_sec=1.1,
        max_shot_sec=5.5,
        cuts_per_min=23.0,
        cut_on_beat_ratio=0.78,
        drop_acceleration_ratio=1.6,
        opening_hold_sec=4.8,
        preferred_look="warm_film",
        color_temp="warm",
        avg_saturation=0.42,
        avg_brightness=0.48,
        transition_mix={"hard": 0.62, "dissolve": 0.26, "dip_black": 0.12},
        motion_style="push_in",
        patterns=[
            EditPattern(
                rule_id="p1",
                kind="cut_every_n_beats",
                description="Breathes on 4-beat downbars during verse; tightens to 2-beat cadence in chorus.",
                value=4.0,
            ),
            EditPattern(
                rule_id="p2",
                kind="emotional_dissolve",
                description="Uses soft cross-dissolves at section shifts to carry narrative continuity.",
                value=0.26,
            ),
            EditPattern(
                rule_id="p3",
                kind="opening_hook",
                description="Slow 4.8s establishing opening with subtle push-in and warm halation feel.",
                value=4.8,
            ),
        ],
    ),
    "tokyo_night_vlog": ReferenceEditAST(
        source_name="Preset: Tokyo Midnight Travel",
        is_preset=True,
        duration=30.0,
        fps=30.0,
        aspect="9:16",
        bpm=114.0,
        median_shot_sec=1.55,
        min_shot_sec=0.65,
        max_shot_sec=4.0,
        cuts_per_min=39.0,
        cut_on_beat_ratio=0.88,
        drop_acceleration_ratio=2.1,
        opening_hold_sec=3.6,
        preferred_look="cool_noir",
        color_temp="cool",
        avg_saturation=0.52,
        avg_brightness=0.44,
        transition_mix={"hard": 0.72, "dissolve": 0.14, "dip_black": 0.08, "flash": 0.06},
        motion_style="push_in",
        patterns=[
            EditPattern(
                rule_id="p1",
                kind="cut_every_n_beats",
                description="Cuts cleanly on every 2nd beat after build, contrasting wide street shots with closeups.",
                value=2.0,
            ),
            EditPattern(
                rule_id="p2",
                kind="pacing_accelerates_at_drop",
                description="Doubles rhythm at drop with subtle neon-cool contrast grade.",
                value=2.1,
            ),
        ],
    ),
    "amv_flash_velocity": ReferenceEditAST(
        source_name="Preset: AMV Flash Velocity",
        is_preset=True,
        duration=24.0,
        fps=30.0,
        aspect="16:9",
        bpm=140.0,
        median_shot_sec=0.75,
        min_shot_sec=0.35,
        max_shot_sec=2.6,
        cuts_per_min=76.0,
        cut_on_beat_ratio=0.96,
        drop_acceleration_ratio=3.2,
        opening_hold_sec=2.5,
        preferred_look="vivid_pop",
        color_temp="neutral",
        avg_saturation=0.72,
        avg_brightness=0.54,
        transition_mix={"hard": 0.58, "flash": 0.30, "wipe_left": 0.12},
        motion_style="punch_beat",
        patterns=[
            EditPattern(
                rule_id="p1",
                kind="cut_every_n_beats",
                description="Relentless 1-beat cutting after the drop with flash hits and camera punches.",
                value=1.0,
            ),
            EditPattern(
                rule_id="p2",
                kind="pacing_accelerates_at_drop",
                description="3.2x cut speed acceleration right on the beat drop.",
                value=3.2,
            ),
        ],
    ),
    "retro_nostalgia_tape": ReferenceEditAST(
        source_name="Preset: Nostalgia Super-8 Tape",
        is_preset=True,
        duration=40.0,
        fps=24.0,
        aspect="16:9",
        bpm=88.0,
        median_shot_sec=2.2,
        min_shot_sec=0.9,
        max_shot_sec=4.8,
        cuts_per_min=27.0,
        cut_on_beat_ratio=0.80,
        drop_acceleration_ratio=1.5,
        opening_hold_sec=4.2,
        preferred_look="vintage_fade",
        color_temp="warm",
        avg_saturation=0.36,
        avg_brightness=0.55,
        transition_mix={"hard": 0.55, "dissolve": 0.30, "dip_black": 0.15},
        motion_style="pull_out",
        patterns=[
            EditPattern(
                rule_id="p1",
                kind="cut_every_n_beats",
                description="Memory-album pacing: gentle 2-4 beat holds with faded film contrast.",
                value=3.0,
            ),
            EditPattern(
                rule_id="p2",
                kind="emotional_dissolve",
                description="High dissolve ratio creates dreamlike memory montage.",
                value=0.30,
            ),
        ],
    ),
}


def get_preset(name: str) -> ReferenceEditAST:
    key = name.strip().lower()
    if key not in PRESET_REGISTRY:
        available = ", ".join(sorted(PRESET_REGISTRY))
        raise KeyError(f"Unknown preset '{name}'. Available: {available}")
    return PRESET_REGISTRY[key].model_copy(deep=True)


def list_presets() -> list[dict[str, object]]:
    out = []
    for key, ast in PRESET_REGISTRY.items():
        out.append(
            {
                "id": key,
                "name": ast.source_name.replace("Preset: ", ""),
                "bpm": ast.bpm,
                "cuts_per_min": ast.cuts_per_min,
                "median_shot_sec": ast.median_shot_sec,
                "look": ast.preferred_look,
                "aspect": ast.aspect,
                "tagline": ast.patterns[0].description if ast.patterns else "",
            }
        )
    return out
