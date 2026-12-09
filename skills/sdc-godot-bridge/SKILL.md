---
name: sdc-godot-bridge
description: >
  Dual-mode Godot 4.7.2 control plane combining `spardanviro/GodotCli` (`gd 0.4.2`, Apache-2.0)
  for live undo-safe editor mutations & debugging with zero-plugin `HeadlessBridge` (CLI + LSP
  6005 / DAP 6006), deterministic `sdc verify`, and `sdc export` (Linux + WebGL2). Use when
  inspecting bridge health, installing `addons/gdcli`, running project verification, debugging
  a running game, or exporting builds. Do NOT use for `.sculta` CAD modeling.
license: MIT
compatibility: Requires Godot 4.7.2+ (`godot`); `gd` (`@spardanviro/gdcli` 0.4.2) in ~/.sdc/bin/ for live mode.
---

# Dual-Mode Godot Control Plane (`sdc-godot-bridge`)

## Abstracted `GodotBridge` (`src/sdc_engine/godot/`)
- **Primary live bridge — `GdCliBridge` (`@spardanviro/gdcli`, Apache-2.0):**
  - Check status: `sdc bridge status <project_dir>` (or `gd --json --project <dir> status`).
  - Install addon: `sdc bridge install <project_dir>` (supports `--dry-run` / `--force`).
  - All 72 commands (`gd command <name> --args '<json>'`) go onto Godot's native **`Ctrl+Z` undo
    stack**. Use `batch` (`atomic: true`) for transactional rollback on failure.
  - **File-guard rule (non-negotiable):** Whenever `is_editor_connected()` is `true`, **NEVER**
    raw-edit `.tscn`, `.tres`, `project.godot`, or `.cfg` files behind the open editor
    (`assert_safe_for_disk_write` raises `FileGuardError`; `GodotCli` also ships hook scripts in
    `repos/GodotCli/plugin/hooks/`).
  - `@tool` scripts, addons, autoloads, C#, and `gd eval` require explicit human Allow approval.
  - Live runtime debugging: `game_input`, `game_breakpoint`, `game_locals`, `game_screenshot`.
  - MCP exposure for external clients: `gd mcp --tools core,game,test`.
- **Mandatory headless / CI fallback — `HeadlessBridge`:**
  - Zero plugins required; selected automatically by `select_bridge(..., prefer="auto")` when no
    live editor is attached.
  - Built-in LSP (`6005`) / DAP (`6006`): `godot --editor --headless --lsp-port 6005 --dap-port 6006 --path <dir>`
    (probe via `sdc bridge probe-lsp <project_dir>`).
- **Reserved slot — `NpMcpBridge`:** Ready interface for `NPGameDev/godot-mcp-server` if scaling
  to parallel multi-worktree agent swarms.

## Deterministic Verification (`sdc verify`) & Export (`sdc export`)
- Run `sdc verify <project_dir>` to execute:
  1. `check_godot_project` (`.tscn` `format=3`, no `load_steps=` on 4.6+, `unique_id` uniqueness,
     `res://` + `uid://` graph, **4.8 RC2 gates**: no standalone string-literal comments, no
     self-inheriting inner classes, C# TFM `.NET 8/9` on `4.7` vs `.NET 10.0+` on `4.8+`, plus
     non-blocking `[INFO]` advisories `UI_OUTWARD_CLIP`, `WEB_MISSING_STRETCH_MODE`, `MAIN_3D_NO_LIGHT_OR_ENV`)
  2. `gdlint`
  3. `godot --headless --import`
  4. Autoload-safe `check_scripts_compile.gd` (never `--check-only` alone)
  5. Conditional `dotnet build` (runs only if `.csproj` exists)
  6. Lazy shader compilation (`compile_shaders.gd` via `get_shader_uniform_list()`)
  7. Headless smoke run + `tests/test_*.gd` + optional `DISPLAY=:0` `frame_post_draw` capture
     *(during Pass 2, also preview WebGL2 parity via `godot --rendering-driver opengl3` before Web export; see `skills/sdc-visual-polish`)*
  - Every engine call greps `^\s*(SCRIPT ERROR|ERROR|SHADER ERROR):` (Godot exits `0` on errors!).
- Export via `sdc export <project_dir> <preset> <out> [--mode release|debug|pack] [--smoke-pack]`:
  - **WebGL2 gate:** hard-blocks `.cs`/`.csproj`, checks `variant/thread_support=false`, asserts
    `index.wasm <= 42.0 MB` uncompressed, and logs exact gzipped size.
  - Never commit `.godot/export_credentials.cfg` or plaintext secrets in `export_presets.cfg`.
