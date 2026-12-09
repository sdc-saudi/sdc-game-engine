---
name: sdc-cad-sculta
description: >
  Parametric hard-surface 3D B-rep/CSG modeling using Sculta 0.4.6 (`Sculta-Pipe` `.sculta` files)
  inside SDC Game Engine. Use when authoring `geometry.sculta`, `detail_hi.sculta`, `PARTS.md`,
  unified silhouettes, booleans, bevels, bores, coaxial joints, pivots, quad renders, or SVG
  blueprints. Do NOT use for UV map baking, rigging, keyframe animation, or Godot scene scripting.
license: MIT
compatibility: Requires `sculta` in ~/.sdc/bin/ via `sdc setup` (GPL-3.0-or-later, subprocess-only).
---

# Sculta Parametric CAD (`sdc-cad-sculta`)

## License Isolation Rule (Non-Negotiable)
`sculta` is **`GPL-3.0-or-later`** with no dual license. Invoke it strictly via `sdc` / subprocess
CLI (`workers/sculta.py`). Never link `sculta-*` crates or copy GPL example code into MIT-licensed
code. Generated `.glb`/`.png`/`.svg` outputs are yours.

## Universal 4-Step Hard-Surface Method
Avoid assembling focal assets from disconnected, unblended stacked slabs. Build every rigid link
from primary form down to surface accent using verified `sculta 0.4.6` ops (`sculta spec`):

1. **Unified Primary Silhouette:** Start from a single continuous volume shaped to the link's true
   outline — `extrude2d(outer, z0, z1, holes=...)`, `loft([(z, pts), ...])`,
   `revolve([(r, z), ...])`, `sweep(profile2d, bezier/nurbs)`, `tube(path, r=...)`, or overlapped
   `add()` union — rather than floating stacked boxes.
2. **Functional Boolean Carvings:** Carve purposeful negative space (openings, recesses, housings,
   vents, mounting bores) using `cut()`, `inset(faces, amt, depth=...)`, and `shell(t)`. Extend
   cutters slightly past target faces (`2–10 mm`) to eliminate coplanar boolean artifacts.
3. **Bevel / Chamfer Hierarchy:** Break razor edges in scale order via `bevel(edges, w, segs=...)`
   (`vertical`, `top_rim`, `bottom_rim`, `outer_rim`, `sharp`, `all`): broad chamfers on the
   primary envelope, medium bevels on sub-housings, tighter highlight catches on secondary trim.
4. **Secondary Detail & Material Contrast:** Attach clean mechanical/architectural accents and
   assign purposeful PBR separation via `mat(name, color=..., metallic=..., roughness=..., emissive=...)`.
   Reserve `emissive=(r,g,b)` for intentional light-bearing elements (note: `hullyeah` bakes one
   shared `asset_baked_pbr` atlas without `emissiveTexture`, so enable `emission_enabled` in Godot
   on separate lens meshes or material overrides for runtime glow).

## Role-Based Detail Budgets (Genre-Agnostic)
- **Hero / Focal Assets:** Shaped primary silhouette (`extrude2d`/`loft`/`revolve`/`sweep`),
  recessed functional cavities, multi-tier bevels, `3+` distinct material zones; `1024²` Tier-1 or
  `2048²/4096²` Tier-2 `--tier hero` bake.
- **Midground / Interactive Props:** Clean primary volume, `1–2` carved features, rim bevels,
  clear value/color separation from surroundings (`512²–1024²` Tier-1).
- **Background / Kit Dressing:** Bold, readable outer silhouette, minimal boolean count, tight
  triangle footprint (`256²–512²` Tier-1).

## Coordinate Frame & Naming Conventions
- **Internal frame:** Right-handed **Z-up**, **meters** (`--unit m`).
- **Forward axis:** Author assets facing **`+Y`** in Sculta so orthonormal glTF conversion
  `(x, y, z) -> (x, z, -y)` naturally points **`-Z` forward, `+Y` up** in Godot `4.7.2`.
- **Ground:** Rest bottom plate cleanly at `z = 0.0` (`z0=0`).
- **Identifiers:** Match `[A-Za-z_][A-Za-z0-9_]*` strictly — **NO hyphens** (`wall-colonly` parses
  as subtraction). Godot `-convcolonly` suffixes are applied post-export by `glb/splice.py`.

## Non-Clipping-by-Construction Rules
1. Overlap boolean `add()` joins by a few millimeters to avoid coplanar face seams.
2. Separate moving links with explicit positive clearances (`>= 2.0 mm` vertical/axial/radial on
   small mounts; `>= 4.0–12.0 mm` on meter-scale assemblies) and coaxial hubs so links never
   intersect across their motion range.
3. For sliders/telescoping elements inside sleeves, leave radial sleeve clearance (`>= 5–12 mm`)
   plus full-stroke back-wall and collar margins.
4. Keep `< 8 mm` micro-fasteners/rivets/seams in optional `detail_hi.sculta` for Tier-2 Cycles
   high-to-low normal baking.
5. `sculta` defaults to **smooth `35.0°` area-weighted normals** (use `flat()` or `--smooth 0` for
   crisp faceted solids) and exports `COLOR_0` vertex colors (`vcolor`/`bake_color`).

## Verified Execution & Silhouette Check
- Build CAD via `sdc build <asset> --goals cad` (or MCP `achieve` with `{"asset": "<id>", "goals": ["cad"]}`).
- Every part must pass `--strict --critique --profile mechanical`:
  `watertight == true`, `NM == 0`, `B == 0`, and `0` `INTERSECTING` contact pairs.
- Inspect `01_sculta_quad.png` and `01_blueprint.svg` in `artifacts/<asset>/current/` before
  rigging: verify front, side, top, and 3/4 views read as one cohesive silhouette without
  unintentional floating seams or raw unchamfered slab stacks.
