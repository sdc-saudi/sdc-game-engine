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
- **`pistons`** (`list[dict]`, optional): Coaxial hydraulic actuators (`base`, `target`, `base_anchor_zup`, `target_anchor_zup`, `stroke`, `cylinder_link`, `rod_link`). When custom Sculta `cylinder_link`/`rod_link` parts are supplied, `workers/bonedry.py` anchors them with `fixed` joints during XPBD (avoiding upstream `bonedry` CLI's untextured synthetic cylinder spawner) and `glb/splice.py` writes exact twist-free analytical dual-aim tracks enforcing `[stroke[0], stroke[1]]` (`±0.5 mm`).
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
3. **Locked un-actuated joints & per-joint drift gates:** Single-parameter clips automatically actuate every non-target `hinge`/`slider` joint at `(from=rest, to=rest, ease="linear")` and enforce split drift limits in `glb/splice.py`: driven hinge off-axis tilt `<= 0.15°`, locked `hinge` drift `<= 0.25°`, locked `slider` translation drift `<= 0.50 mm`, and locked `slider` passive XPBD angular compliance `<= 1.25°` (pruned to `0.0°` in Mode B sparse single-param tracks via `param_bones()`), holding overall simultaneous FK error well within `<= 2.0 mm`. Custom Sculta hydraulic piston `cylinder_link`/`rod_link` parts are solved analytically via twist-free dual-aim tracking with strict `[stroke_min, stroke_max]` bounds (`±0.5 mm` tolerance).
4. **Unquantized intermediate GLBs:** `KHR_mesh_quantization` is forbidden on all mid-pipeline files (`POSITION` must be `5126` `FLOAT`).
5. **PNG-only texture guard before `hullyeah`:** Embedded `image/jpeg` and `image/webp` images are auto-transcoded to `image/png` (capped `<= 2048 px`) via `Pillow` before invoking `hullyeah`.
6. **Godot `#115869` collision suffix rule:** `-convcolonly` / `-colonly` suffixes appear **strictly** on glTF `nodes[i].name`; `meshes[m].name` MUST end with a clean identifier (e.g. `*_mesh`).
7. **Silent Godot error trap:** Verification scripts grep stdout+stderr for `^\s*(SCRIPT ERROR|ERROR|SHADER ERROR):` regardless of process exit code.
8. **WebGL2 guard:** Any export targeting WebGL2 enforces **zero `.cs`/`.csproj` files** and **`index.wasm <= 42.0 MB` uncompressed** (logging gzipped size), targets the `gl_compatibility` renderer override, and emits an **advisory warning** if `variant/thread_support=true` (recommended `false` unless serving `COOP`/`COEP` headers; upgradeable to a hard block via `strict_web_threads=True` in `exporter.py`).

---

## 4. Single-Entrypoint CLI (`sdc`) & Stdio MCP (`sdc-mcp`) Contract

### CLI Subcommands (`uv run sdc <command>` or global `sdc <command>`)
- `doctor [--json]` — probes required & optional binaries (with source tags: `env`/`project`/`user`/`path`), install mode (`editable_repo` vs `installed_package`), OS target triple, Pillow, display status, OS-specific Godot export templates, and (inside dev checkouts) pinned `repos/` SHAs.
- `setup [--bin-dir DIR] [--workers ...] [--sculta-mode native|wasm|source|skip] [--from-source] [--local-bin-dir DIR] [--release-repo OWNER/REPO] [--release-tag TAG] [--with-gdcli] [--with-godot-templates] [--allow-unverified] [--force] [--dry-run] [--json]` — cross-platform stdlib installer fetching pinned prebuilt workers (`hullyeah`, `bonedry`, `jolteon`) and separately packaged `GPL-3.0-or-later` `sculta` (or npm `sculta-3d` WASM shim) into `~/.sdc/bin` (`SDC_HOME/bin`) with strict SHA-256 verification and zip-slip checks.
- `init <project_dir> [--name NAME] [--skills-mode auto|symlink|junction|copy|none] [--no-starter-asset] [--no-mcp-config] [--with-gdcli] [--force] [--json]` — scaffolds a standalone Godot `4.7.2-stable` project (Jolt 3D, `Forward Plus` + Web `gl_compatibility`, multi-OS `export_presets.cfg`, `sdc_weathering.gdshader`, `starter_beacon`), installs 23 bundled skills into `.agents/skills` & `.claude/skills` via Windows-safe fallback (`symlink` → NTFS `junction` → `copy`), and emits ready-to-use `.mcp.json` + `opencode.json`.
- `build <asset> [--goals ...] [--tier fast|hero|--cycles] [--mode flat|skeleton] [--bake-res N] [--hero-res N] [--hero-downsample N] [--hero-spp N] [--plan-only] [--refresh] [--expected-revision N] [--out-glb PATH] [--json]` — backward-chaining SHA-256 cached DAG builder with atomic revision staging (`artifacts/<asset>/r<N>/`), Windows-safe atomic `current.json` pointer (+ best-effort `current` symlink), and `failed/r<N>_<ts>/error.json` preservation.
- `inspect <asset> [--revision N] [--history] [--json]` — prints committed `receipt.json`, history, and failed attempts.
- `rollback <asset> [--to N] [--json]` — atomically switches `current.json` (and best-effort `current -> r<K>` symlink) and updates `state.json`.
- `clean <asset> [--keep-revisions N] [--failed-only] [--apply] [--json]` — soft-prunes old revisions / failed attempts to `artifacts/_trash/` (defaults to dry-run).
- `verify <project_dir> [--static-only] [--skip-import] [--skip-gdlint] [--no-tests] [--smoke-scene res://...] [--capture-script res://...] [--require-uids] [--json]` — multi-stage deterministic Godot 4 verification gate.
- `export <project_dir> <preset> <out> [--mode release|debug|pack] [--smoke-pack] [--max-wasm-mb 42.0] [--json]` — Godot 4 exporter enforcing the WebGL2 C# prohibition and `index.wasm <= 42.0 MB` uncompressed (+ gzipped log), with a `variant/thread_support=false` advisory warning (hard-fail option via `strict_web_threads=True`).
- `bridge <status|install|probe-lsp> [project_dir] [--prefer auto|gdcli|headless] [--json]` — dual-mode control-plane diagnostics, `addons/gdcli` installation, and headless LSP (`6005`) / DAP (`6006`) probe.
- `mcp [--artifacts-dir DIR]` — runs the newline-delimited JSON-RPC 2.0 stdio MCP server (same entrypoint as `sdc-mcp`).

### Stdio MCP Tools (`sdc-mcp`) — Exact 3 Tools
1. **`achieve`** — primary DAG planner tool (`asset*`, `goals?`, `tier?`, `mode?`, `bake_res?`, `ao_mode?`, `explode_ao?`, `max_hulls?`, `hero_res?`, `hero_downsample?`, `hero_spp?`, `hero_isolate_ao?`, `preview_res?`, `preview_sheet?`, `plan_only?`, `refresh?`, `expected_revision?`, `out_glb?`, `overrides?: {geometry_code?, detail_hi_code?, manifest_patch?}`).
2. **`inspect`** — inspects a committed asset receipt (`asset`, `revision?`, `history?`), returns pipeline metadata (`catalog: true`), or returns toolchain health (`doctor: true`).
3. **`rollback`** — atomically reverts an asset's active revision pointer (`asset*`, `to_revision?`).

---

## 5. `GodotBridge` Control-Plane Contract

All Godot project operations flow through `src/sdc_engine/godot/bridge.py` (`GodotBridge` ABC: `health`, `is_editor_connected`, `import_assets`, `run_command`, `run_batch`, `run_script`, `capture_screenshot`, `assert_safe_for_disk_write`):

- **`GdCliBridge`** (primary live bridge): wraps pinned `@spardanviro/gdcli` (`gd 0.4.2`, Apache-2.0) for native `Ctrl+Z` undo, transactional `batch` rollback, file-guard hooks blocking raw disk edits to `.tscn`/`.tres`/`project.godot`/`.cfg` behind an open editor, `@tool` Allow gate, and live runtime debugging (`game_input`, `game_breakpoint`, `game_locals`, `game_screenshot`).
- **`HeadlessBridge`** (mandatory fallback / CI): zero-plugin Godot CLI + official headless LSP (`6005`) / DAP (`6006`) + deterministic verification scripts (`check_project.py`, `check_scripts_compile.gd`, `compile_shaders.gd`).
- **`NpMcpBridge`** (future reserved slot): adapter placeholder for `NPGameDev/godot-mcp-server` when scaling to parallel multi-worktree agent swarms.
