# Hero Defense Turret (`hero_turret`) — Mechanical Breakdown

- **Conventions:** Right-handed Z-up meters (`+Y` forward → `-Z` forward in Godot 4.7.2). Ground at `z = 0.000 m`.
- **Mode:** Articulated hierarchical `Skeleton3D` (Mode B) with 3 independent `0..1` linear parameters (`yaw_param`, `pitch_param`, `recoil_param`) designed for simultaneous `AnimationTree` blending.

## Load Path & Clearances (Non-Clipping by Construction)

| Link | Parent | Joint Type | Anchor (Z-up, m) | Axis (Z-up) | Range | Guaranteed Rest Clearance |
|---|---|---|---|---|---|---|
| `base` | `null` | root (fixed) | `(0.0, 0.0, 0.0)` | — | — | Bolted plate `z ∈ [0.000, 0.070]`, collar top `z = 0.236`, yaw pin `r = 0.070`, `z ≤ 0.350` |
| `turret` | `base` | `hinge` (`yaw`) | `(0.0, 0.0, 0.240)` | `(0, 0, 1)` | `[-180°, +180°]` (param `0..120°`) | `4.0 mm` vertical gap above collar (`0.240 - 0.236`), `10.0 mm` radial pin clearance (`0.080 - 0.070`) |
| `arm` | `turret` | `hinge` (`pitch`) | `(0.0, 0.0, 0.500)` | `(1, 0, 0)` | `[0°, 60°]` | `12.0 mm` axial clearance inside ears (`0.140 - 0.128`), `8.0 mm` radial trunnion bore (`0.038 - 0.030`), `25.0 mm` coaxial hub clearance above yaw drum (`0.405 - 0.380`) |
| `barrel` | `arm` | `slider` (`recoil`) | `(0.0, 0.260, 0.500)` | `(0, -1, 0)` | `[0.0, 0.14 m]` | `12.0 mm` radial guide sleeve clearance (`0.052 - 0.040`), `40.0 mm` back-wall margin at full recoil (`0.120 - 0.080`), `20.0 mm` jacket-to-breech margin at full recoil (`0.460 - 0.440`) |
