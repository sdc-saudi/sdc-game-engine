---
name: sdc-router
description: >
  Master router and execution workflow for SDC Game Engine projects (Godot 4.7.2-stable baseline,
  4.8 RC2 forward gates, and the pure-Rust 3D asset pipeline: sculta, hullyeah, bonedry, jolteon,
  plus opt-in Blender 5.3 Cycles Tier-2 baking). Use whenever working on project.godot, .tscn,
  .tres, .gd, .cs, .gdshader, .sculta, .bd, manifest.json (anymachine.sdc/v1), or sdc / sdc-mcp
  tasks. Do NOT use for Unity, Unreal, or legacy Godot 3.x projects unless migrating to Godot 4.
license: MIT
compatibility: Requires Godot 4.7+, Python 3.12+, Pillow, and pinned pure-Rust tools in tools/bin/.
metadata:
  godot_baseline: "4.7.2-stable"
  upcoming_rc_gate: "4.8-rc2"
  mcp_tools: "achieve,inspect,rollback"
---

# SDC Game Engine — Master Router

Follow **three-stage progressive disclosure**: read this router first, load only **2–3 matching
sub-skills** per task, and run deterministic CLI scripts rather than guessing engine state.

## Step 1 — Fingerprint Workspace & Control Plane

1. **Godot project (`project.godot`):** run `uv run sdc verify <project_dir> --static-only --json`
   to extract `config/features` (minor version + renderer), `rendering_method.web`,
   `3d/physics_engine` (`Jolt Physics`), autoloads, C# `.csproj` TFMs, and export presets.
2. **Bridge mode:** run `uv run sdc bridge status <project_dir>`.
   - If a live Godot editor is connected via `gdcli` (`gd 0.4.2`): route scene/node mutations
     through `gd` (`GdCliBridge`) — **NEVER** edit open `.tscn`, `.tres`, or `project.godot`
     files directly on disk behind the editor.
   - If offline / CI: use `HeadlessBridge` (zero-plugin CLI + LSP `6005` / DAP `6006`).
3. **Asset bundles (`assets/<id>/manifest.json`):** confirm `schema == "anymachine.sdc/v1"`.
   Use `sdc build` / `sdc inspect` / `sdc rollback` or the 3 `sdc-mcp` tools (`achieve`,
   `inspect`, `rollback`).

## Step 2 — Select 2–3 Sub-Skills

| Task Domain | Skill Directory |
|---|---|
| Parametric `.sculta` CAD geometry, clearances, bevels, pivots | `skills/sdc-cad-sculta` |
| Mesh repair, UV pack, PNG guard, isolated self-AO, `UCX_*` hulls | `skills/sdc-condition-hullyeah` |
| Mechanical/character rigging, pistons, swept CCD, `0..1` clips | `skills/sdc-rig-bonedry` |
| Headless OpenPBR AgX previews & Tier-2 `--tier hero` Cycles bake | `skills/sdc-lookdev-jolteon` |
| `anymachine.sdc/v1`, Mode A/B splicing, `bones[]`, `#115869`, MCP | `skills/sdc-anymachine-bridge` |
| Dual-mode `gdcli` / headless LSP+DAP bridge, verification, export | `skills/sdc-godot-bridge` |
| Godot 4 engine domains (16 vendored Apache-2.0 skills) | `skills/godot-*` |

### Scripting & Platform Routing Rules
- **GDScript-first default:** Author strictly typed GDScript 2.0 (`inference_on_variant` safe,
  explicit return types, `#`/`##` comments only).
- **WebGL2 / HTML5 target:** **Hard-block C#** (`.cs`/`.csproj`) — Godot 4.7/4.8 has no official
  C# Web export. Enforce `gl_compatibility`, `variant/thread_support=false`, and
  `index.wasm <= 42.0 MB` uncompressed (also logging gzipped size).
- **Gated C# (`skills/godot-csharp`):** Desktop/compute modules only. Enforce `.NET 8/9` on
  `4.7.x` and **`.NET 10.0+`** on `4.8+`.

## Step 3 — Mandatory Verification & License Gates

- Never link or copy GPL code from `repos/sculta/` or Blender — both execute strictly as external
  OS subprocesses. Run `python3 scripts/check_license_boundary.py --check-local-repos` after core
  orchestrator changes.
- Before marking any Godot task complete, run `uv run sdc verify <project_dir>` (which checks
  static graph, 4.8 RC2 gates, `gdlint`, `--import`, autoload-safe compile-all, conditional
  `dotnet build`, lazy shader compilation, log-grepped smoke run, and `tests/test_*.gd`).
- Remember **Godot exits `0` on script errors** — always verify `error_lines` is empty.
