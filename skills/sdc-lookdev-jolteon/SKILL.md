---
name: sdc-lookdev-jolteon
description: >
  Headless OpenPBR AgX verification rendering via Jolteon 0.1.0 (MIT) AND opt-in Tier-2 hero PBR
  baking (`--tier hero` / `--cycles`) via isolated headless Blender 5.3.0 Cycles. Use when
  generating 4view/turn6 contact sheets, diagnosing strict photo-oracle metrics, baking 2048/4096
  supersampled edge-wear/bevel maps, or inspecting Cycles isolated AO. Do NOT use for GDScript
  gameplay logic or Godot export presets.
license: MIT
compatibility: Requires `jolteon` in ~/.sdc/bin/ (`sdc setup`); optional `blender` 5.3+ for `--tier hero`.
---

# Jolteon Lookdev & Tier-2 Cycles Hero Baker (`sdc-lookdev-jolteon`)

## Tier-1 Fast Lookdev (`jolteon`, MIT)
- Invoked by default on `sdc build <asset>` (`--goals preview`).
- Supports `--preview-mode realtime|fast|pt`, `--preview-res WxH`, `--preview-sheet 4view|turn6|none`.
- Parses the 9-invariant `--strict` oracle (`strict=PASS`, `nan=0`, `black_pct`, `blown_pct`,
  `y_p05/p50/p95`, `clip_border_px`).
- **Pass-2 luminance readout (also useful for text-only models):** Read `y_p05/p50/p95`,
  `black_pct`, and `blown_pct` from `artifacts/<asset>/current/receipt.json` — high `black_pct` or
  narrow `y_p95 - y_p05` spread signals crushed-dark or low-contrast materials needing value/roughness
  separation before Godot assembly (see `skills/sdc-visual-polish`).
- **Caveats:**
  - `jolteon` ignores glTF `skins` and `animations` (static textured meshes only).
  - `jolteon-mcp` is CPU-only even when built with `--features gpu`. On GPUs exposing
    `VK_KHR_ray_query`, use `jolteon eval-worker --backend vulkan`; Intel Iris Xe uses CPU (`~170 ms`
    for `640×640` `fast` `4view`).
  - `jolteon` does **NOT** perform UV-space texture baking (use `hullyeah` Tier-1 or Cycles Tier-2).

## Tier-2 Opt-In Hero Baker (`--tier hero` / `--cycles`, Blender 5.3.0)
- **Strict GPLv3 isolation:** `src/sdc_engine/blender_payloads/cycles_bake.py` is NEVER imported by
  `sdc_engine`; it executes solely inside `blender --background --factory-startup --python`.
- Reuses Hullyeah's exact packed `TEXCOORD_0` atlas so Tier-1 and Tier-2 PNG maps are drop-in
  interchangeable (old Tier-1 images are pruned from the `.glb`).
- **Per-part isolated AO (non-negotiable):** Hides sibling moving meshes (`hide_render=True`) AND
  sets `only_local=True` on all `ShaderNodeAmbientOcclusion` nodes (`0.02 m` convex edge chip,
  `0.07 m` crevice grime, `0.30 m` wide ORM AO) so articulated joints never ghost across parts.
- **Cycles `NORMAL` alpha quirk:** `bake(type='NORMAL')` fills un-baked background pixels with
  `alpha=1.0`, unlike `EMIT` which writes `alpha=1.0` strictly inside UV triangles. Always mask
  both `acc_nrm` and gutter dilation `acc_mask` using the `EMIT` mask (`m_orm | m_bc`).
- Supports supersampled block downsample with NumPy tangent-space normal renormalization, e.g.:
  `sdc build hero_turret --tier hero --hero-res 4096 --hero-downsample 2048 --hero-spp 24`.
- SHA-256 `payload_sha256` auto-invalidates `hero_bake` when `cycles_bake.py` changes while reusing
  cached `cad`, `visual`, and `motion`.
