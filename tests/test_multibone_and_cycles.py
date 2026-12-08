"""Tests for multi-bone `bones: list[str]` schema/splicing and Tier-2 Cycles swapper."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from PIL import Image

from sdc_engine.glb.io import (
    ARRAY_BUFFER,
    GlbDocument,
    append_buffer_view,
    pack_float_accessor,
    read_glb,
    write_glb,
)
from sdc_engine.schema import AssetManifest
from sdc_engine.workers import blender_cycles

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def test_param_bones_includes_spanning_pistons_exclusively() -> None:
    """Spanning piston turret->arm must bind ONLY to pitch (XOR), NOT yaw or recoil."""
    m = AssetManifest.from_dict(
        {
            "schema": "anymachine.sdc/v1",
            "asset": "turret_with_piston",
            "kind": "articulated",
            "splice_mode": "skeleton",
            "root_link": "base",
            "links": [
                {"name": "base", "parent": None, "anchor_zup": [0, 0, 0]},
                {"name": "turret", "parent": "base", "anchor_zup": [0, 0, 0.2]},
                {"name": "arm", "parent": "turret", "anchor_zup": [0, 0, 0.5]},
                {"name": "barrel", "parent": "arm", "anchor_zup": [0, 0.3, 0.5]},
                {"name": "pist_cyl", "parent": "turret", "anchor_zup": [0.1, 0.1, 0.3]},
                {"name": "pist_rod", "parent": "arm", "anchor_zup": [0.1, 0.25, 0.45]},
            ],
            "joints": {
                "yaw": {
                    "parent": "base",
                    "child": "turret",
                    "type": "hinge",
                    "anchor_zup": [0, 0, 0.2],
                    "axis_zup": [0, 0, 1],
                    "range": [-180, 180],
                },
                "pitch": {
                    "parent": "turret",
                    "child": "arm",
                    "type": "hinge",
                    "anchor_zup": [0, 0, 0.5],
                    "axis_zup": [1, 0, 0],
                    "range": [0, 60],
                },
                "recoil": {
                    "parent": "arm",
                    "child": "barrel",
                    "type": "slider",
                    "anchor_zup": [0, 0.3, 0.5],
                    "axis_zup": [0, -1, 0],
                    "range": [0, 0.14],
                },
            },
            "pistons": [
                {
                    "name": "elev_piston",
                    "base": "turret",
                    "target": "arm",
                    "base_anchor_zup": [0.1, 0.1, 0.3],
                    "target_anchor_zup": [0.1, 0.25, 0.45],
                    "stroke": [0.1, 0.35],
                    "cylinder_link": "pist_cyl",
                    "rod_link": "pist_rod",
                }
            ],
            "params": {
                "yaw": {"joint": "yaw", "from": 0, "to": 120},
                "pitch": {"joint": "pitch", "from": 0, "to": 60},
                "recoil": {"joint": "recoil", "from": 0, "to": 0.14, "bones": ["barrel"]},
            },
        }
    )

    assert m.param_bones("yaw") == ["turret"]
    assert m.param_bones("pitch") == ["arm", "pist_cyl", "pist_rod"]
    assert m.param_bones("recoil") == ["barrel"]

    extras = m.to_godot_extras()
    # Backward-compatible singular `bone` PLUS multi-bone `bones` list!
    assert extras["params"]["pitch"]["bone"] == "arm"
    assert extras["params"]["pitch"]["bones"] == ["arm", "pist_cyl", "pist_rod"]
    assert extras["params"]["yaw"]["bone"] == "turret"
    assert extras["params"]["yaw"]["bones"] == ["turret"]


def test_analytical_piston_dual_aim_and_stroke_guard() -> None:
    """Analytical coaxial piston solver guarantees 0.0 mm pin/coax err and enforces stroke."""
    import math

    from sdc_engine.glb.math3d import QUAT_IDENTITY, RigidXform, q_from_axis_angle
    from sdc_engine.glb.splice import MotionClipData, _apply_analytical_pistons

    root_dir = Path(__file__).resolve().parent.parent
    m = AssetManifest.load(root_dir / "assets" / "hero_turret" / "manifest.json")
    n = 7
    times = [i / (n - 1) for i in range(n)]
    ident = [RigidXform(rot=QUAT_IDENTITY, trans=(0.0, 0.0, 0.0))] * n
    # Rotate arm about +X around Y-up pivot (0, 0.500, 0) from 0..60 deg
    arm_frames = []
    for t in times:
        q = q_from_axis_angle((1.0, 0.0, 0.0), math.radians(60.0 * t))
        pivot = (0.0, 0.500, 0.0)
        p_xf = RigidXform(rot=q, trans=(0.0, 0.0, 0.0)).apply(pivot)
        arm_frames.append(RigidXform(rot=q, trans=(-p_xf[0], pivot[1] - p_xf[1], -p_xf[2])))

    tracks = {lk.name: list(ident) for lk in m.links}
    tracks["arm"] = arm_frames
    clip = MotionClipData(
        name="pitch_param", times=times, tracks=tracks, is_single_param=True, param_name="pitch"
    )
    rep = _apply_analytical_pistons(m, clip)
    assert rep["hyd_left"]["rest_stroke_mm"] == pytest.approx(300.0, abs=1e-4)
    assert rep["hyd_left"]["max_stroke_mm"] == pytest.approx(441.1, abs=0.2)
    assert rep["hyd_left"]["max_pin_detach_mm"] < 1e-6
    assert rep["hyd_left"]["max_coaxial_err_mm"] < 1e-6
    assert rep["hyd_right"]["max_coaxial_err_mm"] < 1e-6

    # Over-pitching to 110 deg must breach stroke [0.295, 0.450] m and raise ValueError.
    q_bad = q_from_axis_angle((1.0, 0.0, 0.0), math.radians(110.0))
    pb = RigidXform(rot=q_bad, trans=(0.0, 0.0, 0.0)).apply((0.0, 0.5, 0.0))
    bad_tracks = {lk.name: [ident[0]] for lk in m.links}
    bad_tracks["arm"] = [RigidXform(rot=q_bad, trans=(-pb[0], 0.5 - pb[1], -pb[2]))]
    bad_clip = MotionClipData(
        name="overpitch", times=[0.0], tracks=bad_tracks, is_single_param=False
    )
    with pytest.raises(ValueError, match="outside declared bounds"):
        _apply_analytical_pistons(m, bad_clip)


def test_replace_glb_pbr_maps_prunes_old_images(tmp_path: Path) -> None:
    def _png(color: tuple[int, int, int], size: int = 16) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (size, size), color).save(buf, format="PNG")
        return buf.getvalue()

    glb = GlbDocument(
        doc={
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "base", "mesh": 0}],
            "meshes": [{"name": "base_m", "primitives": [{"attributes": {}, "material": 0}]}],
            "materials": [
                {
                    "name": "asset_baked_pbr",
                    "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
                },
                {"name": "collision_hull", "pbrMetallicRoughness": {}},
            ],
            "textures": [{"source": 0}],
            "images": [],
            "accessors": [],
            "bufferViews": [],
        },
        binary=bytearray(),
    )
    pos = pack_float_accessor(
        glb, [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], "VEC3", include_bounds=True, target=ARRAY_BUFFER
    )
    glb.doc["meshes"][0]["primitives"][0]["attributes"]["POSITION"] = pos
    old_bv = append_buffer_view(glb, _png((1, 2, 3), size=64))
    glb.doc["images"].append({"bufferView": old_bv, "mimeType": "image/png", "name": "old_tier1"})

    src = tmp_path / "tier1.glb"
    write_glb(src, glb)

    bc = tmp_path / "bc.png"
    orm = tmp_path / "orm.png"
    nrm = tmp_path / "nrm.png"
    bc.write_bytes(_png((200, 100, 50)))
    orm.write_bytes(_png((220, 90, 180)))
    nrm.write_bytes(_png((128, 128, 255)))

    dst = tmp_path / "tier2.glb"
    info = blender_cycles.replace_glb_pbr_maps(
        src, dst, basecolor_png=bc, orm_png=orm, normal_png=nrm, ao_strength=1.0
    )
    assert info["images"] == 3  # old Tier-1 image pruned!
    assert info["ao_strength"] == 1.0

    out = read_glb(dst)
    assert len(out.doc["images"]) == 3
    mat = out.doc["materials"][0]
    assert mat["occlusionTexture"]["index"] == mat["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"]
    assert mat["occlusionTexture"]["strength"] == 1.0
    assert mat["extras"]["sdc_bake_tier"] == "hero_cycles"
    for im in out.doc["images"]:
        bv = out.doc["bufferViews"][im["bufferView"]]
        assert bytes(out.binary[bv["byteOffset"] : bv["byteOffset"] + 8]) == PNG_MAGIC

    # Corrupt non-PNG rejected
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"NOT_A_PNG_DATA")
    with pytest.raises(ValueError, match="not a valid PNG"):
        blender_cycles.replace_glb_pbr_maps(src, dst, basecolor_png=bad, orm_png=orm, normal_png=nrm)


def test_bake_tier2_cycles_cli_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []

    def _png(path: Path) -> None:
        buf = io.BytesIO()
        Image.new("RGB", (8, 8), (128, 128, 255)).save(buf, format="PNG")
        path.write_bytes(buf.getvalue())

    def fake_exec(tool: str, cmd: list[str], **kwargs):
        captured.extend(cmd)
        od = Path(cmd[cmd.index("--out-dir") + 1])
        od.mkdir(parents=True, exist_ok=True)
        for name in ("cycles_basecolor.png", "cycles_orm.png", "cycles_normal.png", "cycles_isolated_ao.png"):
            _png(od / name)
        (od / "cycles_report.json").write_text(
            json.dumps(
                {
                    "ok": True,
                    "blender_version": "5.3.0",
                    "device": "CPU",
                    "bake_res": 1024,
                    "final_res": 512,
                    "supersampled": True,
                    "spp": 8,
                    "isolate_ao": "--isolate-ao" in cmd,
                    "mean_ao": 0.85,
                    "per_part_mean_ao": {"base": 0.85},
                    "uv_coverage_approx": 0.65,
                    "elapsed_ms": 12.0,
                    "outputs": {
                        "basecolor": str(od / "cycles_basecolor.png"),
                        "orm": str(od / "cycles_orm.png"),
                        "normal": str(od / "cycles_normal.png"),
                        "ao_debug": str(od / "cycles_isolated_ao.png"),
                    },
                }
            ),
            "utf-8",
        )
        return 0, 15.0, "", ""

    monkeypatch.setattr(blender_cycles, "exec_subprocess", fake_exec)

    vis = tmp_path / "vis.glb"
    glb = GlbDocument(
        doc={
            "asset": {"version": "2.0"},
            "materials": [{"name": "asset_baked_pbr", "pbrMetallicRoughness": {}}],
            "meshes": [],
            "accessors": [],
            "bufferViews": [],
        },
        binary=bytearray(),
    )
    write_glb(vis, glb)
    hi = tmp_path / "hi.glb"
    hi.write_bytes(b"stub")

    res = blender_cycles.bake_tier2_cycles(
        Path("/fake/blender"),
        vis,
        tmp_path / "hero.glb",
        tmp_path / "cycles",
        hi_glb=hi,
        res=1024,
        downsample=512,
        spp=8,
        isolate_ao=True,
    )
    assert "--background" in captured
    assert "--factory-startup" in captured
    assert "--python-exit-code" in captured
    assert "--isolate-ao" in captured
    assert "--hi-glb" in captured
    assert res.metrics["ao_mode_result"] == "cycles_isolated_part"
    assert res.metrics["supersampled"] is True
