---
name: sdc-visual-polish
description: >
  Genre-agnostic Pass-2 visual critique, spatial framing, light/emissive integrity, WebGL2
  (`GL Compatibility`) readability, multi-channel game feel, and responsive HUD safety for SDC
  Game Engine projects. Load ONLY during Pass 2 after Pass 1 reaches a green `sdc verify`.
  Do NOT use during initial Pass-1 scaffolding, rigging math debugging, or `.sculta` syntax lookups.
license: MIT
compatibility: Requires Godot 4.7+ and `sdc` CLI; works with both vision-capable and text-only models.
---

# Visual Critique & Game-Feel Polish (`sdc-visual-polish`)

Load this skill **only after Pass 1 passes `sdc verify`**. These are universal craft principles —
adapt every choice to the project's aesthetic and genre; never enforce rigid templates.

## The 4 Universal Pass-2 Lenses

### 1. Intentional Depth & Horizon Resolution
- Separate **foreground** (focal subject / immediate play surface), **midground** (interactive
  landmarks / framing props), and **background** (distant silhouettes / sky / expanse).
- Resolve the world edge **deliberately for the setting** — never leave an accidental flat floor
  slab ending abruptly into a mismatched empty void:
  - Open vistas (ocean, desert, plains, sky): match `fog_enabled` (`fog_light_color` /
    `fog_sky_affect`) to `sky_horizon_color`, extend distant plane, or layer low-cost horizon rings.
  - Space / surreal / minimalist worlds: commit intentionally to starfield, gradient sky, or crisp
    framed drop-off with clear edge trim so it reads designed rather than unfinished.
  - Enclosed / urban / arena spaces: frame sightlines with perimeter silhouettes, landmarks, or
    architectural walls/elevation changes.

### 2. Light-Source Integrity & WebGL2 (`GL Compatibility`) Parity
- **Visible emitters:** `Light3D` nodes are invisible points/cones. Any fixture meant to emit light
  (lamps, beacons, thrusters, screens, windows) needs matching visible emissive geometry
  (`StandardMaterial3D.emission_enabled = true` in Godot — note `hullyeah` flattens Sculta
  `emissive=` into a non-emissive `asset_baked_pbr` atlas, so drive runtime glow in Godot).
- **Figure-ground readability:** Focal actors and key interactive landmarks should separate clearly
  from the play surface via value, hue, rim light, or metallic/roughness contrast.
- **WebGL2 parity:** `GL Compatibility` lacks Forward+ volumetric fog, SDFGI, SSR, and SSAO.
  Compensate deliberately when targeting Web:
  - Gate `tonemap_exposure` and `ambient_light_energy` conditionally via
    `RenderingServer.get_current_rendering_method() == "gl_compatibility"`.
  - Pair emissive cores with subtle additive halo meshes, billboards, or lightweight particles so
    lights glow legibly without post-process bloom or volumetrics.
  - Rely on baked isolated AO (`hullyeah` / Tier-2 Cycles) plus micro-surface breakup (e.g.,
    `shaders/sdc_weathering.gdshader`; see `skills/godot-shaders`).

### 3. Multi-Channel Game Feel
- Pair core player actions and major state transitions (impact, pickup, boost, fire, goal, damage)
  with **at least 2 complementary feedback channels** fitting the game's tone:
  - Spatial VFX / particles / trail / surface decal
  - Camera response (subtle FOV shift, spring lag, recoil kick, or micro-shake)
  - Material / emissive / light pulse on the actor or target
  - Articulated rig motion (`AnyMachineRig` `0..1` parameters) or tweened squash/recoil
  - Audio cue or responsive HUD counter/indicator pulse

### 4. Responsive Viewport-Safe UI (Cross-Ref `skills/godot-ui-control`)
- Keep `display/window/stretch/mode="canvas_items"` and `aspect="expand"` in `project.godot`.
- Anchor corner HUD clusters using edge-anchored **`MarginContainer`** + `VBoxContainer` /
  `HBoxContainer` (never hardcoded top-left pixel offsets near far edges, and never positive
  `offset_right`/`offset_bottom` when anchored at `1.0`).
- Ensure HUD text fits cleanly at both widescreen (`1280×720`) and narrower browser sizes (`800×600`).

## Lightweight Critique Protocol

- **Vision-capable models:** Inspect `01_sculta_quad.png`, `04_jolteon_preview.png`, and runtime
  captures (desktop default + `--rendering-driver opengl3` for WebGL2 parity). Check focal
  silhouette cohesion first, then lenses 1–4.
- **Text-only models (keep it lightweight — do NOT write elaborate throwaway probe scripts):**
  1. Read `[INFO]` advisories from `sdc verify <project_dir>` (`UI_OUTWARD_CLIP`,
     `WEB_MISSING_STRETCH_MODE`, `MAIN_3D_NO_LIGHT_OR_ENV`).
  2. Check Jolteon receipt luminance metrics (`artifacts/<asset>/current/receipt.json`:
     `y_p05`/`y_p50`/`y_p95`, `black_pct`, `blown_pct`) to catch dark/crushed or washed-out assets.
  3. Only if dynamic GDScript HUDs or lighting were built in code, add a 5–10 line assertion inside
     an existing `tests/test_*.gd` checking `Control.get_global_rect()` fits inside the viewport.

## Pass-2 Scope Guardrail
Pick the **top 2–4 highest-impact visual or feel defects**, fix them cleanly without rewriting
working Pass-1 gameplay logic, re-run `sdc verify <project_dir>`, then proceed to `sdc export`.
