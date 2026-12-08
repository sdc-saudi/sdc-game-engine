"""Hardened subprocess wrapper for `hullyeah` (MIT OR Apache-2.0).

Key hardening & quality guarantees:
  1. Runs `ensure_png_textures()` BEFORE calling `hullyeah` so JPEG/WebP images
     are never silently dropped (`hullyeah-core/src/io.rs:587`).
  2. Strictly forbids `--quantize` / `-Q` on intermediate outputs and asserts
     `KHR_mesh_quantization` is absent via `assert_unquantized()`.
  3. **Isolated Per-Part Shared-Atlas Self-AO (`explode_ao=True`):**
     Because `hullyeah-core/src/bake.rs:345-355` scales `SdfGrid(48)`,
     `ao_radius = 0.40 * diag`, and `ray_eps = 0.004 * diag` by the whole-scene
     AABB diagonal, a naive large Z-offset explosion dilutes SDF voxel density
     and ray bias. Instead, we:
       a) Pack the shared UV atlas, normals, tangents, albedo, roughness,
          metallic, and per-part `UCX_*` hulls ONCE on the assembled mesh at
          native `diag`.
       b) Re-bake ONLY the AO map (`--ao-map`) on each isolated visual part
          (reusing its exact packed `TEXCOORD_0` UVs at the part's own tight
          `diag`, mathematically zero cross-part occlusion).
       c) Composite every part's AO islands + gutter dilation into the shared
          ORM PNG's Red channel via Pillow, keeping `occlusionTexture.strength = 1.0`
          with crisp self-AO and zero moving-joint shadow ghosting!
"""

from __future__ import annotations

import copy
import io
import json
import platform
import re
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

from sdc_engine.glb.io import (
    GlbDocument,
    append_buffer_view,
    assert_unquantized,
    read_glb,
    unpack_accessor,
    write_glb,
)
from sdc_engine.ingest.texture_guard import _compact_buffer_views, ensure_png_textures
from sdc_engine.workers import WorkerResult, exec_subprocess

LINUX_CPU_MAX_BAKE_RES = 1024
HELPER_NODE_RE = re.compile(r"^(?:UCX_.+|.+_LOD\d+)$")


def _extract_single_part_glb(assembled: GlbDocument, part_name: str, dst: Path) -> None:
    """Write a minimal single-part GLB preserving exact `TEXCOORD_0` UVs & positions."""
    doc = copy.deepcopy(assembled.doc)
    matches = [
        i for i, n in enumerate(doc.get("nodes", ())) if n.get("name") == part_name and "mesh" in n
    ]
    if len(matches) != 1:
        raise ValueError(f"Expected 1 node named {part_name!r}, found {len(matches)}")
    node_idx = matches[0]
    node = copy.deepcopy(doc["nodes"][node_idx])
    node.pop("children", None)
    mesh = copy.deepcopy(doc["meshes"][node["mesh"]])
    # Keep only geometry attributes & material index cleared to avoid extra image reloads.
    for prim in mesh.get("primitives", ()):
        prim.pop("material", None)
    node["mesh"] = 0

    minimal_doc: dict[str, Any] = {
        "asset": doc.get("asset", {"version": "2.0"}),
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [node],
        "meshes": [mesh],
        "accessors": copy.deepcopy(doc.get("accessors", [])),
        "bufferViews": copy.deepcopy(doc.get("bufferViews", [])),
    }
    single = GlbDocument(doc=minimal_doc, binary=bytearray(assembled.binary))
    # Prune unused accessors & bufferViews for tiny, instant I/O.
    used_accs: set[int] = set()
    for prim in single.doc["meshes"][0].get("primitives", ()):
        used_accs.update(int(v) for v in prim.get("attributes", {}).values())
        if "indices" in prim:
            used_accs.add(int(prim["indices"]))
    acc_remap: dict[int, int] = {}
    new_accs: list[dict[str, Any]] = []
    for old_i in sorted(used_accs):
        acc_remap[old_i] = len(new_accs)
        new_accs.append(single.doc["accessors"][old_i])
    for prim in single.doc["meshes"][0].get("primitives", ()):
        prim["attributes"] = {k: acc_remap[int(v)] for k, v in prim["attributes"].items()}
        if "indices" in prim:
            prim["indices"] = acc_remap[int(prim["indices"])]
    single.doc["accessors"] = new_accs
    _compact_buffer_views(single)
    write_glb(dst, single)


def _rasterize_part_uv_mask(glb: GlbDocument, part_name: str, width: int, height: int) -> Image.Image:
    """Rasterize exact UV triangles belonging to `part_name` into an `L` binary mask."""
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    nodes = [n for n in glb.doc.get("nodes", ()) if n.get("name") == part_name and "mesh" in n]
    for node in nodes:
        mesh = glb.doc["meshes"][node["mesh"]]
        for prim in mesh.get("primitives", ()):
            attrs = prim.get("attributes", {})
            uv_idx = attrs.get("TEXCOORD_0")
            if uv_idx is None:
                continue
            uvs = unpack_accessor(glb, int(uv_idx))
            if "indices" in prim:
                raw_idx = [int(r[0]) for r in unpack_accessor(glb, int(prim["indices"]))]
            else:
                raw_idx = list(range(len(uvs)))
            # Note: glTF UV v=0 is top of image (`y = v * (h - 1)`). Verify standard mapping:
            # In Hullyeah bake.rs:394: `y = (1.0 - uv.y) * h` (wait: check exported UV flip!).
            for t in range(0, len(raw_idx) - 2, 3):
                i0, i1, i2 = raw_idx[t], raw_idx[t + 1], raw_idx[t + 2]
                u0, v0 = float(uvs[i0][0]), float(uvs[i0][1])
                u1, v1 = float(uvs[i1][0]), float(uvs[i1][1])
                u2, v2 = float(uvs[i2][0]), float(uvs[i2][1])
                pts = [
                    (u0 * width, v0 * height),
                    (u1 * width, v1 * height),
                    (u2 * width, v2 * height),
                ]
                draw.polygon(pts, fill=255)
    return mask


def _find_orm_image_index(glb: GlbDocument) -> int | None:
    textures = glb.doc.get("textures", ())
    for mat in glb.doc.get("materials", ()):
        occ = mat.get("occlusionTexture")
        if occ is not None:
            tex = textures[int(occ["index"])]
            return int(tex["source"])
    return None


def _image_mean_on_mask(img_l: Image.Image, mask_l: Image.Image) -> float:
    px = img_l.tobytes()
    mk = mask_l.tobytes()
    total = 0
    count = 0
    for val, m in zip(px, mk, strict=True):
        if m:
            total += val
            count += 1
    return (total / (count * 255.0)) if count else 1.0


def _detect_uv_v_flip(
    assembled_ao: Image.Image, part_ao: Image.Image, glb: GlbDocument, part_name: str
) -> bool:
    """Detect whether glTF V=0 aligns with image top (False) or bottom (True)."""
    w, h = assembled_ao.size
    m_top = _rasterize_part_uv_mask(glb, part_name, w, h)
    m_bot = m_top.transpose(Image.Transpose.FLIP_TOP_BOTTOM)

    def non_white_ratio(img: Image.Image, mask: Image.Image) -> float:
        px = img.tobytes()
        mk = mask.tobytes()
        hit = 0
        tot = 0
        for v, m in zip(px, mk, strict=True):
            if m:
                tot += 1
                if v < 254:
                    hit += 1
        return hit / tot if tot else 0.0

    # On an isolated single part, non-white AO texels concentrate strictly inside the part's real UV islands.
    r_top = non_white_ratio(part_ao, m_top)
    r_bot = non_white_ratio(part_ao, m_bot)
    return r_bot > r_top + 0.02


def _composite_isolated_part_ao(
    hullyeah_bin: Path,
    visual_glb_path: Path,
    work_dir: Path,
    *,
    bake_res: int,
    ao_samples: int,
    ao_mode: str,
    timeout_s: int,
) -> dict[str, Any]:
    glb = read_glb(visual_glb_path)
    visual_parts = sorted(
        n["name"]
        for n in glb.doc.get("nodes", ())
        if "mesh" in n and "name" in n and not HELPER_NODE_RE.match(n["name"])
    )
    orm_img_idx = _find_orm_image_index(glb)
    if len(visual_parts) < 2 or orm_img_idx is None:
        return {
            "ao_mode_result": "single_part_native" if orm_img_idx is not None else "no_orm",
            "parts_baked": len(visual_parts),
        }

    img_entry = glb.doc["images"][orm_img_idx]
    bv = glb.doc["bufferViews"][int(img_entry["bufferView"])]
    off = int(bv.get("byteOffset", 0))
    orm_bytes = bytes(glb.binary[off : off + int(bv["byteLength"])])

    with Image.open(io.BytesIO(orm_bytes)) as orm_pil:
        orm_rgb = orm_pil.convert("RGB")
        orig_ao, g_rough, b_metal = orm_rgb.split()
        w, h = orm_rgb.size

    ao_dir = work_dir / "_isolated_ao"
    ao_dir.mkdir(parents=True, exist_ok=True)
    part_ao_imgs: dict[str, Image.Image] = {}
    per_part_ms: dict[str, float] = {}

    for pname in visual_parts:
        p_glb = ao_dir / f"{pname}.glb"
        p_ao = ao_dir / f"{pname}_ao.png"
        _extract_single_part_glb(glb, pname, p_glb)
        pipe = f'| bake_maps(res={bake_res}, samples={ao_samples}, ao="{ao_mode}")'
        _, ms, _, _ = exec_subprocess(
            f"hullyeah:ao:{pname}",
            [
                str(hullyeah_bin),
                "eval",
                "--in",
                str(p_glb),
                "--strict",
                "-q",
                "-e",
                pipe,
                "--ao-map",
                str(p_ao),
            ],
            timeout_s=timeout_s,
        )
        per_part_ms[pname] = ms
        with Image.open(p_ao) as im:
            loaded = im.convert("L")
            if loaded.size != (w, h):
                loaded = loaded.resize((w, h), Image.Resampling.BILINEAR)
            part_ao_imgs[pname] = loaded.copy()

    # Check UV V-orientation empirically on the first part with non-trivial occlusion.
    flip_v = any(
        _detect_uv_v_flip(orig_ao, part_ao_imgs[p], glb, p) for p in visual_parts
    )

    core_masks: dict[str, Image.Image] = {}
    all_core = Image.new("L", (w, h), 0)
    for pname in visual_parts:
        m = _rasterize_part_uv_mask(glb, pname, w, h)
        if flip_v:
            m = m.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        core_masks[pname] = m
        all_core.paste(255, mask=m)

    # Pass 1: gutter dilation (4 px radius) for seam-free mipmaps outside core islands.
    comp_ao = Image.new("L", (w, h), 255)
    for pname in visual_parts:
        dilated = core_masks[pname].filter(ImageFilter.MaxFilter(9))
        comp_ao.paste(part_ao_imgs[pname], mask=dilated)
    # Pass 2: exact interior island texels overwrite any overlapping gutter dilation.
    for pname in visual_parts:
        comp_ao.paste(part_ao_imgs[pname], mask=core_masks[pname])

    # Measure AO change over covered UV texels (positive delta = cross-part ghost shadow removed!).
    orig_px = orig_ao.tobytes()
    comp_px = comp_ao.tobytes()
    mask_px = all_core.tobytes()
    max_brighten = 0
    covered_px = 0
    for o, c, m in zip(orig_px, comp_px, mask_px, strict=True):
        if m:
            covered_px += 1
            if c - o > max_brighten:
                max_brighten = c - o

    assembled_mean = _image_mean_on_mask(orig_ao, all_core)
    isolated_mean = _image_mean_on_mask(comp_ao, all_core)

    # Save debug composite AO PNG alongside intermediate artifacts for easy inspection.
    comp_ao.save(ao_dir / "composited_isolated_ao.png", format="PNG")
    orig_ao.save(ao_dir / "assembled_rest_ao.png", format="PNG")

    merged = Image.merge("RGB", (comp_ao, g_rough, b_metal))
    out_buf = io.BytesIO()
    merged.save(out_buf, format="PNG", optimize=True)
    img_entry["bufferView"] = append_buffer_view(glb, out_buf.getvalue(), align=4)
    img_entry["mimeType"] = "image/png"
    for mat in glb.doc.get("materials", ()):
        if "occlusionTexture" in mat:
            mat["occlusionTexture"]["strength"] = 1.0
    _compact_buffer_views(glb)
    write_glb(visual_glb_path, glb)

    return {
        "ao_mode_result": "isolated_part",
        "ao_sampler": ao_mode,
        "parts_baked": len(visual_parts),
        "per_part_ms": per_part_ms,
        "uv_v_flipped": flip_v,
        "covered_texels": covered_px,
        "assembled_mean_ao": round(assembled_mean, 5),
        "isolated_mean_ao": round(isolated_mean, 5),
        "delta_mean_ao": round(isolated_mean - assembled_mean, 5),
        "max_ghost_shadow_removed_u8": max_brighten,
        "assembled_ao_png": str(ao_dir / "assembled_rest_ao.png"),
        "isolated_ao_png": str(ao_dir / "composited_isolated_ao.png"),
    }


def condition_hullyeah(
    hullyeah_bin: Path,
    in_glb: Path,
    out_glb: Path,
    *,
    bake_res: int = 512,
    ao_samples: int = 16,
    ao_mode: str = "sdf",
    explode_ao: bool = True,
    max_hulls: int = 6,
    concavity: float = 0.08,
    per_part_hulls: bool = True,
    lod_ratios: tuple[float, ...] = (),
    uv_angle: float = 45.0,
    uv_margin: float = 0.01,
    strict: bool = True,
    render_png: Path | None = None,
    report_json: Path | None = None,
    max_input_texture_dim: int = 2048,
    timeout_s: int = 180,
) -> WorkerResult:
    """Repair, UV-pack, bake PBR maps (optionally isolated per-part AO), and build hulls."""
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    work_dir = out_glb.parent

    warnings: list[str] = []
    effective_res = bake_res
    if platform.system() == "Linux" and bake_res > LINUX_CPU_MAX_BAKE_RES:
        warnings.append(
            f"Linux hullyeah CPU bake clamps resolution {bake_res} -> {LINUX_CPU_MAX_BAKE_RES} "
            "(use `--tier hero` Blender Cycles for 2048/4096 hero bakes)."
        )
        effective_res = LINUX_CPU_MAX_BAKE_RES

    # Hardening gate 1: auto-convert embedded JPEG/WebP textures -> PNG before hullyeah.
    guarded_glb = work_dir / f"_{in_glb.stem}_png_guarded.glb"
    guard_report = ensure_png_textures(
        in_glb, guarded_glb, max_dim=max_input_texture_dim, copy_if_unchanged=False
    )
    warnings.extend(guard_report.warnings)
    hullyeah_input = guarded_glb if guard_report.changed else in_glb

    assert_unquantized(read_glb(hullyeah_input), f"hullyeah:in:{hullyeah_input.name}")

    steps = [
        "| weld(preserve_parts=true)",
        "| fix_normals()",
        f"| uv_pack(angle={uv_angle:g}, margin={uv_margin:g})",
        f'| bake_maps(res={effective_res}, samples={ao_samples}, ao="{ao_mode}")',
        f"| decompose(per_part={'true' if per_part_hulls else 'false'}, max_hulls={max_hulls}, concavity={concavity:g})",
    ]
    if lod_ratios:
        ratios_str = ", ".join(f"{r:g}" for r in lod_ratios)
        steps.append(f"| lod({ratios_str})")
    pipe = " ".join(steps)

    # Hardening gate 2: NEVER pass --quantize / -Q on mid-pipeline outputs!
    cmd = [
        str(hullyeah_bin),
        "eval",
        "--in",
        str(hullyeah_input),
        "--strict" if strict else "--no-strict",
        "--json",
        "-e",
        pipe,
        "--out",
        str(out_glb),
    ]
    if render_png is not None:
        render_png.parent.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--render", str(render_png)])

    rc, ms, stdout, stderr = exec_subprocess("hullyeah", cmd, timeout_s=timeout_s)
    payload: dict[str, Any] = json.loads(stdout) if stdout.strip() else {}
    if strict and not payload.get("ok", False):
        raise RuntimeError(f"hullyeah reported ok=false: {payload}")

    uv_rep = payload.get("uv", {})
    if strict and int(uv_rep.get("overlap", 0)) > 0:
        raise RuntimeError(f"hullyeah UV pack reported overlapping charts: {uv_rep}")

    ao_summary: dict[str, Any] = {"ao_mode_result": "assembled_rest"}
    ao_extra_ms = 0.0
    if explode_ao:
        ao_summary = _composite_isolated_part_ao(
            hullyeah_bin,
            out_glb,
            work_dir,
            bake_res=effective_res,
            ao_samples=ao_samples,
            ao_mode=ao_mode,
            timeout_s=timeout_s,
        )
        ao_extra_ms = sum(ao_summary.get("per_part_ms", {}).values())

    # Assert output remains strictly unquantized after baking & AO compositing.
    assert_unquantized(read_glb(out_glb), f"hullyeah:out:{out_glb.name}")

    full_report = {
        "hullyeah": payload,
        "texture_guard": guard_report.to_dict(),
        "isolated_ao": ao_summary,
        "warnings": warnings,
    }
    if report_json is not None:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(full_report, indent=2), "utf-8")

    outputs = {"glb": str(out_glb)}
    if render_png is not None:
        outputs["render_png"] = str(render_png)
    if report_json is not None:
        outputs["report_json"] = str(report_json)

    metrics = {
        "core_ms": payload.get("elapsed_ms"),
        "isolated_ao_ms": round(ao_extra_ms, 2),
        "tris": payload.get("tris"),
        "verts": payload.get("verts"),
        "watertight": payload.get("watertight"),
        "parts": payload.get("parts", []),
        "uv_charts": uv_rep.get("charts"),
        "uv_coverage": uv_rep.get("coverage"),
        "uv_overlap": uv_rep.get("overlap"),
        "texel_cv": uv_rep.get("texel_cv"),
        "bake_resolution": payload.get("bake", {}).get("resolution"),
        "avg_nrm_delta_deg": payload.get("bake", {}).get("avg_nrm_delta_deg"),
        "hull_count": payload.get("hulls", {}).get("count"),
        "ao_summary": ao_summary,
        "texture_guard_converted": guard_report.converted_count,
        "texture_guard_resized": guard_report.resized_count,
        "quantized": False,
        "warnings": warnings,
        "glb_bytes": out_glb.stat().st_size,
    }
    return WorkerResult(
        tool="hullyeah",
        cmd=tuple(cmd),
        exit_code=rc,
        elapsed_ms=round(ms + ao_extra_ms, 2),
        stdout=stdout,
        stderr=stderr,
        outputs=outputs,
        metrics=metrics,
    )
