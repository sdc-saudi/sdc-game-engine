# SDC Game Engine — Phase 1 Production Implementation Plan

> **Baseline:** `2026-12-08` · **Godot:** `4.7.2-stable` (with `4.8 RC2` forward gates) · **License:** `MIT` (clean-room; `sculta` `GPL-3.0-or-later` and opt-in `blender` strictly subprocess-isolated)  
> **Project Root:** `/home/zerox/Dev/hq/projects/SDC Game Engine` (branch `main`, current HEAD `81077b8`)  
> **Prior Research:** [PIPELINE_ARCHITECTURE_RESEARCH.md](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/docs/PIPELINE_ARCHITECTURE_RESEARCH.md)

---

## Goal & Architectural Pillars

Build **SDC Game Engine** as a production-grade, modular, MIT-licensed 3D asset and game pipeline with a verified playable vertical slice — **not** a throwaway demo.

1. **Hybrid Tiered Baking (Option C):**
   - **Tier-1 (`--tier fast`, default, sub-second):** `sculta` → `hullyeah` (exploded-assembly bake keeping valid self-AO!) → `bonedry` → `sdc_splice` → `jolteon`, paired with a reusable Godot 4 **triplanar weathering `ShaderMaterial`** *(Godot Vulkan `SubViewport` UV baker deferred to Phase 2 per approval adjustment #1)*.
   - **Tier-2 (`--tier hero` / `--cycles`, opt-in):** Stateless headless **Blender `5.3.0` Cycles** baker consuming Sculta's exact `lo.glb` + `hi.glb` for `4096²` (`4096→2048` supersampled normal-renormalized) procedural wear (`inside=True` convex edge chipping, `inside=False` crevice rust, `ShaderNodeBevel`).
2. **Clean-Room Single-Entrypoint Orchestrator (`sdc` CLI + `sdc-mcp` stdio MCP):**
   - Written **clean-room under `MIT`** (zero code copied from `GPL-3.0-or-later` `sculta/examples/`!).
   - Backward-chaining DAG planner with **SHA-256 content-addressed caching**, **atomic revision rollback** (`r1`, `r2`, ...), and **inspectable intermediate artifacts & JSON receipts** for every stage.
   - Single `achieve` MCP tool (plus optional `inspect_receipt` / `catalog`) keeping agent context overhead minimal.
3. **Dual-Mode Godot Control Plane (Abstracted `GodotBridge`):**
   - **Primary live bridge:** [`spardanviro/GodotCli`](https://github.com/spardanviro/GodotCli) (`@spardanviro/gdcli`, `Apache-2.0`, Godot `4.3–4.7`) — loopback HMAC `addons/gdcli`, 72 undo-safe commands on native `Ctrl+Z`, transactional batch rollback, file-guard hooks blocking raw disk edits behind an open editor, `@tool`/addon/C#/`eval` Allow dialog, and live runtime debugging (`game_input`, `game_breakpoint`, `game_locals`, `game_screenshot`).
   - **Mandatory headless / CI fallback:** Zero-plugin Godot CLI + built-in LSP (`6005`) / DAP (`6006`) + deterministic Python/GDScript verification suite.
   - **Swappable adapter interface:** `GodotBridge` protocol (`GdCliBridge`, `HeadlessBridge`, reserved `NpMcpBridge` slot for `NPGameDev/godot-mcp-server` multi-worktree swarms).
4. **GDScript-First + Gated C# Support:**
   - Default to strict statically typed **GDScript 2.0** (warnings escalated for variant inference & unsafe calls) and **hard-block `.cs`/`.csproj`** when targeting WebGL2/HTML5.
   - Wire `godot-csharp` sub-skill + conditional `dotnet build` gate (checking `.NET 8/9` for `4.7.x` and `.NET 10.0` for `4.8+`; local `dotnet` is currently absent and treated cleanly as gated/skipped when no `.csproj` exists).
5. **Playable Vertical Slice (`games/arena_slice/`):**
   - Tight playable 3D arena combining a **static hard-surface kit** (5 modular Sculta → Hullyeah props) with an **upgraded 3-DoF articulated hero defense turret** (`base` → `turret` yaw → `arm` pitch → `barrel` recoil slide + twin coaxial hydraulic pistons), imported as a **true hierarchical `Skeleton3D`** with **simultaneous `AnimationTree` (`BlendTree`) blending**, **Jolt Physics 3D moving `AnimatableBody3D` convex colliders**, playable aiming/firing/target-destruction loop, HUD, automated tests, visual proof captures, and **Linux Desktop + WebGL2** export smoke checks.

> [!IMPORTANT]
> **Critical License Safeguard (Discovered During Planning):**  
> Because `repos/sculta` is strictly `GPL-3.0-or-later`, we will **NOT** copy any file from `sculta/examples/goal-planner/` or `sculta/examples/rigid-stack/` into `src/sdc_engine/`. All orchestrator, MCP gateway, and GLB splicing code will be written clean-room under `MIT`, invoking `sculta` and `blender` strictly as external OS subprocesses. An automated license-boundary test enforces this on every commit.

---

## System Architecture

```mermaid
flowchart TD
    User["Developer or AI Agent"] --> CLI["sdc CLI / sdc-mcp stdio MCP (MIT)"]
    User --> Skills["skills/ Master Router + 21 Sub-Skills"]

    subgraph Orch["Clean-Room DAG Orchestrator (src/sdc_engine)"]
        Cache["SHA-256 Cache + Atomic Revisions (rN)"]
        Ingest["IngestAdapter (JPEG/WebP -> PNG Guard)"]
        Guard["Hardening Validators (strict, lock-joints, no-quant, #115869)"]
    end

    CLI --> Orch

    subgraph Sub["Out-of-Process Engine Workers"]
        SC["sculta 0.4.6 (GPLv3 subprocess)"]
        HY["hullyeah 0.4.0 (MIT/Apache)"]
        BD["bonedry 0.2.0 (MIT, --strict forced)"]
        JL["jolteon 0.1.0 (MIT, OpenPBR AgX)"]
        BL["blender 5.3.0 Cycles (GPLv3, --tier hero opt-in)"]
    end

    Orch --> SC
    Orch --> Ingest --> HY
    SC -->|"lo.glb / hi.glb"| HY
    SC -.->|"--tier hero lo+hi"| BL
    HY -->|"unquantized visual.glb"| BD
    HY --> JL

    subgraph Splice["GLB Contract Splicer (sdc_splice.py, MIT)"]
        ModeA["Mode A: Flat Baked Rigid GLB"]
        ModeB["Mode B: Hierarchical Skeleton3D + Sparse Local Tracks"]
    end

    HY --> Splice
    BD --> Splice
    BL -.->|"4096->2048 ORM/Normal PNGs"| Splice

    subgraph Bridge["Abstracted GodotBridge Control Plane"]
        GDCLI["GdCliBridge (@spardanviro/gdcli, Apache-2.0)"]
        HL["HeadlessBridge (CLI + LSP 6005 / DAP 6006)"]
        NP["NpMcpBridge (Future Multi-Worktree Slot)"]
    end

    Splice -->|"asset.glb + extras.anymachine"| Bridge

    subgraph Slice["Godot 4.7.2-stable (Jolt Physics 3D)"]
        Imp["EditorScenePostImport (AnimatableBody3D + layers)"]
        RT["Skeleton3D + AnimationTree + AnyMachineRig.gd"]
        Shd["Triplanar Weathering Shader + Optional SubViewport Baker"]
        Ver["8-Gate Verification + Export (Linux + WebGL2)"]
    end

    Bridge --> Imp --> RT --> Ver
    Shd --> RT
```

---

## Target Repository Layout

```text
projects/SDC Game Engine/
├── LICENSE                         # MIT License (SDC Game Engine)
├── NOTICE                          # Third-party attributions (Apache-2.0 gdcli & skills, MIT companions)
├── README.md                       # Quickstart, CLI docs, architecture links
├── pyproject.toml                  # Python >=3.12, uv-managed; core uses stdlib + Pillow; dev: pytest, ruff
├── toolchain.lock.json             # Pinned upstream SHAs (sculta, hullyeah, bonedry, jolteon, gdcli, skills)
├── .gitignore                      # Ignores repos/, tools/, artifacts/, **/.godot/, **/override.cfg, exports/
├── docs/
│   ├── PIPELINE_ARCHITECTURE_RESEARCH.md
│   ├── PHASE_1_PLAN.md             # Canonical copy of approved plan
│   └── CONTRACTS.md                # Asset bundle, manifest v1, GLB, and GodotBridge schemas
├── scripts/
│   ├── setup_toolchain.sh          # Idempotent fetch/pin/build for 4 Rust engines (-j 4) + gdcli check
│   └── check_license_boundary.py   # Automated GPL isolation & NOTICE compliance test
├── src/sdc_engine/                 # Clean-room MIT Python package
│   ├── __init__.py
│   ├── cli.py                      # Single entrypoint: `sdc build|verify|export|bridge|doctor|mcp|clean`
│   ├── config.py                   # Tool discovery (tools/bin, GODOT_BIN, BLENDER_BIN), lock validation
│   ├── schema.py                   # Dataclasses/validators for manifest.json (anymachine.sdc/v1) & receipts
│   ├── planner.py                  # Content-addressed SHA-256 DAG executor with atomic rN staging/rollback
│   ├── mcp_server.py               # Stdio JSON-RPC 2.0 MCP server (`achieve`, `inspect`, `catalog`)
│   ├── ingest/
│   │   ├── __init__.py
│   │   ├── base.py                 # IngestAdapter protocol (Phase 2 hook for Meshy/Tripo GenAI GLBs)
│   │   └── texture_guard.py        # Embedded JPEG/WebP -> PNG GLB rewriter + <=2048 cap (Pillow)
│   ├── workers/
│   │   ├── sculta.py               # Subprocess wrapper (eval, lint, quad PNG, SVG, exploded generator)
│   │   ├── hullyeah.py             # Subprocess wrapper (unquantized guard, explode/restore AO, hulls, LOD)
│   │   ├── bonedry.py              # Subprocess wrapper (forces --strict, validates locked sibling joints)
│   │   ├── jolteon.py              # Subprocess wrapper (fast/pt AgX 4view/turn6 + 9-invariant oracle)
│   │   └── blender_cycles.py       # Opt-in Tier-2 (--tier hero) subprocess runner + embedded bake script
│   ├── glb/
│   │   ├── io.py                   # Binary glTF 2.0 reader/writer, accessor pack/unpack, NaN/quant checks
│   │   ├── math3d.py               # Pure-Python quat/mat4/Z-up<->Y-up orthonormal conversion
│   │   ├── splice.py               # Mode A (flat) + Mode B (hierarchical Skeleton3D + sparse tracks)
│   │   └── verify.py               # Post-splice structural audit (#115869, maps, hulls, motion error)
│   ├── godot/
│   │   ├── bridge.py               # GodotBridge ABC (scene/node/verify/play/debug/export contracts)
│   │   ├── bridge_gdcli.py         # spardanviro/GodotCli (`gd`) adapter + file-guard detection
│   │   ├── bridge_headless.py      # Zero-plugin headless CLI + LSP (6005) / DAP (6006) fallback
│   │   ├── check_project.py        # Static .tscn/.tres/res:///.uid/format=3/4.8-gate validator
│   │   ├── verify_runner.py        # Orchestrates 8-gate CI + log grep + GUT/SceneTree + visual capture
│   │   └── exporter.py             # Linux + WebGL2 exporter (C# web guard, template check, .pck test)
│   └── godot_scripts/              # Reusable headless SceneTree GDScripts deployed/run on projects
│       ├── check_scripts_compile.gd
│       ├── compile_shaders.gd
│       ├── post_import_anymachine.gd
│       └── bake_uv_subviewport.gd  # Optional Godot Vulkan SubViewport UV texture baker (up to 4096^2)
├── assets/                         # Source declarative asset bundles (anymachine.sdc/v1)
│   ├── hero_turret/                # 3-DoF articulated defense turret + twin hydraulic pistons
│   │   ├── PARTS.md
│   │   ├── geometry.sculta         # lo silhouette + clean coaxial/axial-slab clearances
│   │   ├── detail_hi.sculta        # Optional <8 mm rivets/bolts/weld beads for Tier-2 Cycles demo
│   │   ├── rig_template.bd         # Shared joint definitions (yaw, pitch, recoil, pistons)
│   │   └── manifest.json           # Params (yaw, pitch, recoil), limits, bone tree, cycle clips
│   └── kit_arena/                  # Static hard-surface kit (5 modular props)
│       ├── floor_deck/
│       ├── cover_barricade/
│       ├── perimeter_pylon/
│       ├── floodlight/
│       └── target_crate/
├── games/
│   └── arena_slice/                # Godot 4.7.2-stable playable vertical slice (MIT)
│       ├── project.godot           # 4.7, Jolt Physics, Forward Plus + Web gl_compatibility, strict typing
│       ├── export_presets.cfg      # Linux x86_64 + Web (thread_support=false, no credentials!)
│       ├── addons/gdcli/           # Vendored/linked Apache-2.0 bridge plugin (or managed by setup script)
│       ├── assets/                 # Imported .glb + .import + .uid + shared seamless tile textures
│       ├── shaders/
│       │   └── sdc_weathering.gdshader  # Dual Forward+/WebGL2 triplanar wear + edge/top/cavity breakup
│       ├── scenes/
│       │   ├── main_arena.tscn     # Playable arena assembling kit + hero turret + targets + lighting
│       │   ├── hero_turret.tscn    # New Inherited Scene wrapping hero_turret.glb + AnimationTree
│       │   ├── target_crate.tscn   # RigidBody3D destructible/knockback target using Jolt hulls
│       │   └── hud.tscn            # Crosshair, score, cooldown, yaw/pitch/recoil sliders, controls hint
│       ├── scripts/
│       │   ├── anymachine_rig.gd   # Reusable runtime controller (Skeleton3D + AnimationTree BlendTree)
│       │   ├── turret_player.gd    # Mouse/keyboard aim + fire + camera toggle + recoil impulse
│       │   ├── target_crate.gd     # Hit reaction, impulse knockback, respawn/score signal
│       │   ├── arena_game.gd       # Wave/score loop, reset, pause, debug telemetry hook
│       │   └── hud.gd              # Typed signal-driven HUD binding
│       └── tests/
│           ├── test_arena_slice.gd # SceneTree integration tests (rig math, multi-param blend, Jolt hit)
│           └── capture_arena.gd    # Multi-angle frame_post_draw visual proof script
├── skills/                         # Canonical agentskills.io suite (symlinked to .agents/ & .claude/)
│   ├── sdc-router/SKILL.md         # Master router: fingerprints project.godot + routes 2-3 sub-skills
│   ├── sdc-cad-sculta/SKILL.md
│   ├── sdc-condition-hullyeah/SKILL.md
│   ├── sdc-rig-bonedry/SKILL.md
│   ├── sdc-lookdev-jolteon/SKILL.md
│   ├── sdc-anymachine-bridge/SKILL.md
│   ├── sdc-godot-bridge/SKILL.md   # Dual-mode gdcli + headless LSP/DAP + file-guard workflow
│   └── godot-*/SKILL.md            # 16 domain Godot 4 skills (incl. godot-csharp with 4.7/4.8 gates)
├── .agents/skills -> ../skills     # Cross-agent discovery symlink
├── .claude/skills -> ../skills     # Cross-agent discovery symlink
├── tests/                          # Python pytest/unittest suite (clean-room, fast, deterministic)
│   ├── test_license_boundary.py
│   ├── test_texture_guard.py
│   ├── test_glb_math_and_splice.py
│   ├── test_bonedry_hardening.py
│   ├── test_planner_cache_rollback.py
│   ├── test_check_godot_project.py
│   └── test_bridge_adapters.py
├── prototype/                      # Kept intact as reference until Phase 1 passes; optional archive later
├── repos/                          # [gitignored] pinned shallow clones
├── tools/                          # [gitignored] compiled native binaries + node gdcli install
└── artifacts/                      # [gitignored] inspectable per-asset r1/r2/... intermediate files
```

---

## Core Technical Design Details

### 1. Mode B Hierarchical `Skeleton3D` & Simultaneous `AnimationTree` Math (`glb/splice.py`)

BoneDry exports flat root-child nodes with world-space rigid transforms \(T^W_i(k) = (R^W_i(k), \mathbf{t}^W_i(k))\) acting on rest world-space vertices \(\mathbf{v}\). To import a **real nested `Skeleton3D`** into Godot `4.7.2` where `yaw_param`, `pitch_param`, and `recoil_param` blend **simultaneously**:

1. **Joint rest frame** from `manifest.json` anchor \(\mathbf{p}_i\) (converted Z-up → glTF Y-up):
   - World bind matrix \(B_i = (I, \mathbf{p}_i)\), `inverseBindMatrices[i]` \(= B_i^{-1} = (I, -\mathbf{p}_i)\).
   - Local rest translation under parent \(P(i)\): \(\mathbf{p}_i - \mathbf{p}_{P(i)}\) (`rotation = [0,0,0,1]`).
2. **Exact animated joint world & local transforms:**
   - \(M^W_i(k) = T^W_i(k) B_i = \big(R^W_i(k),\; R^W_i(k)\mathbf{p}_i + \mathbf{t}^W_i(k)\big)\)
   - Vertex identity check: \(M^W_i(k) B_i^{-1} \mathbf{v} = T^W_i(k)\mathbf{v}\) (exact to float32 precision).
   - Parent-relative local track: \(M^L_i(k) = \big(M^W_{P(i)}(k)\big)^{-1} M^W_i(k)\) with quaternion hemisphere sign continuity (`dot(q_prev, q) < 0` → negate).
3. **Rigid skin binding:** Emit `skins[0]` referencing the nested joint tree, merge visual part meshes (or keep per-material primitives) with `JOINTS_0 = (j_i, 0, 0, 0)` (`UNSIGNED_BYTE`) and `WEIGHTS_0 = (1.0, 0, 0, 0)` (`FLOAT`), preserving `TEXCOORD_0`, `NORMAL`, `VEC4 TANGENT`, and embedded PNG PBR maps in **1 draw call**.
4. **Sparse channel pruning for simultaneous blending:** In single-parameter `<param>_param` clips, emit glTF animation channels **only** for joints whose local rotation differs from identity by `> 1e-4 rad` or local translation differs from rest by `> 1e-5 m`. Thus `yaw_param` writes *only* `turret`, `pitch_param` writes *only* `arm` (plus hydraulic cylinders/rods if driven), and `recoil_param` writes *only* `barrel`. Inside Godot `AnimationTree` (`AnimationNodeBlendTree` + bone-filtered `AnimationNodeBlend2` or `AnimationNodeAdd2`), `yaw=u`, `pitch=v`, `recoil=w` **compose cleanly at 60+ FPS with zero axis fight!**
5. **Moving Jolt convex colliders:** Shift each `UCX_<link>_<idx>` hull's vertices by \(-\mathbf{p}_i\) into joint-local space and attach `<link>_col_<idx>-convcolonly` (node name ONLY, mesh name `<link>_col_<idx>_mesh` — dodging Godot `#115869`) as a child of the `<link>` joint node. Godot `4.7.2` wraps it under `BoneAttachment3D`, and `post_import_anymachine.gd` upgrades `StaticBody3D` → `AnimatableBody3D` (`sync_to_physics = false`) with configured collision layer/mask. *(Note: we will verify `BoneAttachment3D` + `-convcolonly` behavior empirically in Godot `4.7.2` on Milestone 2; fallback if Godot strips suffix inside joint subtree is matching clean helper node names in `post_import_anymachine.gd` to synthesize `BoneAttachment3D` → `AnimatableBody3D` → `CollisionShape3D(ConvexPolygonShape3D)` deterministically!)*
6. **Hydraulic Pistons (`hero_turret`):** Support dual options cleanly: baked coaxial piston tracks from BoneDry `piston(...)` *and* live Godot `LookAtModifier3D` attachment hooks verified against stroke bounds.

### 2. Non-Negotiable Hardening Gates (Enforced in Code)

| Hardening Rule | Where Enforced | Failure Behavior |
|---|---|---|
| **Explicit `bonedry --strict`** | `workers/bonedry.py` (always passes `--strict` CLI / `"strict": true` MCP) | Hard-fails stage before splicing; unit-tested against mocked CLI args |
| **Locked un-actuated sibling joints** | `workers/bonedry.py` auto-inspects & injects `actuate(j, from=rest, to=rest, ease="linear")` for all joints in `manifest.json` not driven by the clip, and `glb/verify.py` asserts `<= 2.0 mm` motion deviation & `<= 0.1°` off-axis tilt | Rejects clip and preserves previous good revision `r(N-1)` |
| **`KHR_mesh_quantization` OFF mid-pipeline** | `workers/hullyeah.py` forbids `-Q`/`--quantize` on intermediate outputs + `glb/io.py` asserts `extensionsUsed` excludes `KHR_mesh_quantization` and `POSITION` componentType is `5126` (`FLOAT`) | Hard error at stage boundary |
| **Auto JPEG/WebP → PNG conversion** | `ingest/texture_guard.py` scans any input `.glb` `images[]` before `hullyeah`; transcodes `image/jpeg` / `image/webp` to `image/png` via `Pillow`, updates `bufferViews`, caps `<= 2048 px`, writes audit note in receipt | Always produces PNG-only GLB for `hullyeah` |
| **Godot `#115869` collision suffix isolation** | `glb/splice.py` sets `-convcolonly` strictly on `nodes[i].name` and resets `meshes[m].name` to `*_mesh`; `glb/verify.py` fails if *any* mesh name ends in `-col`/`-colonly`/`-convcol`/`-convcolonly` | Hard error before copying to Godot project |
| **Exploded-assembly AO baking** | `workers/hullyeah.py` translates articulated parts by `z += 10.0 * idx` before `bake_maps()` and restores exact rest vertices after, keeping `occlusionTexture.strength = 1.0` without cross-part ghosting *(opt-out `--no-explode` zeroes AO strength)* | Receipt records `ao_mode: "exploded" | "zeroed"` |
| **Silent Godot script error trap** | `godot/verify_runner.py` greps combined stdout+stderr for `^\s*(SCRIPT ERROR|ERROR|SHADER ERROR):` regardless of Godot exit code | Fails verification even if Godot returns exit `0` |
| **GPLv3 & C# Web Export Guard** | `scripts/check_license_boundary.py` + `godot/exporter.py` | Blocks GPL imports/links and blocks `.cs`/`.csproj` when WebGL2 preset is selected |

### 3. Hybrid Baking Tiers (Option C)

- **Tier-1A (`--tier fast`, default, ~0.4–1.2 s):** `hullyeah` exploded bake (`512²` iteration / `1024²` final Linux CPU cap) → tangent-space Normal + Packed ORM (`R=AO, G=Rough, B=Metal`) + Albedo PNGs + `VEC4 TANGENT`.
- **Tier-1B (`--tier fast --subviewport-bake 2048`, optional GPU, zero Blender):** `godot --script bake_uv_subviewport.gd` evaluates `sdc_weathering.gdshader` into a UV-unwrapped `SubViewport` on Vulkan Iris Xe (`2048²` or `4096²`) to bake procedural triplanar weathering for low-end/WebGL2 GPUs.
- **Tier-2 (`--tier hero` / `--cycles`, opt-in headless Blender `5.3.0`):** Consumes Sculta's `lo.glb` + `hi.glb` inside an isolated `blender --background --factory-startup --python <baker.py>` subprocess:
  - Uses Hullyeah's unwrapped `TEXCOORD_0` (preserving exact UV island layout so Tier-1 and Tier-2 texture sets are **drop-in interchangeable!**).
  - Applies dual-radius ray-traced `ShaderNodeAmbientOcclusion` (`inside=True` `0.02 m` convex edge chipping, `inside=False` `0.07 m` crevice dirt/rust, `0.30 m` wide ORM AO), `ShaderNodeBevel(Radius=0.005)`, box-projected tile noise, and `True Normal` top bleaching.
  - Supports `--res 4096 --downsample 2048 --spp 32` with NumPy tangent-space normal renormalization (`n = px*2-1; n /= norm(n)`).
  - Outputs `basecolor.png`, `orm.png`, `normal.png` spliced seamlessly into the exact same GLB by `sdc_splice.py`.

### 4. Dual-Mode `GodotBridge` & File-Guard Discipline

`src/sdc_engine/godot/bridge.py` defines a typed `GodotBridge` protocol:
- `mode() -> Literal["gdcli", "headless", "np_mcp"]`
- `is_editor_running(project_dir) -> bool` (checks loopback bridge / lock so raw disk writes to open `.tscn` / `project.godot` are **blocked** whenever the editor is active!)
- `import_assets()`, `run_batch(ops)` (transactional rollback via `gd`), `verify_scripts()`, `compile_shaders()`, `run_tests()`, `play_and_debug(inputs, breakpoints)`, `capture_screenshot()`, `export_preset(name, out_path)`.
- **`GdCliBridge`:** Wraps `@spardanviro/gdcli` (`gd` binary) installed locally under gitignored `tools/node/` (no global `sudo npm -g`!). Wires `addons/gdcli` + file-guard hook configuration.
- **`HeadlessBridge`:** Zero-plugin fallback calling `godot --headless` + optional daemon helper `godot --editor --headless --lsp-port 6005 --dap-port 6006`. Used automatically in CI or when no live editor is connected.

### 5. `agentskills.io` Skill Topology (Reconciling Overlap)

- Store all canonical skills under `skills/`, symlink `.agents/skills -> ../skills` and `.claude/skills -> ../skills`.
- Use **`sdc-router/SKILL.md`** as the single Master Router (inspects `project.godot` `config/features`, renderer, physics engine, active bridge mode, and asset bundles; loads only 2–3 sub-skills per turn).
- Keep the **16 Godot domain skills** aligned with `gamedev-skills/awesome-gamedev-agent-skills` (`Apache-2.0`, attributed in `NOTICE`), including `godot-csharp` with explicit `.NET 8/9` (`4.7.2`) vs `.NET 10.0` (`4.8 RC2`) gates and the WebGL2 C# prohibition.
- Add **6 SDC-native sub-skills** (`MIT`): `sdc-cad-sculta`, `sdc-condition-hullyeah`, `sdc-rig-bonedry`, `sdc-lookdev-jolteon`, `sdc-anymachine-bridge`, and `sdc-godot-bridge` (incorporating `gdcli`'s 72-op undo/file-guard workflow without duplicating the 16 Godot domain skills).

### 6. Dual-Renderer Compatibility (`Forward Plus` + `WebGL2`)

In `games/arena_slice/project.godot`:
- `config/features=PackedStringArray("4.7", "Forward Plus")`
- `rendering/renderer/rendering_method="forward_plus"` (desktop Vulkan)
- `rendering/renderer/rendering_method.web="gl_compatibility"` (WebGL2 export!)
- `physics/3d/physics_engine="Jolt Physics"`
- `window/stretch/mode="canvas_items"`, `window/stretch/aspect="expand"`
- `sdc_weathering.gdshader` uses strictly standard spatial PBR (`ALBEDO`, `ROUGHNESS`, `METALLIC`, `AO`, `NORMAL_MAP`) compatible with **both** `Forward Plus` and `GL Compatibility`.
- `export_presets.cfg`: Linux x86_64 preset + Web preset (`variant/thread_support=false`, `include_filter=""`, `exclude_filter=""`, zero credentials; `.godot/export_credentials.cfg` gitignored).

---

## Phased Implementation Milestones & Exit Criteria

| Milestone | Scope & Key Deliverables | Concrete Verification / Exit Gate |
|---|---|---|
| **M1 — Foundation, Licensing & Toolchain Lock** | `LICENSE` (MIT), `NOTICE`, `pyproject.toml`, `toolchain.lock.json`, `scripts/setup_toolchain.sh`, `scripts/check_license_boundary.py`, `docs/PHASE_1_PLAN.md`, `docs/CONTRACTS.md`, `uv` dev venv (`pytest`, `ruff`, `pillow`), `sdc doctor`. | `sdc doctor` prints green across Godot `4.7.2`, 4 Rust binaries, Blender `5.3.0`, Pillow, `gdlint`, `ruff`; `test_license_boundary.py` passes. |
| **M2 — Core Asset Engine (`sdc_splice` Mode A/B + Workers + Hardening)** | `src/sdc_engine/{schema,glb/*,ingest/*,workers/*}`: clean-room Mode A (flat) + **Mode B (`Skeleton3D` + `inverseBindMatrices` + sparse local tracks + joint-local `-convcolonly` hulls)**, `texture_guard.py` (JPEG/WebP→PNG), exploded-bake AO restore, forced `bonedry --strict` + locked sibling joints, `no-quantization` assertions, `#115869` assertions. | `pytest` passes 100% (including synthetic JPEG-embedded GLB test, unlocked-joint injection test, quantization rejection test, Mode B exact vertex math `err < 1e-4 m`, and live Godot `4.7.2` headless import proving `Skeleton3D` + simultaneous `yaw`+`pitch`+`recoil` `AnimationTree` blend + moving `BoneAttachment3D`/`AnimatableBody3D` Jolt hulls!). |
| **M3 — DAG Planner, Single-Entrypoint CLI/MCP & Tier-2 Cycles Baker** | `planner.py` (SHA-256 cache, `artifacts/<asset>/rN/` staging, atomic rollback on failure, inspectable JSON receipts), `cli.py` (`sdc build/verify/export/bridge/doctor/mcp/clean`), `mcp_server.py` (clean-room stdio JSON-RPC 2.0 `achieve` + `inspect` + `catalog`), `workers/blender_cycles.py` (`--tier hero` / `--cycles` headless Blender `5.3.0` baker w/ dual-radius AO + `ShaderNodeBevel` + normal renorm), `bake_uv_subviewport.gd`. | Second `sdc build` hits SHA-256 cache (`0` stages re-run); simulated broken edit rolls back cleanly to `r1`; `sdc mcp` stdio handshake + `achieve` tool integration test passes; `--tier hero` tested end-to-end on one asset (at e.g. `1024→512` quick test + `4096` supported flag) producing drop-in baked PBR maps. |
| **M4 — Dual-Mode Godot Control Plane & `agentskills.io` Suite** | `godot/{bridge,bridge_gdcli,bridge_headless,check_project,verify_runner,exporter}.py`, reusable `godot_scripts/*`, local install of `@spardanviro/gdcli` into gitignored `tools/node/`, file-guard hook template, canonical `skills/` (Master Router + 6 SDC sub-skills + 16 Godot domain sub-skills incl. `godot-csharp` `.NET 8/9` & `4.8` `.NET 10` gate) symlinked to `.agents/skills` & `.claude/skills`. | `check_project.py` catches broken `uid://`, missing `res://`, legacy `load_steps=`, and `4.8` forbidden string-literal comments; `gd --version` / `GdCliBridge` smoke check passes; `HeadlessBridge` runs full 8-gate CI + LSP startup check; `verify_skills.py` validates YAML frontmatter on every `SKILL.md`. |
| **M5 — Playable Vertical Slice (`games/arena_slice/`)** | Build & bake **5 static kit props** (`floor_deck`, `cover_barricade`, `perimeter_pylon`, `floodlight`, `target_crate`) + **hero 3-DoF articulated defense turret** (`yaw`, `pitch`, `recoil` + twin hydraulic pistons) via `sdc build`. Assemble `main_arena.tscn`, `hero_turret.tscn` (`Skeleton3D` + `AnimationTree`), `sdc_weathering.gdshader`, `anymachine_rig.gd`, `turret_player.gd`, `target_crate.gd`, `arena_game.gd`, `hud.tscn`. | `sdc verify games/arena_slice` passes all 8 gates (`0` `ERROR:`/`SCRIPT ERROR:`/`SHADER ERROR:`, `gdlint` clean); `test_arena_slice.gd` verifies simultaneous 3-axis blend, clamping (`-0.3`/`1.4`), projectile/raycast hit moving a Jolt `RigidBody3D` crate, and score increment; multi-angle Vulkan captures visually inspected via `read_file` (rest, aimed, firing recoil, target hit, HUD). |
| **M6 — Export Smoke Check, Docs Polish & Clean Handoff** | Configure Linux x86_64 + WebGL2 `export_presets.cfg`, download `4.7.2-stable` export templates (`1.28 GB`, approved), run `--export-pack` + `--main-pack` smoke check, run full Linux + WebGL2 export smoke checks, verify C# web-export rejection test, run GL Compatibility renderer smoke check, polish `README.md` & `docs/CONTRACTS.md`, update HQ session file, commit cleanly on `main`. | Both Linux `.pck`/binary and WebGL2 (`index.html`/`index.wasm` **`<= 42 MB` uncompressed + log gzipped size**, `thread_support=false`) export with zero errors; parent `hq/` repo `git status --short -- projects/` empty. |

> [!NOTE]
> **Approved Execution Checkpoints (2026-12-08):** Pause for user review after **M2** (live Godot `4.7.2` verification of Mode B `Skeleton3D` + simultaneous `AnimationTree` + exploded-AO UV/texel integrity + `BoneAttachment3D` colliders) and after **M3** (CLI/MCP + SHA-256 cache + rollback) before starting `M4`–`M6`. `bake_uv_subviewport.gd` is deferred to Phase 2, and `awesome-gamedev-agent-skills` is pinned/vendored in `M4` (attributed in `NOTICE`) rather than rewritten.

---

## Verification & Quality Gates Summary

Every milestone commit runs:
1. `ruff check src/ tests/ scripts/` (0 issues)
2. `pytest tests/` (clean-room unit & integration tests, including license-boundary check)
3. `gdlint games/arena_slice/scripts/ games/arena_slice/tests/ src/sdc_engine/godot_scripts/` (0 issues; plus `gdstyle` if user approves fetching the MIT binary)
4. `sdc verify games/arena_slice` executing:
   - Stage 1: Static `.tscn`/`.tres`/`res://`/`uid://`/`format=3`/`4.8-gate` scan (`check_project.py`)
   - Stage 2: `godot --headless --import`
   - Stage 3: Autoload-safe compile-all (`check_scripts_compile.gd`) + conditional `dotnet build` + lazy shader compile (`compile_shaders.gd`)
   - Stage 4: Headless smoke run grepping `^\s*(SCRIPT ERROR|ERROR|SHADER ERROR):`
   - Stage 5: Integration tests (`test_arena_slice.gd` — no bare `assert()` hangs)
   - Stage 6: Dual-renderer check (`Forward Plus` + `GL Compatibility`)
   - Stage 7: Hardware visual proof via `DISPLAY=:0` + `RenderingServer.frame_post_draw` (wrapped in `timeout 30`) inspected directly with `read_file`
   - Stage 8: Export & `--main-pack` smoke verification

---

## User Review & Optional Approvals Before Executing

Everything above uses **zero `sudo`** and installs strictly inside gitignored project folders (`tools/`, `.venv/`, `repos/`) or user-local `~/.local/share/godot/`. Before clicking **Proceed**, please note/confirm two small items:

1. **Godot `4.7.2-stable` Export Templates (`1.28 GB` download):** Full binary Linux + WebGL2 `--export-release` requires downloading `Godot_v4.7.2-stable_export_templates.tpz` (`1,281.3 MB`) into `~/.local/share/godot/export_templates/4.7.2.stable/` (no `sudo`). Approve downloading it during M6, or stick to zero-download `--export-pack` (`.pck`) + `--main-pack` smoke testing for now? *(Default if unstated: download into `~/.local/share/godot/export_templates/4.7.2.stable/` since we have `369 GiB` free disk.)*
2. **`prototype/` retention:** Keep the existing [prototype/](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/run_pipeline.py) intact throughout Phase 1 as a baseline benchmark? *(Default: yes — do not delete or move it until you explicitly want it archived via `safe_delete.py`.)*
3. **Optional `gdstyle` binary / `xvfb-run`:** Not required right now (`gdlint` and `DISPLAY=:0` already work cleanly); we will **not** install `xvfb` via `sudo apt` unless you explicitly ask.
