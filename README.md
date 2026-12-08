# SDC Game Engine

AI-native, high-quality 3D asset & game production pipeline unifying **AnyMachine** methodology, the **`wrong-nebula` pure-Rust 3D stack** (`sculta`, `hullyeah`, `bonedry`, `jolteon`), and **Godot `4.7.2-stable`** (Jolt Physics 3D).

## Key Documents & Prototype

- **Architecture Research Report:** [`docs/PIPELINE_ARCHITECTURE_RESEARCH.md`](docs/PIPELINE_ARCHITECTURE_RESEARCH.md) — full code-cited tear-down of AnyMachine's `bpy` pipeline, `wrong-nebula` companion engines, capability matrix, license boundaries (`GPL-3.0-or-later` subprocess isolation vs `MIT`/`Apache-2.0`), Godot `4.7.2` / `4.8 RC2` integration, and phased roadmap.
- **Verified End-to-End Prototype:** [`prototype/`](prototype/) — 3-part, 2-DoF articulated `turret_hinge` flowing through `sculta` → `hullyeah` → `bonedry` → [`sdc_splice.py`](prototype/scripts/sdc_splice.py) → `jolteon` → Godot `4.7.2-stable` (`438 ms` CAD-to-animated-GLB, `0` errors).
  - Run: `python3 prototype/run_pipeline.py` *(expects local release binaries in gitignored `tools/bin/` and `godot` `4.7.2` on `PATH`)*.

## Gitignored Local Directories

- `repos/` — shallow reference clones (`anymachine`, `sculta`, `bonedry`, `hullyeah`, `jolteon`)
- `tools/bin/` — compiled native release binaries & MCP servers (`17 MB` total)
- `prototype/build/` — generated GLBs, baked renders, SVGs, and JSON timing reports
- `**/.godot/` & `**/override.cfg` — Godot local import caches and per-agent overrides
