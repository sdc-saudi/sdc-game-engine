# Hero Defense Turret (`hero_turret`) — Mechanical Breakdown

- **Conventions:** Right-handed Z-up meters (`+Y` forward → `-Z` forward in Godot 4.7.2). Ground at `z = 0.000 m`.
- **Mode:** Articulated hierarchical `Skeleton3D` (Mode B, 8 links) with 3 independent `0..1` linear parameters (`yaw_param`, `pitch_param`, `recoil_param`) + twin coaxial hydraulic elevation actuators (`hyd_left`, `hyd_right`) automatically coupled into `pitch_param`'s `bones[]` `Blend2` filter.

## Load Path & Clearances (Non-Clipping by Construction)

| Link | Parent | Joint / Actuator | Anchor (Z-up, m) | Axis (Z-up) | Range | Guaranteed Clearances |
|---|---|---|---|---|---|---|
| `base` | `null` | root (fixed) | `(0.0, 0.0, 0.0)` | — | — | Gusseted octagonal plate `z ∈ [0.000, 0.075]`, collar top `z = 0.236`, yaw pin `r = 0.070`, `z ≤ 0.350` |
| `turret` | `base` | `hinge` (`yaw`) | `(0.0, 0.0, 0.240)` | `(0, 0, 1)` | `[-180°, +180°]` (param `0..120°`) | `4.0 mm` vertical gap above collar, `10.0 mm` radial pin clearance (`0.080 - 0.070`), stepped core `r = 0.205` exposing flank mounting plane at `|x| = 0.246` |
| `arm` | `turret` | `hinge` (`pitch`) | `(0.0, 0.0, 0.500)` | `(1, 0, 0)` | `[0°, 60°]` | `12.0 mm` axial ear clearance (`0.140 - 0.128`), `8.0 mm` radial trunnion bore (`0.038 - 0.030`), `25.0 mm` hub clearance above drum |
| `barrel` | `arm` | `slider` (`recoil`) | `(0.0, 0.260, 0.500)` | `(0, -1, 0)` | `[0.0, 0.14 m]` | `12.0 mm` radial guide sleeve clearance (`0.052 - 0.040`), `40.0 mm` back-wall margin at full recoil |
| `pist_cyl_l/r` | `turret` | `piston` (`hyd_left/right`) | `(±0.246, 0.040, 0.310)` | dual-aim `36.87°→75.74°` | stroke `[0.300, 0.441 m]` | Disjoint X-slab (`|x| ∈ [0.221, 0.271]`), `4.0 mm` clevis pin radial bore (`0.014 - 0.010`), hollow interior bore `r = 0.0155` (`L_cyl = 250 mm`) |
| `pist_rod_l/r` | `arm` | `piston` (`hyd_left/right`) | `(±0.246, 0.280, 0.490)` | coaxial dual-aim | `141.1 mm` stroke | `4.5 mm` radial bore clearance (`0.0155 - 0.011`), `20.0 mm` rest bottom gap (`48 - 28 mm`), `60.9 mm` overlap retained at full `60°` pitch; isolated-part AO removes barrel shadow from exposed chrome rod |
