---
name: sdc-anymachine-bridge
description: >
  SDC Asset Contract Bridge unifying AnyMachine 0..1 linear `seek(t)` parameters, manifest v1
  (`anymachine.sdc/v1`), Mode A (flat) vs Mode B (hierarchical `Skeleton3D`) GLB splicing,
  `bones[]` multi-bone blending, Godot #115869 collision naming, DAG caching/rollback, and the
  3 `sdc-mcp` tools (`achieve`, `inspect`, `rollback`). Do NOT use for 2D TileMap or audio tasks.
license: MIT
compatibility: Requires Python 3.12+, `sdc` / `sdc-mcp`, and Godot 4.7.2+.
---

# AnyMachine Bridge, GLB Splicer & MCP (`sdc-anymachine-bridge`)

## Single-Entrypoint Orchestrator (`sdc` CLI & `sdc-mcp`)
- **CLI:** `uv run sdc build|inspect|rollback|clean|doctor|mcp`
- **Stdio MCP (`sdc-mcp` / `sdc mcp`) — exact 3 tools:**
  1. **`achieve`**: backward-chaining SHA-256 cached DAG builder (`asset`, `goals`, `tier`, `mode`,
     `bake_res`, `hero_res`, `hero_downsample`, `hero_spp`, `hero_isolate_ao`, `preview_res`,
     `preview_sheet`, `plan_only`, `refresh`, `expected_revision`, `out_glb`, `overrides`).
     `overrides` (`geometry_code`, `detail_hi_code`, `manifest_patch`) run strictly in staged
     dirs — never mutating tracked source files. Failed builds land in `failed/rN_<ts>/error.json`
     while leaving `current` pointing at the previous verified `r<K>`.
  2. **`inspect`**: read committed `receipt.json`, history/failed attempts, or query
     `catalog: true` / `doctor: true`.
  3. **`rollback`**: atomically switch `current -> r<K>` and update `state.json`.
- Valid DAG goals: `cad`, `visual`, `hero_bake`, `motion`, `godot_glb`, `preview`.

## `anymachine.sdc/v1` & Mode B `Skeleton3D` Rules
- Every normalized `0.0..1.0` control parameter exports a `1.0 s @ 24 fps` **`LINEAR`** clip
  named `<param>_param`. Cyclic clips append `-loop` so Godot sets `Animation.LOOP_LINEAR`.
- **`bones: list[str]` + backward-compatible `bone: str`:** `AssetManifest.param_bones()` emits
  `[driven_child, *extra_bones, *spanning_pistons]` using exact XOR (`base_in != tgt_in`) so
  coupled linkages (e.g. hydraulic cylinder + rod on `pitch`) stay bound to `pitch` without
  polluting `yaw` or `recoil`.
- **Mode B math (`glb/splice.py`):** Converts BoneDry flat world rigid tracks `T^W_i(k)` to
  nested `skins[0]` parent-relative local tracks `M^L_i(k) = (M^W_parent(k))^-1 * M^W_i(k)`
  with `inverseBindMatrices[i] = (I, -p_i)` (exact identity `err ~ 1e-16 m`) and 1 draw call.
- **Godot 4.7 rest-track padding:** Godot's glTF importer pads sibling skeleton bones with
  immutable rest-pose tracks even when the `.glb` carries 1 channel. `AnyMachineRig`
  (`anymachine_rig.gd`) filters each `AnimationNodeBlend2` strictly to `spec["bones"]`
  (falling back to legacy `spec["bone"]`).
- **Godot #115869 collision suffix:** `-convcolonly` is applied **strictly to `nodes[i].name`**;
  `meshes[m].name` MUST end with clean `*_mesh`. `post_import_anymachine.gd` upgrades moving
  non-root `BoneAttachment3D` `StaticBody3D` nodes to `AnimatableBody3D` (`sync_to_physics=false`).
