"""Clean-room MIT Blender 5.x headless Cycles Tier-2 PBR baker payload.

IMPORTANT LICENSE ISOLATION NOTICE:
This file is NEVER imported by `sdc_engine`. It is executed exclusively inside
an isolated external `blender --background --factory-startup --python` OS
subprocess when the user opts into `--tier hero` / `--cycles`.

Features:
  - Reuses `hullyeah`'s exact packed `TEXCOORD_0` UV atlas so Tier-1 and Tier-2
    textures (`basecolor.png`, `orm.png`, `normal.png`) are drop-in identical.
  - **Per-part isolated AO & crevice baking (`--isolate-ao`):** hides all
    sibling moving mesh objects while baking each part onto the shared UV atlas
    (and sets `only_local=True` on AO nodes), eliminating cross-part ghost
    shadows on articulated mechanisms.
  - Dual-radius ray-traced wear shader:
      * `inside=True` (0.02 m) convex edge chipping
      * `inside=False` (0.07 m) crevice grime / oxide
      * `inside=False` (0.30 m) wide ORM ambient occlusion (`R` channel)
      * `ShaderNodeBevel` (0.005 m) + micro-noise bump into tangent-space normal
      * `True Normal.Z` top-facing dust/bleaching
  - Optional `--hi-glb` high-to-low normal bake (`use_selected_to_active=True`).
  - Optional supersampled integer downsample (`--res 4096 --downsample 2048`)
    with tangent-space normal renormalization in NumPy.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

import bpy
import numpy as np

HELPER_RE = re.compile(r"^(?:UCX_.+|.+_LOD\d+|.*-convcolonly|.*-colonly|.*-col)$")


def _parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("--visual-glb", required=True)
    ap.add_argument("--hi-glb", default="")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--res", type=int, default=1024)
    ap.add_argument("--downsample", type=int, default=0)
    ap.add_argument("--spp", type=int, default=16)
    ap.add_argument("--margin", type=int, default=8)
    ap.add_argument("--bevel-radius", type=float, default=0.004)
    ap.add_argument("--edge-wear", type=float, default=0.28)
    ap.add_argument("--crevice-dirt", type=float, default=0.24)
    ap.add_argument("--ao-distance", type=float, default=0.30)
    ap.add_argument("--isolate-ao", action="store_true")
    ap.add_argument("--prefer-gpu", action="store_true")
    return ap.parse_args(argv)


def _configure_cycles(scene: bpy.types.Scene, spp: int, prefer_gpu: bool) -> str:
    scene.render.engine = "CYCLES"
    scene.cycles.samples = max(1, spp)
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    scene.cycles.max_bounces = 2
    scene.cycles.diffuse_bounces = 1
    scene.cycles.glossy_bounces = 1
    scene.cycles.transparent_max_bounces = 1
    scene.render.bake.use_clear = True
    scene.render.bake.margin = 0
    scene.render.bake.margin_type = "EXTEND"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.view_settings.gamma = 1.0

    device_used = "CPU"
    if prefer_gpu:
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            avail = {it.identifier for it in prefs.bl_rna.properties["compute_device_type"].enum_items}
            for candidate in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
                if candidate not in avail:
                    continue
                prefs.compute_device_type = candidate
                prefs.get_devices()
                gpu_devs = [d for d in prefs.devices if d.type != "CPU"]
                if gpu_devs:
                    for d in prefs.devices:
                        d.use = d.type != "CPU"
                    scene.cycles.device = "GPU"
                    device_used = f"GPU:{candidate}"
                    break
        except Exception:
            device_used = "CPU"

    if device_used == "CPU":
        scene.cycles.device = "CPU"
    return device_used


def _find_source_textures(mat: bpy.types.Material | None) -> tuple[bpy.types.Image | None, bpy.types.Image | None, tuple[float, float, float], float, float]:
    """Extract existing baseColor and metallicRoughness/ORM images from imported material."""
    base_img = None
    orm_img = None
    base_col = (0.5, 0.5, 0.5)
    rough_val = 0.4
    metal_val = 0.2
    if mat is None or mat.node_tree is None:
        return base_img, orm_img, base_col, rough_val, metal_val
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return base_img, orm_img, base_col, rough_val, metal_val

    bc_sock = bsdf.inputs.get("Base Color")
    if bc_sock:
        if bc_sock.is_linked:
            src = bc_sock.links[0].from_node
            if src.type == "TEX_IMAGE":
                base_img = src.image
        else:
            c = bc_sock.default_value
            base_col = (float(c[0]), float(c[1]), float(c[2]))

    r_sock = bsdf.inputs.get("Roughness")
    if r_sock:
        if r_sock.is_linked:
            src = r_sock.links[0].from_node
            if src.type == "SEPARATE_COLOR" and src.inputs[0].is_linked:
                tex = src.inputs[0].links[0].from_node
                if tex.type == "TEX_IMAGE":
                    orm_img = tex.image
            elif src.type == "TEX_IMAGE":
                orm_img = src.image
        else:
            rough_val = float(r_sock.default_value)

    m_sock = bsdf.inputs.get("Metallic")
    if m_sock and not m_sock.is_linked:
        metal_val = float(m_sock.default_value)
    return base_img, orm_img, base_col, rough_val, metal_val


def _build_wear_material(
    name: str,
    uv_name: str,
    base_img: bpy.types.Image | None,
    orm_img: bpy.types.Image | None,
    base_col: tuple[float, float, float],
    rough_val: float,
    metal_val: float,
    *,
    bevel_radius: float,
    edge_wear: float,
    crevice_dirt: float,
    ao_distance: float,
    only_local: bool,
) -> tuple[bpy.types.Material, dict[str, bpy.types.NodeSocket], bpy.types.Node, bpy.types.Node]:
    """Create procedural dual-radius AO wear + bevel shader with selectable bake outputs."""
    mat = bpy.data.materials.new(name=name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out_node = nt.nodes.new("ShaderNodeOutputMaterial")
    emit_node = nt.nodes.new("ShaderNodeEmission")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    uv_node = nt.nodes.new("ShaderNodeUVMap")
    uv_node.uv_map = uv_name

    geom = nt.nodes.new("ShaderNodeNewGeometry")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 18.0
    noise.inputs["Detail"].default_value = 8.0
    noise.inputs["Roughness"].default_value = 0.65
    nt.links.new(geom.outputs["Position"], noise.inputs["Vector"])

    # Base color source
    if base_img is not None:
        tex_bc = nt.nodes.new("ShaderNodeTexImage")
        tex_bc.image = base_img
        tex_bc.image.colorspace_settings.name = "sRGB"
        nt.links.new(uv_node.outputs["UV"], tex_bc.inputs["Vector"])
        bc_out = tex_bc.outputs["Color"]
    else:
        rgb = nt.nodes.new("ShaderNodeRGB")
        rgb.outputs["Color"].default_value = (*base_col, 1.0)
        bc_out = rgb.outputs["Color"]

    # Base roughness / metallic source
    if orm_img is not None:
        tex_orm = nt.nodes.new("ShaderNodeTexImage")
        tex_orm.image = orm_img
        tex_orm.image.colorspace_settings.name = "Non-Color"
        nt.links.new(uv_node.outputs["UV"], tex_orm.inputs["Vector"])
        sep_orm = nt.nodes.new("ShaderNodeSeparateColor")
        nt.links.new(tex_orm.outputs["Color"], sep_orm.inputs["Color"])
        rough_base_sock = sep_orm.outputs["Green"]
        metal_base_sock = sep_orm.outputs["Blue"]
    else:
        vr = nt.nodes.new("ShaderNodeValue")
        vr.outputs[0].default_value = rough_val
        vm = nt.nodes.new("ShaderNodeValue")
        vm.outputs[0].default_value = metal_val
        rough_base_sock = vr.outputs[0]
        metal_base_sock = vm.outputs[0]

    # Triple ray-traced Ambient Occlusion (strictly local when isolated!)
    ao_edge = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao_edge.samples = 8
    ao_edge.inside = True
    ao_edge.only_local = only_local
    ao_edge.inputs["Distance"].default_value = 0.020

    ao_crev = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao_crev.samples = 8
    ao_crev.inside = False
    ao_crev.only_local = only_local
    ao_crev.inputs["Distance"].default_value = 0.070

    ao_wide = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao_wide.samples = 16
    ao_wide.inside = False
    ao_wide.only_local = only_local
    ao_wide.inputs["Distance"].default_value = max(0.02, ao_distance)

    # Edge wear mask = clamp((1 - ao_edge.AO) * noise * 2.4 * edge_wear)
    edge_inv = nt.nodes.new("ShaderNodeMapRange")
    edge_inv.clamp = True
    edge_inv.inputs["From Min"].default_value = 0.45
    edge_inv.inputs["From Max"].default_value = 0.96
    edge_inv.inputs["To Min"].default_value = edge_wear
    edge_inv.inputs["To Max"].default_value = 0.0
    nt.links.new(ao_edge.outputs["AO"], edge_inv.inputs["Value"])

    edge_mod = nt.nodes.new("ShaderNodeMath")
    edge_mod.operation = "MULTIPLY"
    edge_mod.use_clamp = True
    nt.links.new(edge_inv.outputs["Result"], edge_mod.inputs[0])
    nt.links.new(noise.outputs["Fac"], edge_mod.inputs[1])

    # Crevice grime mask = clamp((1 - ao_crev.AO) * crevice_dirt)
    crev_inv = nt.nodes.new("ShaderNodeMapRange")
    crev_inv.clamp = True
    crev_inv.inputs["From Min"].default_value = 0.25
    crev_inv.inputs["From Max"].default_value = 0.92
    crev_inv.inputs["To Min"].default_value = crevice_dirt
    crev_inv.inputs["To Max"].default_value = 0.0
    nt.links.new(ao_crev.outputs["AO"], crev_inv.inputs["Value"])

    # Subtle top-facing dust bleaching via True Normal.Z
    sep_n = nt.nodes.new("ShaderNodeSeparateXYZ")
    nt.links.new(geom.outputs["True Normal"], sep_n.inputs["Vector"])
    top_map = nt.nodes.new("ShaderNodeMapRange")
    top_map.clamp = True
    top_map.inputs["From Min"].default_value = 0.55
    top_map.inputs["From Max"].default_value = 0.98
    top_map.inputs["To Min"].default_value = 0.0
    top_map.inputs["To Max"].default_value = 0.06
    nt.links.new(sep_n.outputs["Z"], top_map.inputs["Value"])

    # Mix base color -> crevice grime -> top dust -> metallic edge chip
    mix_crev = nt.nodes.new("ShaderNodeMix")
    mix_crev.data_type = "RGBA"
    mix_crev.inputs["B"].default_value = (0.045, 0.036, 0.028, 1.0)
    nt.links.new(crev_inv.outputs["Result"], mix_crev.inputs["Factor"])
    nt.links.new(bc_out, mix_crev.inputs["A"])

    mix_top = nt.nodes.new("ShaderNodeMix")
    mix_top.data_type = "RGBA"
    mix_top.inputs["B"].default_value = (0.38, 0.39, 0.40, 1.0)
    nt.links.new(top_map.outputs["Result"], mix_top.inputs["Factor"])
    nt.links.new(mix_crev.outputs["Result"], mix_top.inputs["A"])

    mix_edge = nt.nodes.new("ShaderNodeMix")
    mix_edge.data_type = "RGBA"
    mix_edge.inputs["B"].default_value = (0.62, 0.65, 0.68, 1.0)
    nt.links.new(edge_mod.outputs["Value"], mix_edge.inputs["Factor"])
    nt.links.new(mix_top.outputs["Result"], mix_edge.inputs["A"])

    # Roughness breakup: base + micro noise + grime (+0.28) - edge polish (-0.18)
    noise_r = nt.nodes.new("ShaderNodeMapRange")
    noise_r.inputs["From Min"].default_value = 0.25
    noise_r.inputs["From Max"].default_value = 0.75
    noise_r.inputs["To Min"].default_value = -0.05
    noise_r.inputs["To Max"].default_value = 0.06
    nt.links.new(noise.outputs["Fac"], noise_r.inputs["Value"])

    r_add1 = nt.nodes.new("ShaderNodeMath")
    r_add1.operation = "ADD"
    nt.links.new(rough_base_sock, r_add1.inputs[0])
    nt.links.new(noise_r.outputs["Result"], r_add1.inputs[1])

    r_add2 = nt.nodes.new("ShaderNodeMath")
    r_add2.operation = "ADD"
    r_add2.use_clamp = True
    nt.links.new(r_add1.outputs["Value"], r_add2.inputs[0])
    nt.links.new(crev_inv.outputs["Result"], r_add2.inputs[1])

    r_sub = nt.nodes.new("ShaderNodeMath")
    r_sub.operation = "SUBTRACT"
    r_sub.use_clamp = True
    nt.links.new(r_add2.outputs["Value"], r_sub.inputs[0])
    nt.links.new(edge_mod.outputs["Value"], r_sub.inputs[1])

    # Metallic boost on chipped edges
    m_mix = nt.nodes.new("ShaderNodeMath")
    m_mix.operation = "MAXIMUM"
    m_mix.use_clamp = True
    nt.links.new(metal_base_sock, m_mix.inputs[0])
    nt.links.new(edge_mod.outputs["Value"], m_mix.inputs[1])

    # Combine AO wide -> color socket, plus rough/metal scalar -> color
    comb_orm = nt.nodes.new("ShaderNodeCombineColor")
    nt.links.new(ao_wide.outputs["AO"], comb_orm.inputs["Red"])
    nt.links.new(r_sub.outputs["Value"], comb_orm.inputs["Green"])
    nt.links.new(m_mix.outputs["Value"], comb_orm.inputs["Blue"])

    # Bevel + subtle micro-bump into Principled normal for tangent-space normal bake
    bevel = nt.nodes.new("ShaderNodeBevel")
    bevel.samples = 6
    bevel.inputs["Radius"].default_value = max(0.0, bevel_radius)
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.06
    bump.inputs["Distance"].default_value = 0.0015
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bevel.outputs["Normal"], bump.inputs["Normal"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    # Dedicated active image texture target node (unlinked) for Cycles baking
    bake_target = nt.nodes.new("ShaderNodeTexImage")
    bake_target.name = "SDC_BAKE_TARGET"
    nt.nodes.active = bake_target
    bake_target.select = True

    sockets = {
        "basecolor": mix_edge.outputs["Result"],
        "orm": comb_orm.outputs["Color"],
        "bsdf": bsdf.outputs["BSDF"],
    }
    return mat, sockets, emit_node, out_node


def _dilate_rgba(rgb: np.ndarray, mask: np.ndarray, passes: int) -> np.ndarray:
    """Fast 4-neighbor gutter dilation for crisp seam-free mipmaps outside UV islands."""
    out = rgb.copy()
    filled = mask.copy()
    for _ in range(max(0, passes)):
        empty = ~filled
        if not np.any(empty):
            break
        acc = np.zeros_like(out)
        cnt = np.zeros(filled.shape, dtype=np.float32)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            sh_m = np.roll(np.roll(filled, dy, axis=0), dx, axis=1)
            sh_c = np.roll(np.roll(out, dy, axis=0), dx, axis=1)
            if dy == 1:
                sh_m[0, :] = False
            elif dy == -1:
                sh_m[-1, :] = False
            if dx == 1:
                sh_m[:, 0] = False
            elif dx == -1:
                sh_m[:, -1] = False
            use = empty & sh_m
            acc[use] += sh_c[use]
            cnt[use] += 1.0
        grow = cnt > 0
        if not np.any(grow):
            break
        out[grow] = acc[grow] / cnt[grow, None]
        filled[grow] = True
    return out


def _downsample_block(arr: np.ndarray, factor: int) -> np.ndarray:
    h, w, c = arr.shape
    nh, nw = h // factor, w // factor
    return arr[: nh * factor, : nw * factor, :].reshape(nh, factor, nw, factor, c).mean(axis=(1, 3))


def _linear_to_srgb(lin: np.ndarray) -> np.ndarray:
    x = np.clip(lin, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1.0 / 2.4) - 0.055)


def _save_png_from_float(path: Path, rgb: np.ndarray, *, colorspace: str) -> None:
    """Save a (H, W, 3) float32 array in [0,1] (bottom-up Blender order) to PNG."""
    h, w, _ = rgb.shape
    rgba = np.ones((h, w, 4), dtype=np.float32)
    rgba[:, :, :3] = np.clip(rgb, 0.0, 1.0)
    img = bpy.data.images.new(name=f"out_{path.stem}", width=w, height=h, alpha=False, float_buffer=False)
    img.colorspace_settings.name = colorspace
    img.pixels.foreach_set(rgba.ravel())
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)


def _bake_pass_to_array(
    ob: bpy.types.Object,
    hi_objs: list[bpy.types.Object],
    target_img: bpy.types.Image,
    bake_type: str,
    res: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Clear RGBA float image to 0, bake `ob`, and return `(rgb, alpha_mask)`."""
    zeros = np.zeros(res * res * 4, dtype=np.float32)
    target_img.pixels.foreach_set(zeros)
    bpy.ops.object.select_all(action="DESELECT")
    use_s2a = bake_type == "NORMAL" and bool(hi_objs)
    if use_s2a:
        for h_ob in hi_objs:
            h_ob.select_set(True)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    if bake_type == "NORMAL":
        bpy.ops.object.bake(
            type="NORMAL",
            normal_space="TANGENT",
            use_selected_to_active=use_s2a,
            cage_extrusion=0.008,
            max_ray_distance=0.020,
            margin=0,
            use_clear=True,
        )
    else:
        bpy.ops.object.bake(
            type="EMIT",
            use_selected_to_active=False,
            margin=0,
            use_clear=True,
        )
    buf = np.empty(res * res * 4, dtype=np.float32)
    target_img.pixels.foreach_get(buf)
    arr = buf.reshape((res, res, 4))
    mask = arr[:, :, 3] > 0.5
    return arr[:, :, :3].copy(), mask


def main() -> None:
    t0 = time.perf_counter()
    args = _parse_args()
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    res = int(args.res)
    scene = bpy.context.scene

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    device_used = _configure_cycles(scene, args.spp, args.prefer_gpu)

    bpy.ops.import_scene.gltf(filepath=args.visual_glb)
    visual_objs = sorted(
        [
            o
            for o in bpy.data.objects
            if o.type == "MESH" and not HELPER_RE.match(o.name)
        ],
        key=lambda o: o.name,
    )
    if not visual_objs:
        raise RuntimeError(f"No visual mesh objects found in {args.visual_glb}")

    # Hide all collision/LOD helpers permanently from Cycles.
    for o in bpy.data.objects:
        if o.type == "MESH" and o not in visual_objs:
            o.hide_render = True
            o.hide_viewport = True

    # Optional high-detail bake-only geometry (`detail_hi.glb`).
    hi_objs_all: list[bpy.types.Object] = []
    if args.hi_glb and Path(args.hi_glb).is_file():
        before = set(bpy.data.objects)
        bpy.ops.import_scene.gltf(filepath=args.hi_glb)
        hi_objs_all = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
        for ho in hi_objs_all:
            ho.hide_render = True
            ho.hide_viewport = True

    first_mat = visual_objs[0].data.materials[0] if visual_objs[0].data.materials else None
    base_img, orm_img, base_col, rough_val, metal_val = _find_source_textures(first_mat)

    uv_layer_name = visual_objs[0].data.uv_layers[0].name if visual_objs[0].data.uv_layers else "UVMap"
    isolate = bool(args.isolate_ao and len(visual_objs) >= 2)
    wear_mat, sockets, emit_node, out_node = _build_wear_material(
        "SDC_Tier2_Wear",
        uv_layer_name,
        base_img,
        orm_img,
        base_col,
        rough_val,
        metal_val,
        bevel_radius=args.bevel_radius,
        edge_wear=args.edge_wear,
        crevice_dirt=args.crevice_dirt,
        ao_distance=args.ao_distance,
        only_local=isolate,
    )
    nt = wear_mat.node_tree
    bake_node = nt.nodes["SDC_BAKE_TARGET"]

    for o in visual_objs:
        if not o.data.uv_layers:
            raise RuntimeError(f"Visual object {o.name!r} lacks TEXCOORD_0 UVs")
        o.data.uv_layers[0].active_render = True
        o.data.materials.clear()
        o.data.materials.append(wear_mat)

    target_img = bpy.data.images.new("SDC_Target", width=res, height=res, alpha=True, float_buffer=True)
    target_img.colorspace_settings.name = "Non-Color"
    bake_node.image = target_img

    acc_bc = np.zeros((res, res, 3), dtype=np.float32)
    acc_orm = np.ones((res, res, 3), dtype=np.float32)
    acc_orm[:, :, 1] = 0.5
    acc_orm[:, :, 2] = 0.0
    acc_nrm = np.zeros((res, res, 3), dtype=np.float32)
    acc_nrm[:, :, 0] = 0.5
    acc_nrm[:, :, 1] = 0.5
    acc_nrm[:, :, 2] = 1.0
    acc_mask = np.zeros((res, res), dtype=bool)
    per_part_ao: dict[str, float] = {}
    per_part_texels: dict[str, int] = {}

    for ob in visual_objs:
        # Guardrail #3: isolate each moving part during Cycles baking!
        if isolate:
            for sib in visual_objs:
                is_me = sib is ob
                sib.hide_render = not is_me
                sib.hide_viewport = not is_me
        else:
            for sib in visual_objs:
                sib.hide_render = False
                sib.hide_viewport = False

        # Match optional high-poly meshes belonging to this part (`<part>_hi` or `<part>.001` etc.)
        matched_hi = [
            ho
            for ho in hi_objs_all
            if ho.name == ob.name
            or ho.name.startswith(f"{ob.name}_hi")
            or ho.name.startswith(f"{ob.name}.")
        ]
        for ho in hi_objs_all:
            ho.hide_render = True
            ho.hide_viewport = True

        # 1. BaseColor (EMIT, linear)
        for lk in list(out_node.inputs["Surface"].links):
            nt.links.remove(lk)
        for lk in list(emit_node.inputs["Color"].links):
            nt.links.remove(lk)
        nt.links.new(sockets["basecolor"], emit_node.inputs["Color"])
        nt.links.new(emit_node.outputs["Emission"], out_node.inputs["Surface"])
        bc_arr, m_bc = _bake_pass_to_array(ob, [], target_img, "EMIT", res)
        acc_bc[m_bc] = bc_arr[m_bc]

        # 2. Packed ORM (R=isolated AO, G=roughness, B=metallic)
        for lk in list(emit_node.inputs["Color"].links):
            nt.links.remove(lk)
        nt.links.new(sockets["orm"], emit_node.inputs["Color"])
        orm_arr, m_orm = _bake_pass_to_array(ob, [], target_img, "EMIT", res)
        acc_orm[m_orm] = orm_arr[m_orm]

        # 3. Tangent-space Normal (ShaderNodeBevel + micro-bump, or hi->lo if paired)
        for lk in list(out_node.inputs["Surface"].links):
            nt.links.remove(lk)
        nt.links.new(sockets["bsdf"], out_node.inputs["Surface"])
        for ho in matched_hi:
            ho.hide_render = False
            ho.hide_viewport = False
        nrm_arr, _m_nrm = _bake_pass_to_array(ob, matched_hi, target_img, "NORMAL", res)
        for ho in matched_hi:
            ho.hide_render = True
            ho.hide_viewport = True
        # Note: Cycles `NORMAL` bake writes alpha=1.0 on un-baked background pixels,
        # whereas `EMIT` bakes write alpha=1.0 strictly inside the object's UV triangles.
        pmask = m_orm | m_bc
        acc_nrm[pmask] = nrm_arr[pmask]
        acc_mask |= pmask
        tex_cnt = int(np.count_nonzero(m_orm))
        per_part_texels[ob.name] = tex_cnt
        per_part_ao[ob.name] = round(float(orm_arr[:, :, 0][m_orm].mean()), 5) if tex_cnt else 1.0

    # Gutter dilation outside covered UV islands for crisp mipmaps
    acc_bc = _dilate_rgba(acc_bc, acc_mask, args.margin)
    acc_orm = _dilate_rgba(acc_orm, acc_mask, args.margin)
    acc_nrm = _dilate_rgba(acc_nrm, acc_mask, args.margin)

    final_res = res
    if args.downsample and 0 < args.downsample < res and res % args.downsample == 0:
        factor = res // args.downsample
        acc_bc = _downsample_block(acc_bc, factor)
        acc_orm = _downsample_block(acc_orm, factor)
        acc_nrm = _downsample_block(acc_nrm, factor)
        # Renormalize tangent-space normals after box downsampling!
        vec = acc_nrm * 2.0 - 1.0
        norms = np.linalg.norm(vec, axis=-1, keepdims=True)
        norms = np.maximum(norms, 1e-8)
        acc_nrm = (vec / norms) * 0.5 + 0.5
        final_res = args.downsample

    bc_path = out_dir / "cycles_basecolor.png"
    orm_path = out_dir / "cycles_orm.png"
    nrm_path = out_dir / "cycles_normal.png"
    ao_dbg_path = out_dir / "cycles_isolated_ao.png"

    _save_png_from_float(bc_path, _linear_to_srgb(acc_bc), colorspace="Non-Color")
    _save_png_from_float(orm_path, acc_orm, colorspace="Non-Color")
    _save_png_from_float(nrm_path, acc_nrm, colorspace="Non-Color")
    ao_gray = np.repeat(acc_orm[:, :, 0:1], 3, axis=2)
    _save_png_from_float(ao_dbg_path, ao_gray, colorspace="Non-Color")

    cov_count = int(np.count_nonzero(acc_mask))
    if cov_count > 0:
        if final_res == res:
            mean_ao = float(acc_orm[:, :, 0][acc_mask].mean())
        else:
            factor = res // final_res
            ds_mask = (
                acc_mask[: final_res * factor, : final_res * factor]
                .reshape(final_res, factor, final_res, factor)
                .any(axis=(1, 3))
            )
            mean_ao = float(acc_orm[:, :, 0][ds_mask].mean()) if np.any(ds_mask) else float(acc_orm[:, :, 0].mean())
    else:
        mean_ao = float(acc_orm[:, :, 0].mean())

    report = {
        "ok": True,
        "blender_version": bpy.app.version_string,
        "device": device_used,
        "bake_res": res,
        "final_res": final_res,
        "supersampled": final_res < res,
        "spp": args.spp,
        "isolate_ao": isolate,
        "parts": [o.name for o in visual_objs],
        "hi_objects": [o.name for o in hi_objs_all],
        "covered_texels_at_bake_res": cov_count,
        "uv_coverage_approx": round(cov_count / float(res * res), 5),
        "mean_ao": round(mean_ao, 5),
        "per_part_mean_ao": per_part_ao,
        "per_part_texels": per_part_texels,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "outputs": {
            "basecolor": str(bc_path),
            "orm": str(orm_path),
            "normal": str(nrm_path),
            "ao_debug": str(ao_dbg_path),
        },
    }
    (out_dir / "cycles_report.json").write_text(json.dumps(report, indent=2), "utf-8")
    print("SDC_CYCLES_JSON:" + json.dumps(report))


if __name__ == "__main__":
    main()
