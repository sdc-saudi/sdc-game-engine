"""Opt-in Tier-2 (`--tier hero` / `--cycles`) Blender 5.x Cycles subprocess worker.

Strictly isolated out of process via `blender --background --factory-startup`.
Never imports `bpy` inside `sdc_engine`. Produces drop-in replacement PNG maps
(`basecolor`, packed `orm` with per-part isolated AO, tangent-space `normal`)
spliced cleanly back into `hullyeah`'s existing `TEXCOORD_0` UV-mapped `.glb`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sdc_engine.glb.io import append_buffer_view, assert_unquantized, read_glb, write_glb
from sdc_engine.ingest.texture_guard import _compact_buffer_views
from sdc_engine.resources import blender_payload_path
from sdc_engine.workers import WorkerResult, exec_subprocess

PAYLOAD_SCRIPT = blender_payload_path("cycles_bake.py")
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def replace_glb_pbr_maps(
    src_visual_glb: Path,
    dst_visual_glb: Path,
    *,
    basecolor_png: Path,
    orm_png: Path,
    normal_png: Path,
    ao_strength: float = 1.0,
) -> dict[str, Any]:
    """Swap baked PBR textures inside a Hullyeah visual GLB while preserving UVs/hulls."""
    bc_bytes = basecolor_png.read_bytes()
    orm_bytes = orm_png.read_bytes()
    nrm_bytes = normal_png.read_bytes()
    for label, payload in (("basecolor", bc_bytes), ("orm", orm_bytes), ("normal", nrm_bytes)):
        if payload[:8] != PNG_MAGIC:
            raise ValueError(f"Tier-2 Cycles {label} output is not a valid PNG")

    glb = read_glb(src_visual_glb)
    assert_unquantized(glb, f"cycles:in:{src_visual_glb.name}")
    doc = glb.doc
    mats = doc.get("materials", [])
    if not mats:
        raise ValueError(f"{src_visual_glb}: no materials found to attach Tier-2 textures")

    # Find the primary baked visual material (skip `collision_hull`).
    target_mat = next((m for m in mats if m.get("name") != "collision_hull"), mats[0])
    doc.setdefault("images", [])
    doc.setdefault("textures", [])
    if not doc.get("samplers"):
        doc["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]

    def _add_png_texture(data: bytes, name: str) -> int:
        bv_idx = append_buffer_view(glb, data, align=4)
        im_idx = len(doc["images"])
        doc["images"].append({"bufferView": bv_idx, "mimeType": "image/png", "name": name})
        tx_idx = len(doc["textures"])
        doc["textures"].append({"sampler": 0, "source": im_idx, "name": name})
        return tx_idx

    tx_bc = _add_png_texture(bc_bytes, "cycles_basecolor")
    tx_orm = _add_png_texture(orm_bytes, "cycles_orm")
    tx_nrm = _add_png_texture(nrm_bytes, "cycles_normal")

    pbr = target_mat.setdefault("pbrMetallicRoughness", {})
    pbr["baseColorFactor"] = [1.0, 1.0, 1.0, 1.0]
    pbr["metallicFactor"] = 1.0
    pbr["roughnessFactor"] = 1.0
    pbr["baseColorTexture"] = {"index": tx_bc}
    pbr["metallicRoughnessTexture"] = {"index": tx_orm}
    target_mat["occlusionTexture"] = {"index": tx_orm, "strength": float(ao_strength)}
    target_mat["normalTexture"] = {"index": tx_nrm, "scale": 1.0}
    target_mat.setdefault("extras", {})["sdc_bake_tier"] = "hero_cycles"

    # Drop unreferenced old Tier-1 images/textures/bufferViews to keep GLB lean.
    _prune_unused_images_and_textures(glb)
    _compact_buffer_views(glb)
    out_bytes = write_glb(dst_visual_glb, glb)
    return {
        "output": str(dst_visual_glb),
        "bytes": out_bytes,
        "material": target_mat.get("name"),
        "images": len(doc.get("images", ())),
        "ao_strength": float(ao_strength),
    }


def _prune_unused_images_and_textures(glb: Any) -> None:
    doc = glb.doc
    used_tex: set[int] = set()
    for mat in doc.get("materials", ()):
        pbr = mat.get("pbrMetallicRoughness", {})
        for slot in ("baseColorTexture", "metallicRoughnessTexture"):
            if slot in pbr:
                used_tex.add(int(pbr[slot]["index"]))
        for slot in ("normalTexture", "occlusionTexture", "emissiveTexture"):
            if slot in mat:
                used_tex.add(int(mat[slot]["index"]))

    old_tex = doc.get("textures", [])
    new_tex: list[dict[str, Any]] = []
    tex_remap: dict[int, int] = {}
    used_img: set[int] = set()
    for old_i in sorted(used_tex):
        t = dict(old_tex[old_i])
        used_img.add(int(t["source"]))
        tex_remap[old_i] = len(new_tex)
        new_tex.append(t)

    old_img = doc.get("images", [])
    new_img: list[dict[str, Any]] = []
    img_remap: dict[int, int] = {}
    for old_i in sorted(used_img):
        img_remap[old_i] = len(new_img)
        new_img.append(dict(old_img[old_i]))

    for t in new_tex:
        t["source"] = img_remap[int(t["source"])]
    for mat in doc.get("materials", ()):
        pbr = mat.get("pbrMetallicRoughness", {})
        for slot in ("baseColorTexture", "metallicRoughnessTexture"):
            if slot in pbr:
                pbr[slot]["index"] = tex_remap[int(pbr[slot]["index"])]
        for slot in ("normalTexture", "occlusionTexture", "emissiveTexture"):
            if slot in mat:
                mat[slot]["index"] = tex_remap[int(mat[slot]["index"])]

    doc["textures"] = new_tex
    doc["images"] = new_img


def bake_tier2_cycles(
    blender_bin: Path,
    visual_glb: Path,
    out_glb: Path,
    bake_dir: Path,
    *,
    hi_glb: Path | None = None,
    res: int = 2048,
    downsample: int = 0,
    spp: int = 24,
    margin: int = 8,
    bevel_radius: float = 0.004,
    edge_wear: float = 0.28,
    crevice_dirt: float = 0.24,
    ao_distance: float = 0.30,
    isolate_ao: bool = True,
    prefer_gpu: bool = True,
    timeout_s: int = 600,
) -> WorkerResult:
    """Invoke headless Blender 5.x Cycles baker and embed the output maps into `out_glb`."""
    if not PAYLOAD_SCRIPT.is_file():
        raise FileNotFoundError(f"Missing Cycles payload script: {PAYLOAD_SCRIPT}")
    bake_dir.mkdir(parents=True, exist_ok=True)
    out_glb.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        str(blender_bin),
        "--background",
        "--factory-startup",
        "--python-exit-code",
        "1",
        "--python",
        str(PAYLOAD_SCRIPT),
        "--",
        "--visual-glb",
        str(visual_glb),
        "--out-dir",
        str(bake_dir),
        "--res",
        str(res),
        "--downsample",
        str(downsample),
        "--spp",
        str(spp),
        "--margin",
        str(margin),
        "--bevel-radius",
        str(bevel_radius),
        "--edge-wear",
        str(edge_wear),
        "--crevice-dirt",
        str(crevice_dirt),
        "--ao-distance",
        str(ao_distance),
    ]
    if hi_glb is not None and hi_glb.is_file():
        cmd.extend(["--hi-glb", str(hi_glb)])
    if isolate_ao:
        cmd.append("--isolate-ao")
    if prefer_gpu:
        cmd.append("--prefer-gpu")

    rc, ms, stdout, stderr = exec_subprocess("blender_cycles", cmd, timeout_s=timeout_s)
    report_path = bake_dir / "cycles_report.json"
    if not report_path.is_file():
        raise RuntimeError(
            f"Blender Cycles exited 0 without writing {report_path}\n"
            f"STDOUT tail: {stdout[-800:]}\nSTDERR tail: {stderr[-800:]}"
        )
    rep: dict[str, Any] = json.loads(report_path.read_text("utf-8"))

    bc_png = Path(rep["outputs"]["basecolor"])
    orm_png = Path(rep["outputs"]["orm"])
    nrm_png = Path(rep["outputs"]["normal"])
    swap_info = replace_glb_pbr_maps(
        visual_glb,
        out_glb,
        basecolor_png=bc_png,
        orm_png=orm_png,
        normal_png=nrm_png,
        ao_strength=1.0,
    )
    assert_unquantized(read_glb(out_glb), f"cycles:out:{out_glb.name}")

    return WorkerResult(
        tool="blender_cycles",
        cmd=tuple(cmd),
        exit_code=rc,
        elapsed_ms=ms,
        stdout=stdout,
        stderr=stderr,
        outputs={
            "glb": str(out_glb),
            "basecolor_png": str(bc_png),
            "orm_png": str(orm_png),
            "normal_png": str(nrm_png),
            "ao_debug_png": rep["outputs"]["ao_debug"],
            "report_json": str(report_path),
        },
        metrics={
            "blender_version": rep.get("blender_version"),
            "device": rep.get("device"),
            "bake_res": rep.get("bake_res"),
            "final_res": rep.get("final_res"),
            "supersampled": rep.get("supersampled"),
            "spp": rep.get("spp"),
            "isolate_ao": rep.get("isolate_ao"),
            "ao_mode_result": "cycles_isolated_part" if rep.get("isolate_ao") else "cycles_assembled",
            "mean_ao": rep.get("mean_ao"),
            "per_part_mean_ao": rep.get("per_part_mean_ao"),
            "uv_coverage_approx": rep.get("uv_coverage_approx"),
            "core_ms": rep.get("elapsed_ms"),
            "glb_bytes": swap_info["bytes"],
        },
    )
