---
name: sdc-rig-bonedry
description: >
  Headless mechanical rigging, kinematics, hydraulic pistons, GVB auto-skinning, swept CCD
  collision linting, and linear 0..1 glTF animation baking via BoneDry 0.2.0 (MIT/Apache-2.0).
  Use when authoring `joints`, `pistons`, `params`, `cycles`, `contact_exclude`, or `.bd` scripts,
  or debugging XPBD off-axis drift. Do NOT use for UV baking, shader authoring, or Godot UI.
license: MIT
compatibility: Requires `bonedry` (0.2.0) in ~/.sdc/bin/ (`sdc setup`).
---

# BoneDry Rigging & Motion (`sdc-rig-bonedry`)

## Non-Negotiable Hardening Rules
1. **Always Force `--strict` Explicitly:** Upstream `bonedry-cli/src/mcp.rs:77` defaults `strict`
   to **`false`** despite its JSON schema claiming `true`. `workers/bonedry.py` ALWAYS passes
   `--strict` on CLI calls.
2. **Lock Every Un-Actuated Joint in Single-Param Clips:** Leaving a child hinge un-actuated during
   a parent sweep causes XPBD off-axis tilt (~`0.93°` / `+3.6 mm`, breaking AnyMachine's `2.0 mm`
   gate). Always emit `actuate("<joint>", from=rest, to=rest, ease="linear")` for every non-driven
   hinge/slider (`generate_param_bd` and `enforce_locked_joints` handle this automatically).
3. **Standalone `--in` Header:** Always begin `.bd` scripts with `assembly = load("-")`.
4. **Concentric Pin/Bore Pairs:** Declare adjacent coaxial pairs (e.g. `["arm", "barrel"]`) in
   manifest `contact_exclude` when convex hulls bridge across a hollow sleeve opening during swept
   CCD (`lint(swept_collision=true)`).

## Joint-Type Drift Gates (Empirical)
- Driven hinge off-axis tilt: `<= 0.15°`
- Locked hinge drift: `<= 0.25°` (rejects unlocked `~0.93°+` hinges)
- Locked slider translation drift: `<= 0.50 mm`
- Locked slider passive angular compliance: `<= 1.25°` (heavy cantilevered sliders flex `0.2°–0.6°`
  under fast `120°/s` yaw; Mode B sparse pruning strips it to `0.0000°` exact).

## Known Upstream Limits (Avoid Surprises)
- BoneDry `.glb` exports strip **all UVs, textures, `COLOR_0`, `TANGENT`, and LODs**, and write a
  **flat** node hierarchy — always splice clips onto Hullyeah's visual GLB via `glb/splice.py`.
- BoneDry `.godot.glb` does **NOT** append `-loop`; `workers/bonedry.py` / `splice.py` emit
  `<cycle>-loop` so Godot `4.7.2` sets `Animation.LOOP_LINEAR`.
- `wheel` joints are 2D-only (use continuous `hinge` in 3D). `look_at` is hardcoded to
  `spine/chest/head` (use `piston()` for coaxial hydraulic aim or Godot `LookAtModifier3D`).
- XPBD cloth glTF export caps at **`8` morph targets**, and 3D facial blendshapes are placeholder
  uniform-translation stubs.
