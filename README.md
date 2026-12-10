# SDC Game Engine

**MIT-licensed**, AI-native modular 3D asset and game production pipeline unifying:

1. **AnyMachine methodology** — declarative asset bundles (`PARTS.md` + `geometry.sculta` + `manifest.json`), `0.0..1.0` linear `seek(t)` (`1.0 s @ 24 fps`) glTF parameters, coaxial non-clipping clearances, and strict kinematic tolerances.
2. **Pure-Rust 3D worker stack** — parametric B-rep/CSG CAD (`sculta`), mesh conditioning/UV/PBR/hull baking (`hullyeah`), rigid kinematics & swept-collision linting (`bonedry --strict`), and headless OpenPBR look-dev (`jolteon`), plus an opt-in **Tier-2 Blender `5.3.0` Cycles** hero baker (`--tier hero` / `--cycles`).
3. **Godot `4.7.2-stable` runtime & control plane** — Jolt Physics 3D, hierarchical Mode B `Skeleton3D` with simultaneous bone-filtered `AnimationTree` blending, dual `Forward Plus` + `GL Compatibility` (WebGL2) rendering, dual-mode `GodotBridge` (`@spardanviro/gdcli` live editor + zero-plugin headless LSP/DAP fallback), and **24 modular agent skills** (`8` MIT SDC incl. `sdc-visual-polish` + `16` Apache-2.0 Godot) driving a structured **Two-Pass Workflow** (`Pass 1 -> sdc verify -> Pass 2 visual polish -> sdc export`).

---

## Showcase: 8x8 (Built End-to-End with SDC Game Engine)

[**8x8**](https://github.com/sdc-saudi/8x8) is a playable 3D Demolition Derby & King-of-the-Flatbed arena game built end-to-end with **SDC Game Engine** using the **Two-Pass Workflow** (`Pass 1 -> sdc verify -> Pass 2 sdc-visual-polish -> sdc export`):

[![8x8 Hero Car Close-Up — Click to Watch 1080p Cinematic Trailer](docs/showcase/8x8_hero.jpg)](https://github.com/sdc-saudi/8x8/releases/download/v0.1.0/8x8_trailer_1080p.mp4)

> **▶ [Watch 1080p Cinematic Trailer (`8x8_trailer_1080p.mp4`)](https://github.com/sdc-saudi/8x8/releases/download/v0.1.0/8x8_trailer_1080p.mp4)** · **[Source Repository (`sdc-saudi/8x8`)](https://github.com/sdc-saudi/8x8)** · **[Playable WebGL2 Release (`v0.1.0`)](https://github.com/sdc-saudi/8x8/releases/tag/v0.1.0)**

| King-of-the-Flatbed Brawl (Jolt 3D + AI Bots) | Stadium Overview (Horizon Framing & Arena Scale) |
|---|---|
| ![8x8 Flatbed Brawl Action](docs/showcase/8x8_brawl.jpg) | ![8x8 Stadium Wide Overview](docs/showcase/8x8_stadium.jpg) |

**Technical Highlights:**
- **Pure-Rust Parametric CAD (`sculta`) + Conditioning (`hullyeah`) + Tier-2 Blender Cycles Hero Bakes:** Unified chamfered vehicle chassis, external tubular roll cages, exposed superchargers, recessed lighting, articulated stadium crane, and baked isolated per-part AO.
- **Mode-B `Skeleton3D` Rigs (`bonedry` + `splice.py`):** Articulated wheels, suspension/rigging, and mechanical arena fixtures wired cleanly into Godot `4.7.2-stable`.
- **Jolt Physics 3D + AI Derby Bots + Single-Threaded WebGL2 Export:** Full rigid-body demolition physics, autonomous rival bots contesting the moving flatbed deck, dual-renderer (`Forward Plus` + `GL Compatibility`) lighting/emissive parity, and a zero-COOP/COEP browser build.

---

## Architecture at a Glance

```text
assets/<id>/{PARTS.md, geometry.sculta, manifest.json}
        │
        ▼  SHA-256 content-addressed DAG (planner.py · atomic rN/ + rollback)
  [1] sculta      (GPL-3.0-or-later, strict OS subprocess)  → 01_cad.glb + quad PNG + SVG
  [2] hullyeah    (MIT/Apache-2.0, PNG-only texture guard)  → 02_visual.glb (isolated per-part AO + UCX hulls)
  [2b] blender*   (opt-in --tier hero, OS subprocess only)  → 02_visual_hero.glb (up to 4096² Cycles, isolated AO)
  [3] bonedry     (MIT/Apache-2.0, forced --strict + locks) → motion/*.glb (swept-collision linted)
  [4] splice.py   (clean-room MIT Mode A flat / Mode B skel)→ 03_<id>_godot.glb (analytical dual-aim pistons, #115869 clean)
  [5] jolteon     (MIT, headless OpenPBR preview sheet)     → 04_jolteon_preview.png
        │
        ▼  Godot 4.7.2-stable (Jolt Physics 3D · Forward Plus / WebGL2)
  post_import_anymachine.gd (AnimatableBody3D upgrade) + anymachine_rig.gd (Blend2 bones[] filter)
  + sdc_weathering.gdshader (dual Forward+ / GL Compatibility triplanar PBR weathering)
```

---

## Quickstart

### Prerequisites
- Linux `x86_64`, Rust toolchain (`cargo`), `uv` (Python 3.12+ / `.venv`), Node.js (for `@spardanviro/gdcli`), `godot` `4.7.2-stable` on `PATH`
- Optional: `blender` `5.3.0` (for `--tier hero` Cycles baking), `gdlint` (GDScript linting), `.NET 8/9` SDK (or `.NET 10+` on Godot `4.8+` for gated desktop C# modules)

### Standalone Install (Linux, Windows 11, macOS — No Rust Compiler Required)

```bash
# Install globally as an isolated CLI/MCP tool (MIT wheel + Apache-2.0 skills, < 1 MB)
uv tool install https://github.com/sdc-saudi/sdc-game-engine/releases/download/v0.1.2/sdc_game_engine-0.1.2-py3-none-any.whl

# Fetch SHA-256-verified worker binaries into ~/.sdc/bin (static linux-musl / Windows MSVC / macOS arm64)
# `sculta` (GPL-3.0-or-later) is downloaded as a separate archive or `--sculta-mode wasm` shim
sdc setup --with-gdcli --with-godot-templates
sdc doctor

# Scaffold a new Godot 4.7.2-stable project (24 skills, .mcp.json, opencode.json, starter_beacon)
sdc init my_godot_game
cd my_godot_game
sdc build starter_beacon --out-glb assets/starter_beacon.glb
sdc verify .
```

**Agent Two-Pass Loop (`sdc-router` + `sdc-visual-polish`):**
1. **Pass 1 (Functional Playable Loop):** Build watertight assets (`sdc build`), wire Jolt 3D physics, gameplay, and UI, and pass `sdc verify .` (`0` errors, plus non-blocking `[INFO]` visual/UI advisories).
2. **Pass 2 (Visual Critique & Game-Feel Polish):** Load `skills/sdc-visual-polish` to audit silhouette fidelity, lighting/emissive & WebGL2 (`GL Compatibility`) parity, intentional spatial framing, and responsive HUD bounds, run one focused polish iteration, re-verify with `sdc verify .`, then ship via `sdc export`.

### 1. From-Source Maintainer Bootstrap (No `sudo`)

```bash
# Cross-platform via Python CLI (Linux / Windows 11 / macOS)
uv sync
uv run sdc setup --from-source --sculta-mode source --with-gdcli

# Or legacy POSIX bash script (writes into gitignored repos/ & tools/bin/)
bash scripts/setup_toolchain.sh --jobs=4 --with-gdcli --with-skills
bash scripts/setup_toolchain.sh --skip-build --with-godot-templates

uv run sdc doctor
```

### 2. Build Assets via `sdc build` (SHA-256 Cached DAG)

```bash
# Build upgraded 8-part articulated hero turret (Tier-1 sub-second Rust default)
uv run sdc build hero_turret --out-glb games/arena_slice/assets/hero_turret.glb

# Opt-in Tier-2 Cycles hero bake (supersampled downsample, per-part isolated AO)
uv run sdc build hero_turret --tier hero --hero-res 2048 --hero-downsample 1024 --hero-spp 24

# Build all 5 static arena kit props
for p in floor_deck cover_barricade perimeter_pylon floodlight target_crate; do
  uv run sdc build "kit_arena/${p}" --out-glb "games/arena_slice/assets/${p}.glb"
done

# Inspect receipts, revision history, rollback, or soft-prune to artifacts/_trash/
uv run sdc inspect hero_turret --history
uv run sdc rollback hero_turret --to 1
uv run sdc clean hero_turret --keep-revisions 3        # dry-run; add --apply to move to _trash/
```

### 3. Play & Verify the Vertical Slice (`games/arena_slice/`)

```bash
# Run playable firing-range arena (Vulkan Forward Plus default)
godot --path games/arena_slice

# Run under OpenGL3 GL Compatibility (WebGL2 visual parity)
godot --path games/arena_slice --rendering-driver opengl3 --rendering-method gl_compatibility

# Full deterministic verification gate (static + 4.8 RC2 checks, gdlint, import, scripts, shaders, smoke, tests)
uv run sdc verify games/arena_slice
```

**Arena Controls:** `WASD` / Arrow keys aim (`yaw` & `pitch`, simultaneously driving twin coaxial hydraulic pistons), `Space` fire (recoil slider impulse + muzzle flash + Jolt raycast knockback), `C` cycle 3 cameras (*Over-Shoulder*, *Arena Overview*, *Piston Close-Up*), `P` toggle `patrol-loop` cycle, `R` reset arena & stacked crates, or drag live `YAW` / `PITCH` / `RECOIL` sliders in the HUD.

### 4. Export Desktop & WebGL2 Builds

```bash
# Zero-template .pck pack + --main-pack headless smoke test
uv run sdc export games/arena_slice "Linux" exports/arena_slice.pck --mode pack --smoke-pack

# Linux x86_64 release binary
uv run sdc export games/arena_slice "Linux" exports/linux/sdc_arena_slice.x86_64 --mode release

# Single-threaded WebGL2 release (variant/thread_support=false, <= 42.0 MiB index.wasm gate + gzip log)
uv run sdc export games/arena_slice "Web" exports/web/index.html --mode release
```

### 5. Stdio MCP Server (`sdc-mcp`)

Exposes **3 canonical JSON-RPC 2.0 tools** over newline-delimited stdio (`uv run sdc mcp` or `uv run sdc-mcp`):
- `achieve` — backward-chaining SHA-256 DAG planner with atomic `rN/` commit, optimistic `expected_revision` locking, failed-attempt preservation (`failed/rN_<ts>/error.json`), and live in-memory `overrides`.
- `inspect` — reads committed `receipt.json`, revision history, pipeline catalog, or toolchain `doctor` status.
- `rollback` — atomically switches `current -> r<K>` and updates `state.json`.

### 6. Dual-Mode Godot Bridge (`sdc bridge`)

```bash
uv run sdc bridge status games/arena_slice       # Auto-selects live gdcli (0.4.2) or HeadlessBridge
uv run sdc bridge install games/arena_slice      # Installs Apache-2.0 addons/gdcli into a project
uv run sdc bridge probe-lsp games/arena_slice    # Verifies headless LSP (6005) / DAP (6006)
```

---

## Verified Phase 1 Metrics

Measured on Linux `x86_64` (`12` cores, Intel Iris Xe Mesa `25.2.8`, Godot `4.7.2-stable`, Jolt Physics 3D):

### Pipeline Speed & Caching
| Stage / Flow | Measured |
|---|---|
| Baseline prototype CAD → animated GLB (`prototype/`, untouched) | `438.1 ms` *(vs `2,730.5 ms` empty Blender startup)* |
| All 5 static `kit_arena` props via `sdc build` (cold Tier-1, 512² atlas) | `1,847 ms` total (`298–448 ms` each) |
| Upgraded 8-part `hero_turret` (`5,864` tris, 1024² isolated-part AO, 4 clips) | `3.53 s` visual + `380 ms` motion + `56 ms` splice + `228 ms` preview |
| Warm SHA-256 cache hit (`sdc build` / `--tier hero`) | `4.2 ms` / `5.3 ms` (`REUSED rN`) |
| `sdc verify games/arena_slice` (`--skip-import`, all gates + 90-pose test) | `2.26 s` |

### Articulated Precision & Isolated AO (`hero_turret` + `test_arena_slice.gd`)
| Metric (90 simultaneous `yaw + pitch + recoil` poses, incl. mid-frame) | Result | Gate |
|---|---|---|
| Simultaneous 3-DoF `barrel` FK error | **`0.0361 mm`** | `<= 1.0 mm` |
| Hydraulic piston clevis pin detachment (`hyd_left/right`) | **`0.0000 mm`** | `<= 0.10 mm` |
| Hydraulic piston coaxial radial deviation (incl. mid-frame interp) | **`0.0921 mm`** | `<= 0.25 mm` |
| Piston stroke range / min overlap @ `60°` / bottom gap @ `0°` | **`300.0–441.07 mm`** / **`60.9 mm`** / **`20.0 mm`** | `[295, 450]` / `>= 55` / `>= 18` |
| Isolated-part AO recovery on retracted chrome rods (`pist_rod_l/r`) | **`0.59 → 0.93`** (`+0.34`, `241/255` max ghost removed) | Zero ghost AO |
| Moving `AnimatableBody3D` / `BoneAttachment3D` offset | **`8` bodies / `0.0000 mm`** | `<= 0.10 mm` |
| Live Jolt `RigidBody3D` `target_crate` knockback (28 frames) | **`2.106 m`** (`score: 0 → 150 → 0`) | `>= 0.45 m` |
| Dual-renderer `sdc_weathering.gdshader` active surfaces | **`97` surfaces** (`0` Vulkan / `0` OpenGL3 errors) | Both backends |

### M6 Export Verification (`games/arena_slice/`)
| Export Target | Artifact Size | Export Time | Gate / Smoke |
|---|---|---|---|
| Pack (`--export-pack`) | `1.48 MiB` (`1,550,112 B`) | `2.65 s` | `--main-pack` smoke `297.9 ms`, `0` errors |
| Linux `x86_64` release | `70.11 MiB` binary + `1.48 MiB` `.pck` | `2.60 s` | Live binary `--headless --quit-after 3` `0` errors |
| WebGL2 release (`thread_support=false`) | `index.wasm` **`37.684 MiB`** (`39.51 MB` dec) / **`9.646 MiB` gzip** + `1.48 MiB` `.pck` | `2.67 s` | `<= 42.0 MiB` uncompressed PASS, C# Web hard-block PASS |

---

## Repository Layout

- [`src/sdc_engine/`](src/sdc_engine/) — Clean-room MIT orchestrator (`schema.py`, `planner.py`, `cli.py`, `mcp_server.py`, `config.py`, `glb/`, `ingest/`, `workers/`, `blender_payloads/`, `godot/`, `godot_scripts/`)
- [`assets/hero_turret/`](assets/hero_turret/) — 8-part, 3-DoF articulated defense turret with hollow-bore twin coaxial hydraulic pistons
- [`assets/kit_arena/`](assets/kit_arena/) — 5 static hard-surface kit props (`floor_deck`, `cover_barricade`, `perimeter_pylon`, `floodlight`, `target_crate`)
- [`games/arena_slice/`](games/arena_slice/) — Playable dual-renderer Godot `4.7.2-stable` vertical slice (`scenes/`, `scripts/`, `shaders/sdc_weathering.gdshader`, `tests/`, `export_presets.cfg`)
- [`skills/`](skills/) — 24 canonical agent skills (`8` MIT SDC-native skills: `sdc-router`, `sdc-cad-sculta`, `sdc-condition-hullyeah`, `sdc-rig-bonedry`, `sdc-lookdev-jolteon`, `sdc-anymachine-bridge`, `sdc-godot-bridge`, `sdc-visual-polish` + `16` vendored Apache-2.0 Godot domain skills), symlinked from `.agents/skills` and `.claude/skills`
- [`scripts/`](scripts/) — License isolator (`check_license_boundary.py --check-dist`), skill validator (`verify_skills.py`), maintainer bootstrapper (`setup_toolchain.sh`), M2 verifier
- [`.github/workflows/`](.github/workflows/) — 3-OS CI (`ci.yml`: Ubuntu/Windows/macOS + isolated wheel install smoke) and release matrix (`release.yml`: separate permissive vs GPLv3 `sculta` archives + Corresponding Source tarball + `SHA256SUMS.txt`)
- [`tests/`](tests/) — Pytest unit, Windows symlink-free portability, setup/init, dist-purity & live integration suite
- [`docs/`](docs/) — [`CONTRACTS.md`](docs/CONTRACTS.md), [`PHASE_1_PLAN.md`](docs/PHASE_1_PLAN.md), [`PIPELINE_ARCHITECTURE_RESEARCH.md`](docs/PIPELINE_ARCHITECTURE_RESEARCH.md)
- [`prototype/`](prototype/) — Untouched M0 baseline benchmark (`turret_hinge`, `438.1 ms`)
- [`toolchain.lock.json`](toolchain.lock.json) — Pinned 40-char Git SHAs for all 7 upstream repos & Godot export templates

*(Gitignored local dirs: `repos/`, `tools/`, `artifacts/`, `exports/`, `**/.godot/`, `**/override.cfg`.)*

---

## License & Clean-Room Isolation

- **SDC Game Engine** is licensed under **MIT** ([`LICENSE`](LICENSE)).
- Third-party attributions (`awesome-gamedev-agent-skills` Apache-2.0, `GodotCli` Apache-2.0, `hullyeah`/`bonedry` MIT OR Apache-2.0, `jolteon`/`anymachine` MIT) are tracked in [`NOTICE`](NOTICE).
- **`sculta`** and optional **`blender`** are **`GPL-3.0-or-later`** and executed **strictly as external OS subprocesses** — zero Rust crate linking, zero `bpy` imports inside `src/sdc_engine/`, and zero code copied from `repos/sculta/examples/`. Verify anytime with `python3 scripts/check_license_boundary.py --check-local-repos`. Generated `.glb`/`.png`/`.svg` asset outputs remain unencumbered.

## Verification Suite

```bash
uv run ruff check src tests scripts
gdlint src/sdc_engine/godot_scripts/*.gd games/arena_slice/scripts/*.gd games/arena_slice/tests/*.gd
python3 scripts/verify_skills.py
python3 scripts/check_license_boundary.py --check-local-repos
uv run sdc verify games/arena_slice --skip-import
uv run pytest -q tests
```
