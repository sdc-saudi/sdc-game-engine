# SDC Game Engine — Machine-Readable Contracts (`v1`)

This document specifies the canonical data and interoperability contracts across the
pure-Rust asset workers, `sdc_engine` orchestrator, and Godot `4.7.2-stable` runtime.

---

## 1. Coordinate Systems & Units

| Domain | Handedness | Up Axis | Forward Axis | Units |
|---|---|---|---|---|
| `sculta`, `hullyeah`, `bonedry`, `jolteon` (internal) | Right-handed | **`+Z`** | **`+Y`** (SDC standard) | meters (`m`) |
| glTF 2.0 `.glb` interchange | Right-handed | **`+Y`** | **`-Z`** | meters (`m`) |
| Godot `4.7.2-stable` (Jolt Physics 3D) | Right-handed | **`+Y`** | **`-Z`** | meters (`m`) |

Exact orthonormal conversions (`det = +1`, winding preserved):

- **Z-up → glTF Y-up:** \((x, y, z) \mapsto (x, z, -y)\) (`-90°` about `+X`)
  - Quaternion remap: \((q_x, q_y, q_z, q_w) \mapsto (q_x, q_z, -q_y, q_w)\)
- **glTF Y-up → Z-up:** \((x, y, z) \mapsto (x, -z, y)\) (`+90°` about `+X`)
  - Quaternion remap: \((q_x, q_y, q_z, q_w) \mapsto (q_x, -q_z, q_y, q_w)\)

---

## 2. Declarative Asset Bundle (`assets/<asset_id>/`)

```text
assets/<asset_id>/
  PARTS.md            # Human/agent load-path, joint axis & clearance specification
  geometry.sculta     # Watertight parametric low/silhouette geometry (`lo`)
  detail_hi.sculta    # Optional <8 mm bake-only detail (`hi`) for Tier-2 Cycles
  manifest.json       # Required schema: "anymachine.sdc/v1"
```

### `manifest.json` (`anymachine.sdc/v1`)

- **`asset`** (`str`): Unique identifier matching `[a-zA-Z_][a-zA-Z0-9_]*`.
- **`kind`** (`"static" | "articulated"`): Static hard-surface prop vs rigged mechanism.
- **`splice_mode`** (`"flat" | "skeleton"`, default `"skeleton"` for articulated):
  - `"flat"` (Mode A): flat world-space animated link nodes.
  - `"skeleton"` (Mode B): true nested glTF `skins[0]` (`Skeleton3D`) with parent-relative sparse local tracks enabling simultaneous `AnimationTree` blending.
- **`root_link`** (`str`): Fixed/root link name in `geometry.sculta`.
- **`links`** (`list[dict]`): Ordered topological list of links:
  - `name` (`str`): Exact Sculta part identifier (no hyphens).
  - `parent` (`str | null`): Parent link name (`null` for root).
  - `anchor_zup` (`[x, y, z]`): Bind pivot in Sculta Z-up meters.
- **`joints`** (`dict[str, dict]`): Named BoneDry joints (`yaw`, `pitch`, `recoil`, ...):
  - `parent`, `child` (`str`)
  - `type` (`"hinge" | "slider" | "ball" | "fixed"`)
  - `anchor_zup` (`[x, y, z]`)
  - `axis_zup` (`[ax, ay, az]`, unit length)
  - `range` (`[min, max]` — degrees for `hinge`, meters for `slider`)
  - `rest` (`float`, default `0.0`)
- **`pistons`** (`list[dict]`, optional): Coaxial hydraulic actuators (`base`, `target`, `base_anchor_zup`, `target_anchor_zup`, `stroke`, `cylinder_link`, `rod_link`).
- **`params`** (`dict[str, dict]`): AnyMachine normalized `0.0..1.0` controls:
  - `clip` (`str`, convention `<param>_param`)
  - `joint` (`str`, key in `joints`)
  - `from`, `to` (`float`, in joint units)
  - `duration` (`float`, default `1.0` s)
  - `fps` (`int`, default `24`)
  - `interpolation` (`"LINEAR"`)
  - `default` (`float`, in `[0.0, 1.0]`)
  - `bones` (`list[str]`, optional extra coupled bones — exported alongside backward-compatible singular `bone: str` in `extras.anymachine.params[name]`, automatically including any hydraulic piston `cylinder_link`/`rod_link` spanning the joint so `AnyMachineRig`'s `Blend2` bone filter never mutes coupled linkages)
  - `requires` (`dict[str, float]`, optional dependency constraints)
- **`cycles`** (`dict[str, dict]`, optional): Multi-joint cyclic/demo clips (`loop: true` emits `<name>-loop` in GLB so Godot imports `Animation.LOOP_LINEAR`).
- **`conditioning`** (`dict`, optional):
  - `bake_res` (`int`, default `512`, max `1024` on Linux Tier-1 CPU)
  - `explode_ao` (`bool`, default `true` for articulated assets; performs **isolated per-part shared-atlas self-AO compositing**: packs shared UVs, normals, tangents, albedo, roughness, metallic, and `UCX_*` hulls once on the assembled mesh at native `diag`, then re-bakes `--ao-map` per isolated part on its exact packed `TEXCOORD_0` at each part's own tight `diag` so `SdfGrid(48)` and `ray_eps` are never diluted, compositing back into ORM `R` with 4 px gutter dilation while keeping `occlusionTexture.strength = 1.0` and zero cross-part ghosting)
  - `explode_step_m` (`float`, default `10.0`)
  - `max_hulls` (`int`, default `6`, per part)
  - `collision_layer` (`int`, default `1`), `collision_mask` (`int`, default `1`)

---

## 3. Non-Negotiable Pipeline Invariants

1. **Zero GPL coupling:** `sculta` and `blender` run strictly as OS subprocesses. Zero `sculta-*` Cargo deps; zero runtime `bpy` imports inside `src/sdc_engine/`.
2. **Explicit `bonedry --strict`:** Never rely on MCP default (`bonedry` Rust code defaults `strict` to `false`).
3. **Locked un-actuated joints:** Single-parameter clips automatically actuate every non-target joint at `(from=rest, to=rest, ease="linear")` to suppress XPBD off-axis drift (`<= 0.1°` tilt, `<= 2.0 mm` tip tolerance).
4. **Unquantized intermediate GLBs:** `KHR_mesh_quantization` is forbidden on all mid-pipeline files (`POSITION` must be `5126` `FLOAT`).
5. **PNG-only texture guard before `hullyeah`:** Embedded `image/jpeg` and `image/webp` images are auto-transcoded to `image/png` (capped `<= 2048 px`) via `Pillow` before invoking `hullyeah`.
6. **Godot `#115869` collision suffix rule:** `-convcolonly` / `-colonly` suffixes appear **strictly** on glTF `nodes[i].name`; `meshes[m].name` MUST end with a clean identifier (e.g. `*_mesh`).
7. **Silent Godot error trap:** Verification scripts grep stdout+stderr for `^\s*(SCRIPT ERROR|ERROR|SHADER ERROR):` regardless of process exit code.
8. **WebGL2 guard:** Any export targeting WebGL2 enforces `variant/thread_support=false`, `gl_compatibility` renderer, **zero `.cs`/`.csproj` files**, and `index.wasm <= 42.0 MB` uncompressed (logging gzipped size).

---

## 4. `GodotBridge` Control-Plane Contract (Implemented in M4)

All Godot project operations flow through `src/sdc_engine/godot/bridge.py`:

- `GdCliBridge` (primary live bridge): wraps `@spardanviro/gdcli` (`gd`, Apache-2.0) for native `Ctrl+Z` undo, transactional batch rollback, file-guard hooks blocking raw disk edits behind an open editor, and live debugging (`game_input`, `game_breakpoint`, `game_locals`, `game_screenshot`).
- `HeadlessBridge` (mandatory fallback / CI): zero-plugin Godot CLI + LSP (`6005`) / DAP (`6006`) + deterministic Python/GDScript verification scripts.
- `NpMcpBridge` (future reserved slot): `NPGameDev/godot-mcp-server` for parallel multi-worktree agent swarms.
