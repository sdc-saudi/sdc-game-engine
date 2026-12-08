# SDC Game Engine — Unified Pipeline Architecture Research

> **Status:** Deep Research & Live Feasibility Verified (`2026-12-08`)  
> **Scope:** Unifying **AnyMachine** (`apekshik/anymachine`), **Sculta** (`wrong-nebula/sculta`) + its pure-Rust companion engines (`hullyeah`, `bonedry`, `jolteon`), and **Godot 4** (`4.7.2-stable`, with `4.8 RC2` forward gates) into one **high-quality, automated, AI-native game creation pipeline**.  
> **Proof Standard:** Every claim below is grounded in direct static audits of the five cloned upstream repositories (`repos/`) and an executed, visually verified end-to-end prototype (`prototype/`). Code discrepancies between upstream docs and shipped source are explicitly flagged.

---

## 1. Executive Summary & Architectural Verdict

**Can we replace Blender (`bpy`) inside AnyMachine with Sculta and blend Godot 4 into one high-quality pipeline?**

**Yes — with one critical architectural realization:** *Sculta alone cannot replace Blender inside AnyMachine*, because AnyMachine relies on Blender for six distinct subsystems (procedural modeling, UV/LOD/collision conditioning, procedural wear shaders + high-to-low Cycles baking, rigging/kinematics/morphs, collision/slip sweeps, and multi-view critique renders). **However**, Sculta belongs to the **`wrong-nebula` pure-Rust/WASM engine suite**, which already ships three zero/minimal-dependency **permissively licensed (MIT / Apache-2.0)** companion engines sharing the exact same right-handed Z-up meters convention and glTF 2.0 transform math:

- **`sculta`** (`GPL-3.0-or-later`, subprocess-isolated) — parametric B-rep / CSG modeling, bevels, weighted normals, pivots, mechanical linting, quad previews, SVG blueprints.
- **`hullyeah`** (`MIT OR Apache-2.0`) — GenAI/scan mesh repair, QEM decimation, LODs, LSCM UV packing, tangent-space Normal / AO / ORM / Albedo map baking, CoACD-style convex collision hulls.
- **`bonedry`** (`MIT OR Apache-2.0`) — rigid assembly rigging, Geodesic Voxel Binding (GVB) + CoR/DQS auto-skinning, 2-bone/FABRIK/SDLS IK, coaxial XPBD hydraulic pistons (`DAMPED_TRACK` equivalent), 4-bar loops, gear coupling, XPBD cloth, exact damped springs, swept CCD collision linting, and linear glTF animation baking.
- **`jolteon`** (`MIT`) — headless OpenPBR v1.1.2 renderer (`realtime`, `fast` EEVEE-Lite, `pt` Cycles-Lite) with AgX tone mapping, studio/HDRI lighting, `4view`/`turn6` contact sheets, and a 9-invariant `--strict` visual oracle.

### Strategy Comparison & Recommendation

| Architecture Option | Asset Build Latency (2-DoF mech) | Disk Footprint | Visual Quality Ceiling | Licensing Safety | Verdict |
|---|---:|---:|---|---|---|
| **A. Sculta Alone + Godot 4** | ~42 ms | ~4 MB | Low–Medium (solid PBR factors / `COLOR_0` only, no hulls, no baking, no rigging) | Safe (out-of-process CLI) | Too limited for AnyMachine Modes 1–3 |
| **B. Pure-Rust Stack (`Sculta + Hullyeah + BoneDry + Jolteon`) + `sdc_splice.py` + Godot 4** | **`438 ms`** (`673 ms` w/ AgX 4-view) | **`17 MB`** (all 7 binaries) | High (baked `1024²` ORM/normals + Godot runtime weathering shaders / Vulkan baker) | Safe (`sculta` isolated via CLI/MCP; 3 companions MIT/Apache-2.0) | **Recommended Tier-1 Default** (95%+ of daily iteration) |
| **C. Hybrid Tiered: Option B + Opt-In Headless Blender 5.3 Cycles Hero Baker** | `438 ms` fast / `~80 s` hero bake | `17 MB` + existing Blender `5.3.0` | **Maximum** (`4096→2048` supersampled `ShaderNodeBevel` + dual-radius ray-traced AO wear) | Safe (both `sculta` and Blender isolated via CLI) | **Recommended Production Target** for AAA-grade hero props |

> **Core Insight from Auditing AnyMachine's Code:**  
> Across all `21,133` LOC (`110` `.py` files) in `anymachine`, the repo uses only **`28` `bpy.ops.*`**, **`18` `bmesh.ops.*`**, **`8` modifiers**, and **`3` constraints**. Even the flagship 30 m `stilt` walker (`160` parts, `104` bones, `14` hydraulic actuators) uses **ZERO Blender bone constraints** — every IK chain, hydraulic anchor search, and dual-aim piston frame is solved analytically in Python. Therefore, **the single biggest genuine gap when dropping Blender is NOT modeling or rigging — it is `hardsurface/`'s procedural node-graph wear shader + `4096²` Cycles high-to-low baking.** Option C eliminates Blender from 100% of modeling, iteration, rigging, linting, and fast lookdev while preserving an opt-in hero-bake path for the exact same `lo.glb` / `hi.glb` emitted by Sculta.

### Unified End-to-End Pipeline Architecture

```mermaid
flowchart TD
    subgraph Inputs["AnyMachine 3 Entry Modes"]
        M1["Mode 1: Static Hardsurface<br/>AI Reference Sheets (fal.run)<br/>lo + hi (&lt;8mm bake detail)"]
        M2["Mode 2: Articulated Machines<br/>Turnarounds + Close-ups<br/>PARTS.md + Analytical Anchors"]
        M3["Mode 3: Generated Meshes<br/>Tripo P2 / Meshy v7.1 GLB<br/>mid-motion articulated skin"]
    end

    subgraph Pre["Python / NumPy Pre-Processing (MIT, Zero bpy)"]
        P1["JPEG/WebP -&gt; PNG Converter<br/>(Hullyeah PNG-only guard)"]
        P2["Auto-Measurement &amp; Segmentation<br/>YZ PCA, Occupancy Grid, UV-Weld,<br/>Color Neutrality, 5-Ray Visibility"]
        P3["Analytical Math Kernels<br/>PCHIP Fuselage, Anchor Grid Search,<br/>Archimedean Spiral / Soft-Goods"]
    end

    subgraph Planner["Single-Tool Goal Planner MCP Gateway ('achieve' + SHA-256 Cache + Rollback)"]
        SC["Sculta 0.4.6 (GPLv3 subprocess)<br/>.sculta -&gt; lo.glb / hi.glb<br/>+ quad PNG (~42ms) + SVG + critique"]
        HY["Hullyeah 0.4.0 (MIT/Apache)<br/>Repair, QEM, LODs, LSCM UV,<br/>Normal/AO/ORM Bake, UCX_* Hulls"]
        BD["BoneDry 0.2.0 (MIT)<br/>Rigid/GVB Rig, Pistons, IK,<br/>Swept CCD, Linear 0..1 Clips"]
        BL["Opt-In Tier-2 Hero Baker<br/>Headless Blender 5.3.0 Cycles<br/>(4096-&gt;2048 wear + bevel + AO)"]
        JL["Jolteon 0.1.0 (MIT)<br/>OpenPBR + AgX 4view / turn6<br/>9-Invariant --strict Oracle"]
    end

    subgraph Bridge["SDC Asset Contract Bridge (sdc_splice.py, MIT)"]
        SP["Multi-Clip GLB Splicer<br/>• Merge N linear &lt;param&gt;_param + *-loop clips<br/>• Parent UCX_* &amp; *_LOD* to moving owner<br/>• Rename UCX_* -&gt; -convcolonly (NODE ONLY, #115869)<br/>• Inject extras.anymachine JSON manifest<br/>• Zero rest AO unless exploded-baked<br/>• Verify binary header, NaN-free, attrs"]
    end

    subgraph Godot["Godot 4.7.2-stable (MIT, Jolt Physics 3D, 4.8 RC2 Gated)"]
        GI["Headless --import + .uid Sidecars<br/>EditorScenePostImport Hook<br/>(Upgrade animated links -&gt; AnimatableBody3D)"]
        GR["Runtime Layer<br/>AnyMachineController.seek_param(k, 0..1)<br/>+ Triplanar Weathering ShaderMaterial<br/>+ Optional LookAt/IK/SpringBone Modifiers"]
        GV["6-Stage Verification Loop<br/>1. gdlint/gdstyle  2. --import<br/>3. Compile-all  4. Error grep<br/>5. GUT/GdUnit4  6. frame_post_draw PNG"]
    end

    M1 --> SC
    M2 --> P3 --> SC
    M3 --> P1 --> P2 --> SC
    M3 --> P1 --> HY

    SC -->|"01_cad.glb (Y-up, m)"| HY
    SC -->|"exploded / hi.glb"| BL
    HY -->|"02_visual.glb (unquantized)"| BD
    HY -->|"02_visual.glb"| SP
    BL -.->|"hero 4K ORM/Normal"| SP
    BD -->|"03_motion_*.glb (swept CCD OK)"| SP
    P3 -.->|"soft-goods morphs (&gt;8 keys)"| SP
    HY --> JL
    SP -->|"03_asset_godot.glb"| GI --> GR --> GV
    JL -->|"Compare vs AI Ref Sheets"| SC
    GV -->|"Visual / Physics / Error Feedback"| Planner
```

---

## 2. Verified Local Environment, Versions & Licensing

### 2.1 Local Hardware & Installed Toolchain (Verified `2026-12-08`)

| Resource / Tool | Verified Local State | Notes for Pipeline |
|---|---|---|
| **OS / Kernel** | Linux `x86_64` (Ubuntu 24.04 / Linux Mint, kernel `7.0.0-44-generic`) | — |
| **CPU / RAM / Disk** | `12` cores · `15 GiB` RAM (`3.7 GiB` free; `8.1 GiB` swap free) · **`369 GiB` free NVMe** | Use `cargo build -j 4` to stay comfortably within RAM headroom |
| **Display & GPU** | `DISPLAY=:0` (`x11`) · **Intel Iris Xe (`RPL-U`)**, Mesa `25.2.8`, OpenGL `4.6`, Vulkan `1.3.275` (`VK_EXT_headless_surface` exposed) | Hardware Godot screenshots work directly on `:0`; Iris Xe lacks `VK_KHR_ray_query`, so Jolteon uses CPU backend |
| **Godot** | `/usr/local/bin/godot` → **`4.7.2.stable.official.ed1daf0bf`** | Export templates not yet installed (`~/.local/share/godot/export_templates/` absent) |
| **Rust** | `rustc` / `cargo` **`1.100.1`** | Built all 4 Rust repos from scratch in `95 s` total |
| **Blender** | `/home/zerox/.local/bin/blender` → **`5.3.0`** (2026-11-10) | Cold empty startup measured at **`2,730.5 ms`** (`--factory-startup`) |
| **Python / Linters** | Python **`3.12.3`**, `uv`/`uvx`, `ruff`, **`gdtoolkit`** (`gdlint`, `gdformat`, `gdparse`) | `gdlint` verified live on prototype GDScript |
| **Node / Media** | Node **`v26.13.1`**, `npm`/`npx`, `ffmpeg`, `git`, `curl`, `unzip` | Ready for `detail_fal.mjs` & reference strip encoding |
| **Missing (Optional)** | `xvfb-run`, `gdstyle` (52-rule standalone binary) | `xvfb-run` only needed for display-less CI (requires explicit user confirmation for `apt`) |

### 2.2 Cloned Repositories, Build Metrics & Supply-Chain Audit

All five repos are shallow-cloned inside gitignored `repos/`, and compiled binaries are symlinked into gitignored `tools/bin/`:

| Repo | HEAD (`date`) | Version | Code LOC | `Cargo.lock` Pkgs | `build.rs` | Release Build (`-j 4`) | Binary Size(s) | Stars (2026-12-08) |
|---|---|---|---:|---:|---|---:|---|---:|
| [`apekshik/anymachine`](https://github.com/apekshik/anymachine) | `d7b9bbd` (`2026-11-28`) | — | `21,133` | N/A | N/A | N/A (`536M` clone) | Python/Node scripts | `1,552` |
| [`wrong-nebula/sculta`](https://github.com/wrong-nebula/sculta) | `badf9ba` (`2026-12-08`) | `0.4.6` | `57,761` | `22` (4 direct) | **None** | `26 s` | `sculta` `4.0M`, `sculta-mcp` `4.0M` | `13,261` |
| [`wrong-nebula/bonedry`](https://github.com/wrong-nebula/bonedry) | `a2cc208` (`2026-12-07`) | `0.1.0`\* | `51,801` | `29` (3 direct) | **None** | `32 s` | `bonedry` `2.4M` (incl. `mcp`) | `61` |
| [`wrong-nebula/hullyeah`](https://github.com/wrong-nebula/hullyeah) | `5813da5` (`2026-12-06`) | `0.4.0` | `26,338` | `5` (**0 ext**) | **None** | `17 s` | `hullyeah` `1.5M`, `hullyeah-mcp` `1.5M` | `40` |
| [`wrong-nebula/jolteon`](https://github.com/wrong-nebula/jolteon) | `bc350ee` (`2026-12-08`) | `0.1.0` | `24,412` | `11` (**0 ext** CPU) | **None** | `20 s` | `jolteon` `1.6M`, `jolteon-mcp` `1.5M` | `154` |
| **Total Pure-Rust Stack** | — | — | **`160,312`** | — | **0** | **`95 s`** | **`16.5M` unstripped (`~17M`)** | — |

\* `bonedry/Cargo.toml:23` declares `0.1.0`, while `bonedry-cli/src/main.rs:13` prints `BoneDry 0.2.0`.  
**Supply-chain note:** `sculta` has `0` `unsafe` blocks in native crates (`43` only inside `sculta-wasm`). `jolteon/crates/jolteon-gpu/` stores 12 precompiled SPIR-V compute shaders (`~1.1 MB`, FNV-hash-verified against Slang sources) and two tiny `fp16` denoiser weight blobs (`7,080 B` and `552 B`), unused in default CPU builds. Both `sculta` (`.blend` export) and `jolteon` (`--eval-blender`) invoke `blender`/`BLENDER_BIN` strictly when opted in.

### 2.3 Critical Licensing Boundary (`GPL-3.0-or-later` vs Permissive)

| Component | Exact License (File Verified) | Dual / Commercial Clause? | Safe Integration Boundary |
|---|---|---|---|
| **`sculta`** | **`GPL-3.0-or-later`** (`sculta/LICENSE`, `Cargo.toml:24`) | **None** (strict copyleft) | **MUST run out-of-process** via CLI / stdio MCP over files or pipes. Do **NOT** link `sculta-core` / `sculta-lang` / `sculta-wasm` into a proprietary or MIT-only runtime. Output assets (`.glb`, `.png`, `.svg`, `.step`) are **not** GPL-infected. |
| **`bonedry`** | **`MIT OR Apache-2.0`** (`Cargo.toml:25`, `LICENSE-MIT` present; no `LICENSE-APACHE` file) | Permissive (use under MIT) | CLI/MCP **or** direct Rust crate / Godot GDExtension embedding allowed. |
| **`hullyeah`** | **`MIT OR Apache-2.0`** (`Cargo.toml:20`, `LICENSE` line 1 comment caused GitHub `NOASSERTION`, valid MIT text on lines 3–23) | Permissive (use under MIT) | CLI/MCP **or** direct Rust crate embedding allowed (we can also legally patch its Linux `1024²` bake clamp!). |
| **`jolteon`** | **`MIT`** (`LICENSE`, `Cargo.toml:23`) | Permissive | CLI/MCP **or** direct Rust crate embedding allowed. |
| **`anymachine`** | **`MIT`** (`LICENSE`) | Permissive | Reference methodology & Python algorithms freely adaptable with attribution. |
| **Godot `4.7.2`** | **`MIT`** | Permissive | Ship commercial/open games freely. |
| **Blender `5.3.0`** | **`GPL-3.0-or-later`** | Strict copyleft | Out-of-process headless `--background` CLI invocation only (if Tier-2 baking is enabled). |

### 2.4 Adjacent `wrong-nebula` & `apekshik` Repos Discovered

- **`wrong-nebula/hypbr`** (`MIT`, ★147, `2026-11-25`) — Hybrid neural + exact periodic procedural PBR material synthesizer (`69` calibrated seamless materials) — directly valuable as a texture tile source for Godot weathering shaders.
- **`wrong-nebula/caulker`** (★7, `2026-12-03`, `288 KB`) — Pure-Rust/WASM headless CSG brush level architecture + leak/navmesh/sightline/FGD verification engine — candidate companion for Godot 4 greybox level pipelines.
- **`wrong-nebula/Fast-SDF-AO`** (`MIT`, ★97, `2026-12-03`) — Standalone fast SDF ambient occlusion (powers Hullyeah's `FastSdf` AO baker).
- **`wrong-nebula/tinyNeDO`** (`Apache-2.0`, ★39, `2026-12-08`) — 60 FPS WebGPU neural physics optimizer (cloth + Neo-Hookean tets + ABD).
- **`wrong-nebula/clipen`** (★27, `2026-12-06`) — `637 KB` pure-Rust 2D NURBS / SVG / `.ai` vector engine — useful for 2D stencil decals, UI icons, and `extrude2d` profiles.
- **`wrong-nebula/rootcause`** — Referenced in `sculta/examples/goal-planner/README.md:62-64` for flora/terrain, but currently returns **HTTP 404** (not yet publicly published on GitHub).
- **`apekshik` sister repos (all `MIT`):** `anyscene` (★539, layouts), `anykit` (★148, prop kits), `anyshot` (★81, cinematics), `anywreck` (★30, battle-damage/dent/rust), `three-nanite` (★89, cluster LODs).

---

## 3. Deep Tear-Down of AnyMachine's Blender (`bpy`) Pipeline

Static audit of `repos/anymachine` (`21,133` code LOC across `110` `.py`, `9` `.mjs`, `7` `.sh`, `2` `.ps1`; `0` `.html` — there is no embedded viewer, consumers read `.glb` + glTF `extras`):

### 3.1 Mode 1 — Static Hard-Surface (`hardsurface/`, `10,436 LOC`, Blender `5.2`)

- **Reference generation (`tools/detail_fal.mjs` + 6 orchestrators):** 10 concurrent workers posting base64 PNGs to `queue.fal.run/openai/gpt-image-2.6/{flare|sunburst}/{edit|text-to-image}` (`quality: "high"`), building 6-view turnaround sheets + 2–10 six-panel close-up sheets per asset (`59` components across `model`, `generate`, `script`, `reuse` tracks in `manifest.json`). Image-to-3D was rejected for hero props after a Meshy lifeboat failed close-up scrutiny (`hardsurface/NOTES.md:9-12`).
- **`lo` / `hi` separation (`_common/hs.py`, 493 LOC):** `s.lo` holds real silhouette geometry; `s.hi` holds `< ~8 mm` bake-only detail (bolts, rivets, jittered 6-sided weld beads, 3 mm proud expanded-mesh strands, 7-segment stencils, Empty-projected image decals). Faces carry `INT` attribute `"item"` for post-bake splitting into variants.
- **Scale & budgets:**
  - Helicopter (`heli.py` PCHIP superellipse fuselage w/ native quad-grid openings): `31,477` `lo` tris / `67,275` `hi` tris across `3` texture sets (`2× 4096²`, `1× 2048²`), `uv_fill = 0.479–0.655`.
  - Oil-rig equipment (`12` pieces): `2,195–5,914` `lo` tris, `1024²`/`2048²`, `bbox_err_mm = 0.0` (1.0 max), plus a 2D NumPy silhouette cover rasterizer (`_eq.py`).
  - Lighting kit (`8` types / `19` variants): **`3,031` combined `lo` tris packed into ONE shared `2048²` atlas** (`uv_fill = 0.404`, `bbox_err_mm = 0.0`).
  - FPS rifles (`svd`, `val`): `7,901 → 33,508` tris, **only place in the entire repo using `BOOLEAN` (`EXACT`), voxel `REMESH`, `SMOOTH`, `DECIMATE`** (`svd_parts.py:128-184`). Uses **exploded baking** (`z -= 150.0 * (group + 1)`, `svd_uvbake_setup.py:28-40`), **24-ray visibility-weighted UV scaling** (`0.3×` hidden, `1.25×` eye-near), and **`4096→2048` supersampled baking** with tangent-space normal renormalization (`svd_bake.py:60-84`).
- **Procedural wear shader (`hs.py:249-333`) — the quality secret sauce:**
  - `BOX`-projected seamless image tiles (`projection_blend=0.2`, de-bordered via `_tex/tex.py`).
  - Triple ray-traced `ShaderNodeAmbientOcclusion`: **`inside=True`, `Distance=0.02 m` (convex edge chipping)**, `inside=False`, `0.07 m` (crevice rust/dirt), `inside=False`, `0.30 m` (wide ORM AO).
  - `ShaderNodeNewGeometry('True Normal')` for upright weeping streaks and top bleaching.
  - **`ShaderNodeBevel(samples=8, Radius=0.005)`** → baked rounded edges into tangent-space normals.
  - Magic `"glTF Material Output"` node group wiring `ORM.R` → `Occlusion`, `G` → `Roughness`, `B` → `Metallic`.

### 3.2 Mode 2 — Articulated Machines (`stilt/`, `3,243 LOC`, Blender `5.2`)

- **Scale:** `16.87 × 12.47 × 29.98 m` walker, `351,896` tris (`147,884` unique across `65` canonical objects, `160` total mesh objects), `104` bones, `14` two-part hydraulic actuators (`28` actuator bones), `2× 4096²` PNG sets (`ceramic`, `frame`; ~`80 s` GPU Cycles bake), `stilt.glb` = `34.18 MB` (JPEG q88).
- **Modeling:** `100%` pure Python `bmesh` (`loft`, parallel-transport `tube`, `lathe`, `catenary`, `surf_panel`, `Shell`). **ZERO booleans, ZERO curve objects.** Only `BEVEL` (`6–20 mm`, `segs=1`, `30°`), `WEIGHTED_NORMAL` (`weight=60`, `keep_sharp=True`), `TRIANGULATE`, and `ARMATURE`. Duplicate limbs copy unwrapped canonical meshes (`921 m²` unique vs `~2,200 m²` total surface) and loop UVs are cached in `stilt_uv_atlas.npz`.
- **Rigging & Hydraulics — ZERO Blender bone constraints:**
  - `two_bone()` (law of cosines), `leg2d()` (40-step bisection 3-link zigzag), `limb_plane()` (1-DoF abduction).
  - Grid-search hydraulic anchor optimizer (`build_stilt.py:397-462`): enforces `hi <= 2 * lo - 0.75`, maximizes minimum lever arm, freezes to `stilt_anchors.json`, asserts stroke margin `>= 0.2 m`.
  - Coaxial actuator aiming via pure-Python `frame(a, y=parent_y, z=(a-b).normalized())`.
- **Verification:** `check-strict` frame-by-frame world-space `BVHTree.overlap` ignoring same-bone pairs (rest-pose heuristic `count <= rest*3 + 60`); `verify_glb.py` raw binary JSON chunk parser + re-import render; `verify_glb_motion.py` bind-relative deformation invariance check (**`POSITION_TOLERANCE = 0.002 m`**, `LINEAR_TOLERANCE = 0.0002`).
- **Blender 5.2 specifics:** Slotted/layered actions (`act.layers → strips → channelbags → fcurves`, `action_slot = act.slots[0]`), `'BLENDER_EEVEE'` (renamed from `EEVEE_NEXT`), `me.set_sharp_from_angle`, FBX `×100` m→cm hack for UE 5.9 (unneeded for Godot 4!).

### 3.3 Mode 3 — Generated-Mesh-to-Rig (`laptop/`, `quadruped/`, `spider/`, `backpacks/`, `7,454 LOC`, Blender `5.0`)

- **Core rule:** Generate *mid-motion* (e.g., open laptop, standing quadruped, peeled zipper), keep the generated mesh as a textured **skin**, auto-measure joint axes, and rebuild moving links as **coaxial barrels / disjoint axial slabs** (`>= 1.5–2.0 mm` mathematical clearance so adjacent links cannot clip).
- **Auto-measurement without ML:**
  - `laptop`: 2D YZ PCA (`0.5 * atan2(2*syz, syy-szz)`) for lid plane + area-weighted median regression for deck wedge → intersection = hinge axis (`0.319 mm` min clearance across `0..135°`).
  - `quadruped`: central column percentiles + quadrant foot clusters + 5 mm Z-bins for hip/knee barrels (L/R averaged, `1–7 mm` disagreement).
  - `spider`: `200×200` occupancy grid + morphological closing/opening to strip legs + **5 upper-hemisphere `BVHTree.ray_cast` rays** (because Meshy normals/winding are inconsistent!).
  - `backpacks`: 2-signal non-ML segmentation: (1) `remove_doubles(2e-4)` welds Tripo UV seams so straps become separate graph islands; (2) texture color neutrality (`max(rgb)-min(rgb) < 0.07`) strips dark straps/buckles.
- **The `0–1` Control Parameter Contract (`seek(t = value)`):**
  - Custom properties `0.0..1.0` baked to **`<param>_param`** glTF actions spanning **`1.0 s` (`frames 1..25 @ 24 fps`, `LINEAR` interpolation)** — except `roll_param` (`72` samples for smooth spiral curvature).
  - Identical NLA track names on armature + mesh `shape_keys` merge bone + morph-weight channels into one glTF clip.
  - Metadata stored as JSON string in `arm["anymachine"]` via `export_extras=True`.
- **Precision Verification:**
  - **Rolling-ball foot slip (`quadruped`):** `0.014 mm/stance` tracking true material contact point `m1 @ (m0^-1 @ pc)`.
  - **Subframe interpolation check (`spider`):** half-frame `sub=0.5` sampling (`0.021 mm` GLB quat slip vs `0.75 mm` Blender Euler!).
  - **Soft-goods penetration (`backpacks`):** Majority vote (`>= 3/5`) of 5 oblique ray-parity tests (up to 64 bounces) because open generated skins have bad nearest normals (`4.0 mm` tol).
  - **Symmetric vertex-cloud GLB verifier (`backpacks`):** Bidirectional `KDTree` nearest-vertex distance (`median/p99/max`).
- **7 Soft-Goods Motion Primitives (`backpacks/NOTES.md:153-163`):**
  1. `flap` (multi-bone chain, `tip_lag`, mid-swing `sag_deg`, rest drape fit)
  2. `zip_path` (`37×53` ruled panel, barycentric ray-cast texture transfer, rigid slider along U-path, **`12` in-between shape keys** pinned within `pin_radius_m` of zipped teeth)
  3. `fill` (deformer bones + sine-wave `slack` wrinkle shape key below rest `0.6`)
  4. `strap` (9-bone cubic Bézier solved via 40-step bisection preserving total length + sliding rigid `ladder_lock`)
  5. `roll` (**`67`-bone chain**, `6 mm` segments integrating Archimedean spiral `dθ/dd = 1/sqrt(r0² + t·d/π)`, `72`-sample clip — `rolltop` passed all `159` states with `0.0 mm` penetration!)
  6. `clip` (dependent joint declaring **`requires: {"roll": 1.0}`**)
  7. `jiggle` (post-eval damped spring / Verlet, 8 substeps/frame, baked to demo only)
  - *Honest lesson from `rucksack` & `daypack`:* Independent `0..1` actions drift when coupled (`fill=0` shifts the surface `lid` drapes onto → `11.6–15.3 mm` penetration; `daypack` panel hits `z = -35 mm` below floor at `zip=1, fill=0`). Coupled soft goods need either conditional runtime drape/IK in Godot 4 or multi-dimensional corrective targets.

---

## 4. Capability-by-Capability Replacement Matrix (`bpy` → SDC Stack)

| AnyMachine `bpy` Capability | Direct Replacement | Coverage | Honest Gap / Required Glue |
|---|---|---|---|
| Parametric `bmesh` primitives, bevel, loft, sweep, tube, lathe, gear, thread, `FONT` decals | **`sculta`** (`Sculta-Pipe` CLI/MCP) | **95%** | Missing custom quad-grid superellipse fuselage w/ native openings (`heli.py` → keep thin Python mesh generator → `.glb`), draft angles, variable-radius fillets, helical/bevel gears, organic sculpting, SDF `smooth_union`. `text3d` replaces `FONT` curves. |
| Exact booleans (`svd_parts.py`) | **`sculta`** (`add`/`cut`/`intersect`) | **100%** | Stronger & strictly watertight (`--strict` enforces `NM=0, B=0`). |
| `WEIGHTED_NORMAL` + `set_sharp_from_angle` | **`sculta`** default (`35°`, weighted!) | **100%** | Matches `hs.py` & `stilt` out of the box (`smooth(angle=30, weighted=true)`). |
| Per-part local pivot origins | **`sculta`** `pivot((x,y,z))` | **100%** | Verified live: writes Y-up `node.translation`, auto-disables deduplication. |
| Mesh repair, weld, voxel remesh, QEM decimate, LODs | **`hullyeah`** (`MIT/Apache`) | **95%** | No automatic mesh segmentation/part-splitting (`preserve_parts=true` preserves existing names only). |
| Smart UV + Pack Islands (`UV_Atlas`) + `TANGENT` | **`hullyeah`** `uv_pack()` (LSCM + MaxRects) | **90%** | Higher pack efficiency in prototype (`70.9%` vs `40–65%` in AnyMachine!). Missing `svd` 24-ray visibility weighting and `lkit` multi-variant shared atlas splitting. |
| High-to-low PBR baking (Normal, AO, ORM, Albedo) | **`hullyeah`** `bake_maps()` | **55%** | **No JPEG/WebP input textures** (`io.rs:587` — convert to PNG first!). **Capped at `1024²` on Linux CPU** (`bake.rs:332`; `4096²` macOS Metal only). Does not rebake source normal/ORM/emissive maps. |
| Procedural wear shader (`inside=True` edge chip, `ShaderNodeBevel`, box-projected tiles, weeping) | **Godot 4 `ShaderMaterial` + `hypbr` tiles** *(or Tier-2 Blender Cycles)* | **70% / 100%** | Neither `sculta`, `hullyeah`, nor `jolteon` evaluates procedural shader-node graphs into UV PNGs. Use Godot runtime triplanar shader / Vulkan `SubViewport` baker, or opt-in Blender `5.3.0` Cycles for hero props. |
| Convex collision hulls (external boxes in AnyMachine) | **`hullyeah`** `decompose(per_part=true)` | **Upgrade!** | Emits Unreal `UCX_*` (zero OMI Physics); `sdc_splice.py` renames to Godot **`-convcolonly`** on node name ONLY. |
| Rigid joints, 4-bar loops, gear ratios, **hydraulic pistons** | **`bonedry`** (`MIT`) | **95%** | `piston()` implements true coaxial XPBD dual-aim (`DAMPED_TRACK` equiv; assumes local `±Z` meshes). No 3D `wheel` joint (use continuous `hinge`). No general arbitrary-bone `look_at` (hardcoded `spine/chest/head`). **Must lock un-actuated joints!** |
| Organic auto-skinning + walk/quadruped gaits | **`bonedry`** (`GVB` + `CoR`/`DQS`) | **85%** | No 3D `BoneHeat`/`BBW` yet. **Flat bone hierarchy in GLB** (breaks Godot `Skeleton3D` IK expectations unless un-flattened). |
| `0..1` `<param>_param` clips + `extras.anymachine` | **`bonedry` + `sdc_splice.py`** | **100%** | BoneDry lacks DSL driver expressions/`0..1` actuator syntax; `sdc_splice.py` merges N `1.0 s @ 24 fps` `LINEAR` clips + injects `extras.anymachine` + `-loop`. |
| Soft goods (`zip_path` 12 morphs, `roll` 67 bones, `flap`, `strap`, `clip`, `jiggle`) | **Python/NumPy emitter + `bonedry` + Godot 4 modifiers** | **75%** | BoneDry caps XPBD cloth glTF export at **`8` morph targets** (`glb_export.rs:453-485`), and **3D facial morphs are uniform-translation stubs!** Emit custom morphs directly in Python for `zip_path`/`fill`. |
| Clash / overlap sweeps (`BVHTree.overlap`) | **`sculta lint` + `bonedry` swept CCD** | **Upgrade!** | Replaces discrete frame-by-frame overlaps with **continuous** Rotational Conservative Advancement (zero tunneling!). Keep Python `numpy`/`trimesh` for 5-ray parity & rolling-ball slip. |
| Multi-view critique renders (EEVEE/Cycles) | **`sculta --render quad` + `jolteon` (`MIT`)** | **90%** | `jolteon` cannot load skinned/animated GLBs directly (pose rigid frames via `pose_code()` from checkpoint `rest`); no built-in SSIM/diff (use Python). |
| GLB structural & motion verification | **`sdc_splice.py` + `godot --headless --script`** | **Upgrade!** | Validates directly inside the **target game engine (Godot 4.7.2 + Jolt)** instead of re-importing into Blender! |

### 4.1 Code-Verified Docs vs Source Discrepancies (Caught in Audit)

| Engine | What Docs Claim | What Shipped Rust Code Actually Does | Source Citation |
|---|---|---|---|
| `sculta` | `COLOR_0` vertex colors dropped on export | **Shipped & working** on both import and export (`u16` normalized `VEC4` + `vcolor`/`bake_color` ops) | `export.rs:283-299`, `import.rs:684-749`, `pipeline.rs:725` |
| `sculta` | Flat normals by default | **Smooth `35.0°` area-weighted normals by default** (`flat()` or `--smooth 0` for flat) | `mesh.rs:222,230` |
| `bonedry` | MCP `eval.strict` defaults to `true` (JSON schema) | **Defaults to `false` (`unwrap_or(false)`)** — always pass `strict: true` explicitly! | `bonedry-cli/src/mcp.rs:65` vs `77` |
| `bonedry` | `.godot.glb` appends `-loop` to clip names | **Does NOT append `-loop`** (calls `export_glb_bytes` verbatim) | `addons/bonedry-godot/src/lib.rs:106-141` |
| `bonedry` | 3D facial blendshapes (`blink`/`jaw_open`/`smile`) | **Placeholder uniform translation applied to every vertex** — not real sculpted morphs! | `glb_export.rs:691-696` |
| `bonedry` | Docs show `hullyeah --in - --out - --preset game` | **Invalid CLI** (`eval` subcommand is mandatory; no `--preset` flag exists) | `hullyeah-cli/src/main.rs:23-42` |
| `bonedry` | `.godot.tscn` ready-to-use scene | Hardcodes `load_steps=4`, parents `BoneAttachment3D` under `Model` instead of `Model/Skeleton3D`, binds empty state-machine `"Start"` to missing `SMTrans_0` | `addons/bonedry-godot/src/lib.rs:629,643-730` |
| `hullyeah` | GitHub shows license `NOASSERTION` | Valid **MIT text** (dual `MIT OR Apache-2.0`); line 1 markdown comment tripped Licensee | `hullyeah/LICENSE:1-23` |
| `jolteon` | `SKILL.md` tells users to build `jolteon-mcp --features gpu` | **`mcp.rs` never imports `jolteon_gpu` (CPU-only!)** — use `jolteon eval-worker --backend vulkan` for GPU | `jolteon-cli/src/mcp.rs:10,49-137` |

---

## 5. Engineering Design: Replacing Blender Inside AnyMachine

### 5.1 Declarative Scripting Migration (`build_*.py` → `.sculta` + `.bd` + `manifest.json`)

Instead of writing `466–2,190` LOC of imperative `bpy` / `bmesh` code per asset, each asset becomes a **small, declarative bundle**:

```text
assets/<asset_id>/
  refs/                # AI reference sheets + .prompt.txt (unchanged from AnyMachine)
  PARTS.md             # Load-path, joint axis, clearance & bone contract before code
  geometry.sculta      # Named watertight parts (lo) + optional hi.sculta (<8 mm detail)
  rig.bd               # Shared rig skeleton/joints/pistons (or per-clip *.bd templates)
  manifest.json        # schema: "anymachine.sdc/v1" — 0..1 params, limits, requires, cycles
  custom_geo.py        # OPTIONAL: only for complex quad-grid skins (e.g. PCHIP fuselage)
```

- **Token & LOC reduction:** A hinged mechanism drops from `466 LOC` (`laptop/scripts/build.py`) to `13 LOC` `.sculta` + `4 LOC` `.bd` (`17 LOC` total), and Sculta supports GBNF constrained decoding (`sculta spec --gbnf`, `hullyeah spec --gbnf`, `bonedry spec --gbnf`, `jolteon spec --gbnf`) to eliminate syntax hallucinations.
- **Keep analytical math in Python where it shines:** For a 30 m `stilt`-class walker, keep the pure-Python `two_bone()` / `leg2d()` / `search_anchors()` solver generating parameterized `.sculta` dimensions and exact `stilt_anchors.json`, because analytical solvers run in milliseconds with zero iterative compliance.

### 5.2 Shared Coordinates & The Lossless Interop Contract

All four Rust engines run internally in **right-handed Z-up meters** and convert identically (`det = +1`, winding preserved):

- **Internal Z-up → glTF / Godot Y-up:** \((x, y, z) \mapsto (x, z, -y)\) (`-90°` about `+X`)
- **glTF / Godot Y-up → Internal Z-up:** \((x, y, z) \mapsto (x, -z, y)\) (`+90°` about `+X`)
- **Godot forward convention:** `-Z` in Godot equals **`+Y` in Sculta/BoneDry** (note AnyMachine `stilt` used `+X` forward — standardize new SDC assets to `+Y` forward in Sculta so they face `-Z` naturally in Godot!).

**Four Mandatory Pipeline Rules (derived from code audit):**
1. **No single Rust engine preserves both textures AND animations on round-trip:** `sculta` drops UVs/textures/anims on `load()`; `bonedry` drops UVs/textures/tangents/LODs; `hullyeah` drops anims/skins/morphs and **JPEG textures**; `jolteon` ignores skins/anims/morphs. Therefore **`sdc_splice.py` is mandatory** — copying *only* animation accessor bytes into Hullyeah's untouched visual GLB binary chunk.
2. **Keep `KHR_mesh_quantization` OFF mid-pipeline (`quantize=false`):** Only `hullyeah` decodes `i16`/`i8` quantized positions/normals; turning on `-Q` breaks `sculta`, `bonedry`, and `jolteon`.
3. **Keep `EXT_mesh_gpu_instancing` OFF** (`default = false` in `sculta`).
4. **Pre-convert Meshy/Tripo embedded JPEG/WebP textures to PNG** before passing any external GLB into `hullyeah` (otherwise `io.rs:587` silently drops the albedo map!).

### 5.3 Solving the #1 Quality Gap: Procedural PBR Weathering & High-Res Baking

Use a **three-tier texture ladder** so speed never sacrifices hero quality:

1. **Tier 1A — Exploded Hullyeah Bake (Sub-second, 100% Pure Rust, MIT):**
   - Port AnyMachine's `svd_uvbake_setup.py` exploded-bake trick: translate each moving part by `z += 10.0 * idx` during `hullyeah bake_maps()`, then restore rest coordinates before splicing. **Result:** per-part self-AO (`occlusionTexture.strength = 1.0`) stays crisp inside bolts, holes, and recesses *without* ghosting dark contact shadows across rotating joints! (In non-exploded mode, `sdc_splice.py` zeroes `occlusionTexture.strength = 0.0` automatically.)
   - **Lifting the `1024²` Linux CPU cap:** `hullyeah-core/src/bake.rs:332` hard-clamps CPU baking to `1024²` on Linux (reserving `4096²` for macOS Metal). Because `hullyeah` is **MIT OR Apache-2.0**, SDC can maintain a tiny 1-line feature flag enabling `2048²`/`4096²` CPU bakes (or a tiled chunk baker) with an explicit time budget.
2. **Tier 1B — Godot 4 Hardware Weathering & Vulkan `SubViewport` Baker (Blender-free, up to `4096²`!):**
   - Author a reusable **SDC Hard-Surface Weathering `ShaderMaterial`** in Godot 4 combining:
     - `wrong-nebula/hypbr` (`MIT`) seamless triplanar detail tiles (paint grain, brushed steel, rubber, carbon),
     - `COLOR_0` vertex curvature / AO / cavity weights pre-painted in Sculta via `bake_color(ao=...)`,
     - World/object `NORMAL.y` top bleaching + vertical weeping streaks + edge-wear roughness breakup.
   - For mobile/Web performance where multi-tap triplanar is expensive, render the shader **once** into a UV-unwrapped `2048²`/`4096²` `SubViewport` on Vulkan Iris Xe via `godot --script bake_uv.gd` (`POSITION` mapped to `UV * 2.0 - 1.0`), exporting packed PNG/WebP albedo + ORM + normal maps!
3. **Tier 2 — Opt-In Headless Blender `5.3.0` Cycles Hero Baker (Maximum Photorealism):**
   - For flagship hero assets needing `ShaderNodeBevel` (5 mm rounded edges on sharp low-poly silhouettes) + dual-radius ray-traced `inside=True/False` AO chipping/rust + `4096→2048` supersampled normal renormalization (`hs.py` / `svd_bake.py`), invoke local `blender --background` **purely as a stateless UV baker** taking Sculta's exact `lo.glb` + `hi.glb` and emitting baked `basecolor`/`orm`/`normal` PNGs back into `sdc_splice.py`.

### 5.4 Articulation Architecture: Dual Export Modes for Godot 4

| Mode | GLB Node Layout | Best For | Simultaneous Multi-Param (`yaw` + `pitch`)? | Live Godot IK / Hydraulics / Jolt? |
|---|---|---|---|---|
| **Mode A — Flat Baked Rigid (`sdc_splice.py`, verified in prototype)** | Flat children of `AssetRoot`, identity rest frames, world-space `translation`+`rotation` tracks | Simple `seek_param()` single-axis props (`laptop`, doors, valves, `patrol-loop`) | Single active clip per `AnimationPlayer` (world-space tracks overwrite parent motion if blended naively!) | Baked motion exact; colliders move rigidly with visual links |
| **Mode B — Hierarchical Pivoted / `Skeleton3D` (Phase 2 extension)** | Nested `base → turret → arm` with Sculta `pivot((x,y,z))` local origins & **parent-relative** local rotation tracks | Multi-DoF machines (`stilt`, `quadruped`, `spider`, turrets, cranes) | **YES!** Via `AnimationTree` (`AnimationNodeAdd2` / `AnimationNodeBlendTree`) or direct joint angle writes | **YES!** Full `LookAtModifier3D` (live pistons!), `IKModifier3D` (4.6+), `SpringBoneSimulator3D` (4.4+ jiggle!) |

- **Soft-Goods (`backpacks`) Path:** Bypass BoneDry's `8`-morph cloth cap (`glb_export.rs:453-485`) with a pure Python/NumPy glTF morph-target packer writing arbitrary `targets` (`zip_01..12`, `slack`, `pocket_fill`) + bone weights (`roll` 67-bone Archimedean spiral) + enforcing `requires: {"roll": 1.0}` dependencies inside `AnyMachineController`.

### 5.5 Blender-Free Generated-Mesh Preprocessor (`Meshy` / `Tripo`)

All four measurement/verification algorithms in AnyMachine Mode 3 translate cleanly to standalone Python (`numpy` + `Pillow` + `trimesh`/`scipy`, zero `bpy`):
- Embedded JPEG/WebP → PNG conversion + `<= 2048 px` cap.
- Exact UV-seam welding (`2e-4 m`) + texture neutrality strap stripping (`max(rgb)-min(rgb) < 0.07`).
- 2D YZ PCA + weighted linear regression (`laptop`), quadrant Z-binning (`quadruped`), `200×200` morphological occupancy grid + 5-ray upper-hemisphere visibility (`spider`).
- Post-rig verification: 5-ray majority-vote ray-parity soft-goods test (`4.0 mm` tol), rolling-ball foot-slip (`0.014 mm/stance`), half-frame subframe sampling, and bidirectional `KDTree` symmetric vertex-cloud distance.

### 5.6 Three-Tier Visual Critique Loop

1. **Tier 0 (~42 ms, zero GPU):** `sculta eval --render quad --draw blueprint.svg --critique` — rapid silhouette & dimension iteration.
2. **Tier 1 (~235 ms, CPU OpenPBR + AgX):** `jolteon render --mode fast --tone agx --sheet 4view --strict` — verifies lighting, framing, albedo exposure (`Y_p50`, `black%`, `blown%`, `nan=0`), composited side-by-side against `fal.run` reference sheets via Pillow. For rigid motion endpoints, replay `pose_code()` from checkpoint `rest`. *(Note: `jolteon-mcp` is CPU-only; on RTX/RDNA2+ GPUs exposing `VK_KHR_ray_query`, use `jolteon eval-worker --backend vulkan`.)*
3. **Tier 2 (~756 ms warm, Vulkan Iris Xe):** Godot `4.7.2` live viewport capture (`RenderingServer.frame_post_draw`) — engine-truth proof of final shaders, shadows, animation poses, and collisions.

---

## 6. Blending Godot `4.7.2-stable` (with `4.8 RC2` Gates)

### 6.1 Mandatory Asset Ingestion & Hygiene Rules

- **Version gate first:** Always read `config/features` in `project.godot` before editing (`4.7`, `Forward Plus` / `GL Compatibility`).
- **Format:** Binary glTF 2.0 (`.glb`), `+Y` up, `-Z` forward, `1 unit = 1 m`.
- **Collision suffix rule (Godot 4.6/4.7 bug `#115869`):** Attach `-convcolonly` / `-colonly` / `-col` strictly to the **glTF `node.name`**, NEVER to `mesh.name`. Because `Sculta-Pipe` forbids hyphens in identifiers (`grammar/sculta_pipe.gbnf:40`), keep clean underscore names (`base`, `turret`, `arm`) in `.sculta` and let `sdc_splice.py` rename `UCX_<owner>_<idx>` → `<owner>_col_<idx>-convcolonly` while resetting `meshes[i].name` to `<owner>_col_<idx>_mesh`.
- **Loop suffix:** BoneDry's `.godot.glb` does *not* append `-loop`; `sdc_splice.py` appends `-loop` to cyclic clips (verified live: `patrol-loop` imports as `patrol` with `Animation.LOOP_LINEAR == 1`).
- **glTF `extras`:** Godot preserves `node.extras` natively via `node.get_meta("extras")` (verified live on `TurretHinge`).
- **`.uid` sidecars (Godot 4.4+):** Move/delete `.uid` files alongside assets (Godot resolves `uid://` before `path=`). Never commit `**/.godot/` or `.godot/export_credentials.cfg`; **do** commit `export_presets.cfg`, `.import`, and `.uid`.
- **`.tscn format=3`:** Omit `load_steps=` on hand/agent-authored 4.6/4.7 scenes and preserve numeric `unique_id=<int>` per node.
- **Wrapping imported GLBs:** Never edit imported GLB internals directly — wrap in a **New Inherited Scene** or automate via **`@tool extends EditorScenePostImport` (`_post_import(scene)`)**.

### 6.2 Jolt Physics 3D Considerations (Default in 4.6/4.7)

- **Upgrade animated link colliders to `AnimatableBody3D`:** Godot's `-convcolonly` creates `StaticBody3D` nodes. They move cleanly with animated parent meshes, *but* to push resting `RigidBody3D` objects with proper velocity transfer under Jolt 3D, add an `EditorScenePostImport` pass replacing `StaticBody3D` children of animated links with `AnimatableBody3D` (`sync_to_physics = false` for `AnimationPlayer` `physics` callback mode) and assigning explicit collision layers/masks.
- **Key Jolt 3D divergences from legacy GodotPhysics:** `face_index` returns `-1` unless explicitly enabled; single-body joints bind `node_b` (not `node_a`); joint soft-limits are ignored; kinematic-vs-static/kinematic contacts are suppressed unless enabled; convex collision margins shrink slightly; `Area3D` detects `SoftBody3D`; `WorldBoundaryShape3D` is finite with **flipped `plane.d` sign in 4.7**.

### 6.3 Unified Agent Skills (`agentskills.io`) & MCP Control Plane

Adopt a **two-layer agent architecture** keeping base context under ~2,000 schema tokens via progressive disclosure:

1. **Layer 1 — Canonical `skills/` (symlinked to `.agents/skills/` and `.claude/skills/`):**
   - Start with `gamedev-skills/awesome-gamedev-agent-skills` (`★13,869`, `Apache-2.0`, pushed `2026-12-07` — Master Router + 16 specialized Godot 4 sub-skills).
   - Add **5 SDC Asset-Pipeline Sub-Skills** routed by the exact same Master Router:
     - `sdc-cad-sculta` (parametric `.sculta` authoring, clearance, pivots, mechanical lint)
     - `sdc-condition-hullyeah` (repair, JPEG→PNG prep, exploded UV/ORM bake, `UCX_*` hulls)
     - `sdc-rig-bonedry` (rigid joints, `piston()`, locked-joint rule, swept CCD, GVB skinning)
     - `sdc-lookdev-jolteon` (OpenPBR `fast`/`pt`, AgX, reference-sheet comparison, `--strict` oracle)
     - `sdc-anymachine-bridge` (`0..1` `seek(t)` contract, `sdc_splice.py`, soft-goods morphs, Tier-2 Cycles bake gate)
2. **Layer 2 — Dual-Mode Execution Control Plane (Live-Verified Repos):**
   - **Asset Plane (1 MCP tool total!):** Extend `sculta/examples/goal-planner/gateway.py` (`achieve` tool) with `sdc_splice`, `godot_verify`, and opt-in `blender_bake` producers — yielding SHA-256 caching, backward dependency planning, typed `kind`/`requires` handoffs, and atomic rollback in **one tool schema** instead of 16+ raw schemas.
   - **Godot Editor Plane (pick one live bridge + keep zero-plugin headless fallback):**

| Godot Bridge | Stars (`2026-12-08`) | License | Last Push | Strengths / Caveats |
|---|---:|---|---|---|
| [`hi-godot/godot-ai`](https://github.com/hi-godot/godot-ai) | **`3,973`** | `MIT` | `2026-12-07` | Turnkey GDScript, 46 tools / 120+ ops, largest community *(verify v4.3.1+ TLS cert fix)* |
| [`NPGameDev/godot-mcp-server`](https://github.com/NPGameDev/godot-mcp-server) | `19` | Check file | `2026-11-22` | 150+ ops, lazy `discover_tools` (low token overhead), multi-worktree discovery, C# + GDScript |
| [`spardanviro/GodotCli`](https://github.com/spardanviro/GodotCli) | `13` | `Apache-2.0` | `2026-10-29` | 72 undo-safe ops, transactional rollback, runtime steering/breakpoints, file-guard hooks, `@tool` approval |
| **Headless CLI (zero plugin)** | Built-in | `MIT` | `4.7.2` | `godot --editor --headless --lsp-port 6005 --dap-port 6006 --path .` — deterministic CI baseline (always keep!) |

### 6.4 Unified Verification Gate, Parallel Worktrees & Export Rules

- **Combined 8-Gate CI Check:**
  1. `sculta lint --strict --profile mechanical` (`NM=0, B=0`, no unexpected intersections)
  2. `hullyeah eval --strict` (watertight, UV overlap `= 0`, baked maps present, hulls generated)
  3. `bonedry eval --strict` (explicit swept CCD, loop residuals, foot slide, un-actuated joints locked)
  4. `sdc_splice.py` structural audit (header, NaN-free floats, `#115869` mesh-name clean, `extras.anymachine` valid)
  5. Static Godot check: `gdlint` / `gdstyle` + `.tscn`/`.tres`/`res://`/`uid://` validator
  6. `godot --headless --path . --import`
  7. Autoload-safe `SceneTree` compile-all + lazy shader check (`shader.get_shader_uniform_list()`) + smoke run grepping **`^ *(SCRIPT ERROR|ERROR):`** (critical because Godot exits `0` on script errors!) + GUT (`v9.7.1`) / GdUnit4 (`v6.2.3`/`v7`) asserting exit codes & non-zero XML executed count
  8. Visual proof via `DISPLAY=:0` (or `xvfb-run` in CI) + `RenderingServer.frame_post_draw` wrapped in `timeout` *(never use `--headless` dummy renderer for images, and avoid `--write-movie` on `4.7.2` headless due to reported segfaults)*.
- **Parallel Multi-Agent Isolation (Ziva pattern):** Dedicated Git worktree per agent, pre-seed `.godot/` cache copy, untracked `override.cfg` setting unique `custom_user_dir_name`, verify + capture before merging.
- **Godot `4.8 RC2` Forward Gates (Dec 4, 2026):** Keep C# at `.NET 10.0` (if used), never leave standalone string-literal comments in GDScript, never inherit a script's own inner class; note `4.8` brings GDType (`1.6×` property speed), native `Trail3D`, directional SSCS, and Compatibility-renderer decals. Also remember `4.7` rules: `inference_on_variant` defaults to error, GDScript traits are not shipped yet, single-element `Packed*Array` writes skip setters, overridden methods inherit parent return types, Reverse-Z depth math, and bare `@rpc` is `("authority", "call_remote", "unreliable", 0)`.
- **Export / Web Targets:** Enable Shader Baker (`4.5+`, up to `20×` faster startup); smoke-test `--export-pack` + `--main-pack`. For Web exports: **Compatibility (WebGL2) only**, **no official C# Web export**, keep `variant/thread_support=false` unless serving COOP/COEP headers, and watch the `~39.5 MB` uncompressed `index.wasm` ceiling.

---

## 7. Live Prototype Empirical Verification Results

We built and executed a complete **3-part, 2-DoF articulated turret-boom assembly** (`base`, `turret`, `arm`, designed with coaxial barrel + disjoint axial-slab clearances: `2.0 mm` vertical yaw gap, `2.5 mm` radial bore clearance, `3.0 mm` axial clevis gap per side, `8.0 mm` barrel-to-hub clearance) through **all five engines** with zero manual intervention.

- **Reproduce in one command:** `python3 prototype/run_pipeline.py`
- **Tracked prototype sources:**
  - [turret_hinge.sculta](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/assets/turret_hinge.sculta) · [yaw_param.bd](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/assets/yaw_param.bd) · [pitch_param.bd](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/assets/pitch_param.bd) · [patrol.bd](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/assets/patrol.bd) · [turret_hinge_manifest.json](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/assets/turret_hinge_manifest.json)
  - [sdc_splice.py](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/scripts/sdc_splice.py) · [run_pipeline.py](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/run_pipeline.py)
  - [project.godot](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/godot_app/project.godot) · [anymachine_controller.gd](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/godot_app/scripts/anymachine_controller.gd) · [verify_scene.gd](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/godot_app/scripts/verify_scene.gd) · [capture_frame.gd](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/godot_app/scripts/capture_frame.gd)
- **Generated visual outputs (gitignored `prototype/build/`, visually inspected via `read_file`):**
  - [01_sculta_quad.png](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/build/01_sculta_quad.png) · [01_blueprint.svg](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/build/01_blueprint.svg) · [02_jolteon_4view.png](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/build/02_jolteon_4view.png)
  - [04_godot_rest.png](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/build/04_godot_rest.png) · [04_godot_pitched.png](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/build/04_godot_pitched.png) · [04_godot_yawed.png](file:///home/zerox/Dev/hq/projects/SDC%20Game%20Engine/prototype/build/04_godot_yawed.png)

### 7.1 Measured Wall-Clock Timings (Intel Iris Xe Linux Laptop)

| Stage | Engine / Tool | Wall-Clock (`ms`) | Engine Core (`ms`) | Output Size | Key Verified Metric |
|---|---|---:|---:|---:|---|
| *Baseline reference* | *Blender `5.3.0` empty startup* | *`2,730.5`* | — | — | *`import bpy; print('ok')` only!* |
| 1. Parametric CAD + lint + quad PNG + SVG | `sculta 0.4.6` | **`42.4`** | `33.8` | `70.2 KB` GLB | `3` parts, `2,224` tris, `WT=ok`, `NM=0`, `B=0`, `lint.clean=true` |
| 1b. Pivot preservation check | `sculta 0.4.6` | `35.1` | — | `70.3 KB` GLB | Exact Y-up `node.translation` preserved (`turret: 0.062`, `arm: 0.132`) |
| 2. Condition + LSCM UV + `512²` bake + hulls | `hullyeah 0.4.0` | **`222.5`** | `173.0` | `454.0 KB` GLB | **`70.9%` UV coverage**, `0` overlaps, `3` PNG maps, **`5` convex hulls** |
| 3a. Rig + swept CCD (`yaw_param`, 25 f) | `bonedry 0.2.0` | **`13.0`** | — | `100.0 KB` GLB | `mass=6.68 kg`, `loop_residual=0.0`, swept CCD pass |
| 3b. Rig + swept CCD (`pitch_param`, 25 f) | `bonedry 0.2.0` | **`40.9`** | — | `100.0 KB` GLB | `25` linear frames, swept CCD pass |
| 3c. Rig + swept CCD (`patrol`, 49 f) | `bonedry 0.2.0` | **`81.0`** | — | `102.2 KB` GLB | Coupled 2-DoF cycle, swept CCD pass |
| 4. Multi-clip splice + Godot normalizer | `sdc_splice.py` | **`38.2`** | — | **`468.0 KB` GLB** | `3` clips, `5` `-convcolonly` nodes, `#115869` clean, `TANGENT` + `TEXCOORD_0` |
| **Subtotal: End-to-End Game-Ready GLB** | **Stages 1 + 2 + 3 + 4** | **`438.1`** | — | **`468.0 KB`** | **`6.2×` faster than Blender's empty startup!** |
| 5. OpenPBR AgX `640×640` 4-view render | `jolteon 0.1.0` (`cpu:fast`) | **`234.9`** | `83.0` | `417.4 KB` PNG | **`strict=PASS`**, `nan=0`, `black=0%`, `blown=0%`, `100%` converged |
| 6. Godot headless asset import | `godot 4.7.2` | `2,572.6`\* | — | `.godot/` cache | `5` `StaticBody3D` + `5` `ConvexPolygonShape3D` (`base:2, turret:2, arm:1`) |
| 7. Godot headless kinematics & lint verify | `godot 4.7.2` | **`186.9`** | — | JSON | **`ok: true`**, `0` `ERROR:`/`SCRIPT ERROR:`, `gdlint` `0` issues |
| 8. Godot Vulkan hardware 3-pose capture | `godot 4.7.2` (`:0`) | **`756.3`**† | — | `3× ~69 KB` PNG | Rest, `pitch=0.8`, `yaw=0.5` visually verified |

\* First cold `--import` was `4,145.3 ms`; incremental re-import `2,572.6 ms`.  
† First Vulkan shader-cache compilation was `4,689.2 ms`; warm capture `756.3 ms`.

### 7.2 Five Real Engineering Bugs Caught & Solved Live

1. **BoneDry XPBD Off-Axis Joint Drift (Critical Precision Finding!):**
   - When `yaw_param.bd` actuated `yaw` (`0→120°`) while leaving child hinge `pitch` *un-actuated*, BoneDry's XPBD solver drifted `arm` off-axis by **`0.9311°`**, shifting the tip `+3.6 mm` in `Y` (`0.132 → 0.1356 m`) — **failing** AnyMachine's strict `2.0 mm` motion tolerance!
   - **Fix verified:** Explicitly locking un-actuated sibling/child joints (`| actuate("pitch", from=0, to=0, ease="linear")`) reduced `turret` tilt `17×` (`0.0135° → 0.0008°`) and `arm` tilt **`31×` (`0.9311° → 0.0300°`)**, locking `yaw_0.5_tip = [0.1096, 0.1320, -0.1896]` (`0.14 mm` error vs theoretical) and `yaw_1_tip = [-0.1093, 0.1320, -0.1898]` (`0.22 mm` error), with `pitch_1_tip = [0.0567, 0.3435, 0.0]` (`0.00 mm` at 4 decimals) and `yaw_clamp_err_m = 0.0` at `-0.3` / `1.4`.
2. **`bonedry --in` Script Binding:** Unlike `stack.py` (which pre-binds `assembly`), standalone `bonedry eval --in <file.glb>` requires `assembly = load("-")` inside the `.bd` script.
3. **Godot `SceneTree._initialize()` Tree Timing:** Reading `Node3D.global_transform` synchronously inside `_initialize()` emits `Condition "!is_inside_tree()" is true` and returns identity `Transform3D()`. Deferring checks via `call_deferred` + `await process_frame` eliminates the error cleanly.
4. **Live Proof of `-loop` Stripping & `extras` Survival:** `"patrol-loop"` imported as `"patrol"` with `loop_mode = 1` (`Animation.LOOP_LINEAR`), while `"yaw_param"` and `"pitch_param"` stayed `loop_mode = 0`. `root.extras.anymachine` survived intact via `node.get_meta("extras")` on `TurretHinge`.
5. **Live Proof of `#115869`-Safe Collision Generation:** Placing `-convcolonly` strictly on glTF node names (with clean `_mesh` mesh names) generated all `5` `StaticBody3D` + `ConvexPolygonShape3D` colliders parented directly under their moving animated `MeshInstance3D` nodes.

---

## 8. Quality-First Phased Roadmap, Risks & Open Decisions

### 8.1 Implementation Roadmap

| Phase | Deliverable | Exit Criterion |
|---|---|---|
| **Phase 0 — Toolchain Pinning & Scaffolding** | Pin exact commit SHAs for `sculta`, `hullyeah`, `bonedry`, `jolteon`; bootstrap build script (`tools/setup.sh`); install `skills/` (`awesome-gamedev-agent-skills` + 5 SDC sub-skills); install optional Godot `4.7.2` export templates & `gdstyle`. | Clean single-command rebuild & zero drift across machines. |
| **Phase 1 — Production Asset Bridge (`sdc-pipe`)** | Package `sdc_splice.py` into a tested CLI supporting **both Mode A (flat baked) and Mode B (hierarchical pivoted / `Skeleton3D` parent-relative tracks)**, exploded-assembly AO baking, Meshy/Tripo JPEG/WebP→PNG preprocessor, and `EditorScenePostImport` (`AnimatableBody3D` upgrade + physics layer tagging). | Automated `unittest` + Godot headless verification passing on 1 static prop, 1 multi-DoF turret, and 1 hydraulic piston rig. |
| **Phase 2 — Unified Goal Planner MCP + Godot Bridge** | Extend `goal-planner/gateway.py` (`achieve`) with `sdc_splice`, `godot_verify`, `godot_capture`, reference-sheet side-by-side compositor, and opt-in `blender_bake` producers. Wire chosen live Godot editor bridge (`godot-ai` / `godot-mcp-server` / `GodotCli`). | Single prompt builds, textures, rigs, renders side-by-side vs reference, imports to Godot, passes 8-gate CI, and returns live screenshots with SHA-256 cache hits on revision. |
| **Phase 3 — Material & Hero Quality Stack** | Build Godot 4 triplanar weathering `ShaderMaterial` + `hypbr` tile library + offscreen Vulkan `SubViewport` UV baker (`2048²`/`4096²`). Optionally lift `hullyeah` `1024²` CPU bake clamp (`bake.rs:332`). Wire opt-in Blender `5.3.0` Cycles Tier-2 hero baker (`lo.glb` + `hi.glb`). | Side-by-side visual quality parity benchmark against an AnyMachine `hardsurface` prop (`xmas_tree` or `lighting` kit). |
| **Phase 4 — Full Mode 3 (GenAI + Soft Goods) & Benchmark** | Port Python/NumPy measurement (`laptop`, `quadruped`, `spider`), 5-ray parity checker, rolling-ball foot-slip checker, and direct glTF morph-target emitter (`zip_path`, `fill`, `roll` 67-bone spiral). Re-implement a scaled `stilt`-class hydraulic walker slice to validate 50+ parts & actuators. | End-to-end automated rebuild passing `<= 2.0 mm` motion accuracy and `0` swept collisions inside Godot 4.7.2 Jolt. |

### 8.2 Key Risks & Mitigations

- **High upstream churn:** All four `wrong-nebula` repos received commits between `2026-12-05` and `2026-12-08`. **Mitigation:** Pin exact SHAs (`badf9ba`, `a2cc208`, `5813da5`, `bc350ee`) and gate upgrades behind `run_pipeline.py` regression tests.
- **GPLv3 contamination risk (`sculta`):** **Mitigation:** Enforce an architectural boundary test — never add `sculta-*` to any workspace `Cargo.toml`; communicate strictly via subprocess stdio/files.
- **Simultaneous multi-parameter blending in Mode A:** Flat world-space clips cannot blend simultaneously. **Mitigation:** Prioritize Mode B (hierarchical pivoted local tracks + Godot `AnimationTree`) in Phase 1.
- **Coupled soft-goods drift (`fill` + `lid`):** Proven limitation even inside AnyMachine's Blender repo (`rucksack`/`daypack`). **Mitigation:** Support runtime `requires` gating in `AnyMachineController` and Godot `SkeletonModifier3D` drape/spring resolution for hero soft goods.
- **Linux `hullyeah` `1024²` bake ceiling & no JPEG import:** **Mitigation:** Mandatory PNG pre-converter + Godot Vulkan `SubViewport` baker / opt-in Blender `5.3.0` Cycles Tier-2 baker.

### 8.3 Open Decisions Needed Before Phase 1

1. **Baking Tier Posture:** Should we implement **Option C** (Pure-Rust Tier-1 + Godot weathering shaders + opt-in headless Blender `5.3.0` Cycles hero baker for `4096²` props), or stay **100% Blender-free** (Option B + Godot Vulkan `SubViewport` baker + lifting `hullyeah`'s MIT `1024²` clamp)?
2. **Primary Godot Live Editor Bridge:** Prefer **`hi-godot/godot-ai`** (`★3,973`, `MIT`, turnkey GDScript), **`NPGameDev/godot-mcp-server`** (lazy `discover_tools`, multi-worktree, C#+GDScript), **`spardanviro/GodotCli`** (Apache-2.0, transactional rollback & hooks), or **headless CLI-only** first?
3. **Target Game Genre / First Vertical Slice:** Static hard-surface props, articulated vehicles/mechs (`stilt`-style), generated-mesh interactive objects (`laptop`/`backpacks`), or a full playable 3D demo level (in which case we can also evaluate `wrong-nebula/caulker`)?
4. **Godot Scripting Stack:** **GDScript-only** (Web-export friendly, zero `.NET 10` friction) vs **GDScript + C#**?
5. **Licensing Goal for SDC Game Engine:** Will SDC itself be **MIT / open-source** or **proprietary / commercial**? *(Both are safe as long as `sculta` stays an out-of-process CLI/MCP tool.)*
