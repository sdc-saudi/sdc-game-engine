---
name: sdc-cad-sculta
description: >
  Parametric hard-surface 3D B-rep/CSG modeling using Sculta 0.4.6 (`Sculta-Pipe` `.sculta` files)
  inside SDC Game Engine. Use when authoring `geometry.sculta`, `detail_hi.sculta`, `PARTS.md`,
  booleans, bevels, bores, non-clipping coaxial joints, pivots, quad renders, or SVG blueprints.
  Do NOT use for UV map baking, rigging, keyframe animation, or Godot scene scripting.
license: MIT
compatibility: Requires `tools/bin/sculta` (GPL-3.0-or-later, invoked strictly out-of-process).
---

# Sculta Parametric CAD (`sdc-cad-sculta`)

## License Isolation Rule (Non-Negotiable)
`sculta` is **`GPL-3.0-or-later`** with no dual license. Invoke it strictly via `sdc` / subprocess
CLI (`src/sdc_engine/workers/sculta.py`). Never link `sculta-*` crates or copy code from
`repos/sculta/examples/` into MIT-licensed code. Generated `.glb`/`.png`/`.svg` outputs are yours.

## Coordinate Frame & Naming Conventions
- **Internal frame:** Right-handed **Z-up**, **meters** (`--unit m`).
- **Forward axis:** Author assets facing **`+Y`** in Sculta so orthonormal glTF conversion
  `(x, y, z) -> (x, z, -y)` naturally points **`-Z` forward, `+Y` up** in Godot `4.7.2`.
- **Ground:** Rest bottom plate cleanly at `z = 0.0` (`z0=0`).
- **Identifiers:** Match `[A-Za-z_][A-Za-z0-9_]*` strictly — **NO hyphens** (`wall-colonly` is a
  syntax error parsed as subtraction). Godot `-convcolonly` suffixes are applied post-export by
  `glb/splice.py`.

## Non-Clipping-by-Construction Rules
1. Overlap boolean `add()` joins by a few millimeters to avoid coplanar face artifacts.
2. Separate moving links with explicit positive clearances (`>= 2.0 mm` vertical/axial/radial on
   small mounts; `>= 4.0–12.0 mm` on meter-scale turrets/mechs) and coaxial barrel hubs so links
   cannot intersect at any rotation angle.
3. For sliders/barrels inside sleeves, leave radial sleeve clearance (`>= 5–12 mm`) and full-stroke
   back-wall + collar margins.
4. Separate `< 8 mm` rivets/bolts/weld beads into optional `detail_hi.sculta` for Tier-2 Cycles
   high-to-low normal baking.
5. `sculta` defaults to **smooth `35.0°` area-weighted normals** (use `flat()` or `--smooth 0` for
   faceted solids) and ships `COLOR_0` vertex colors (`vcolor`/`bake_color`).

## Verified Execution & Gate
- Build CAD only via `uv run sdc build <asset> --goals cad` (or MCP `achieve` with
  `{"asset": "<id>", "goals": ["cad"]}`).
- Every part must pass `--strict --critique --profile mechanical`:
  `watertight == true`, `NM == 0`, `B == 0`, and `0` `INTERSECTING` contact pairs.
- Inspect `01_sculta_quad.png` and `01_blueprint.svg` inside `artifacts/<asset>/current/`.
