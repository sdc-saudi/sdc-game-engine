---
name: sdc-condition-hullyeah
description: >
  Headless 3D mesh conditioning, UV atlas packing, Tier-1 PBR map baking, isolated per-part
  self-AO compositing, LOD chains, PNG texture guarding, and convex collision hulls via Hullyeah
  0.4.0 (MIT/Apache-2.0). Use when debugging UVs, baked Normal/ORM/Albedo maps, AO ghosting,
  JPEG/WebP GLB inputs, or `UCX_*` collision hulls. Do NOT use for parametric CAD edits,
  skeleton animation, or Tier-2 Blender Cycles shaders.
license: MIT
compatibility: Requires `hullyeah` (0.4.0) in ~/.sdc/bin/ (`sdc setup`) and Pillow >= 10.0.
---

# Hullyeah Conditioning & Isolated Self-AO (`sdc-condition-hullyeah`)

## Non-Negotiable Hardening Rules
1. **PNG-Only Input Guard:** `hullyeah` v0.4.0 silently drops embedded `image/jpeg` and `image/webp`
   textures (`io.rs:587`). Always route external/GenAI GLBs through
   `sdc_engine.ingest.texture_guard.ensure_png_textures()` (`<= 2048 px` cap) first — done
   automatically by `workers/hullyeah.py`.
2. **No Mid-Pipeline Quantization:** **NEVER** pass `--quantize` / `-Q` on intermediate `.glb`
   files. Only `hullyeah` decodes `KHR_mesh_quantization` (`i16`/`i8`); `sculta`, `bonedry`, and
   `jolteon` fail on it. `assert_unquantized()` enforces `POSITION` `componentType == 5126`.
3. **Linux CPU Bake Ceiling:** `hullyeah-core/src/bake.rs:332` hard-clamps CPU bake resolution to
   **`1024×1024`** on Linux (`4096²` is macOS Metal only). For `2048²`/`4096²` hero maps, switch
   to `--tier hero` (see `skills/sdc-lookdev-jolteon`).
4. **CLI Syntax:** Always use `hullyeah eval --in ...` (no `--preset` flag exists despite legacy
   docs in sibling repos).

## Why Isolated Per-Part Shared-Atlas AO (NOT Naive Z-Explosion)
`hullyeah` scales `SdfGrid(48)`, `ao_radius = 0.40 * diag`, and `ray_eps = 0.004 * diag` by the
whole-scene AABB diagonal. Translating parts apart by `10 m` blows up `diag` and destroys voxel
and ray precision. `workers/hullyeah.py` instead:
1. Unwraps `TEXCOORD_0`, bakes base albedo/normal/ORM, and builds `per_part=true` `UCX_*` convex
   hulls **once** on the assembled mesh at native `diag`.
2. Extracts each isolated part keeping its exact packed `TEXCOORD_0` and runs `--ao-map` at that
   part's own tight `diag` (zero cross-part rays possible).
3. Composites all islands + 4 px gutter dilation back into the shared ORM PNG's Red channel with
   `occlusionTexture.strength = 1.0`.

## Verified Execution & Inspection
- Run via `sdc build <asset> --goals visual` (or MCP `achieve`).
- Check `02_hullyeah_report.json`: `uv.overlap == 0`, `watertight == true`, `quantized == false`.
- Visually compare `_isolated_ao/assembled_rest_ao.png` vs `_isolated_ao/composited_isolated_ao.png`.
