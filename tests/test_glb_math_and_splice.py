"""Unit tests for glTF math3d, unquantized enforcement, Mode A/B splicing, and #115869."""

from __future__ import annotations

import math
import struct
from pathlib import Path

import pytest

from sdc_engine.glb.io import (
    ARRAY_BUFFER,
    ELEMENT_ARRAY_BUFFER,
    GlbDocument,
    append_accessor,
    assert_unquantized,
    pack_float_accessor,
    read_glb,
    write_glb,
)
from sdc_engine.glb.math3d import (
    QUAT_IDENTITY,
    RigidXform,
    q_from_axis_angle,
    v_dist,
    yup_to_zup_vec3,
    zup_to_yup_vec3,
)
from sdc_engine.glb.splice import splice_asset
from sdc_engine.glb.verify import verify_godot_glb
from sdc_engine.schema import AssetManifest


def _two_link_manifest(mode: str = "skeleton") -> AssetManifest:
    return AssetManifest.from_dict(
        {
            "schema": "anymachine.sdc/v1",
            "asset": "mini_arm",
            "kind": "articulated",
            "splice_mode": mode,
            "root_link": "base",
            "links": [
                {"name": "base", "parent": None, "anchor_zup": [0.0, 0.0, 0.0]},
                {"name": "turret", "parent": "base", "anchor_zup": [0.0, 0.0, 0.5]},
                {"name": "arm", "parent": "turret", "anchor_zup": [0.0, 0.0, 1.0]},
            ],
            "joints": {
                "yaw": {
                    "parent": "base",
                    "child": "turret",
                    "type": "hinge",
                    "anchor_zup": [0.0, 0.0, 0.5],
                    "axis_zup": [0.0, 0.0, 1.0],
                    "range": [0.0, 90.0],
                },
                "pitch": {
                    "parent": "turret",
                    "child": "arm",
                    "type": "hinge",
                    "anchor_zup": [0.0, 0.0, 1.0],
                    "axis_zup": [1.0, 0.0, 0.0],
                    "range": [0.0, 60.0],
                },
            },
            "params": {
                "yaw": {"clip": "yaw_param", "joint": "yaw", "from": 0.0, "to": 90.0},
            },
        }
    )


def _add_tri_mesh(glb: GlbDocument, name: str, pts: list[tuple[float, float, float]], mat_id: int = 0) -> int:
    pos = pack_float_accessor(glb, pts, "VEC3", include_bounds=True, target=ARRAY_BUFFER)
    nrm = pack_float_accessor(glb, [(0.0, 1.0, 0.0)] * 3, "VEC3", target=ARRAY_BUFFER)
    uv = pack_float_accessor(glb, [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0)], "VEC2", target=ARRAY_BUFFER)
    tan = pack_float_accessor(glb, [(1.0, 0.0, 0.0, 1.0)] * 3, "VEC4", target=ARRAY_BUFFER)
    idx = append_accessor(glb, struct.pack("<3I", 0, 1, 2), 5125, "SCALAR", 3, target=ELEMENT_ARRAY_BUFFER)
    m_idx = len(glb.doc["meshes"])
    glb.doc["meshes"].append(
        {
            "name": name,
            "primitives": [
                {
                    "attributes": {"POSITION": pos, "NORMAL": nrm, "TEXCOORD_0": uv, "TANGENT": tan},
                    "indices": idx,
                    "material": mat_id,
                }
            ],
        }
    )
    return m_idx


def _make_visual_and_motion(
    tmp_path: Path, *, inject_arm_drift_deg: float = 0.0
) -> tuple[Path, Path]:
    vis = GlbDocument(
        doc={
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0, 1, 2, 3, 4, 5]}],
            "nodes": [],
            "meshes": [],
            "materials": [{"name": "pbr", "pbrMetallicRoughness": {}}],
            "accessors": [],
            "bufferViews": [],
        },
        binary=bytearray(),
    )
    pts_map = {
        "base": [(0.0, 0.0, 0.0), (0.2, 0.0, 0.0), (0.0, 0.2, -0.2)],
        "turret": [(0.0, 0.5, 0.0), (0.2, 0.5, 0.0), (0.0, 0.7, -0.2)],
        "arm": [(0.0, 1.0, 0.0), (0.1, 1.0, 0.0), (0.0, 1.0, -0.8)],
    }
    for lname in ("base", "turret", "arm"):
        m = _add_tri_mesh(vis, f"{lname}_m", pts_map[lname])
        vis.doc["nodes"].append({"name": lname, "mesh": m})
    for lname in ("base", "turret", "arm"):
        m = _add_tri_mesh(vis, f"UCX_{lname}_01_m", pts_map[lname])
        vis.doc["nodes"].append({"name": f"UCX_{lname}_01", "mesh": m})
    vis_path = tmp_path / "visual.glb"
    write_glb(vis_path, vis)

    # Synthetic BoneDry flat world-space rigid yaw 0 -> 90 deg about +Y at pivot (0, 0.5, 0).
    mot = GlbDocument(
        doc={
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0, 1, 2]}],
            "nodes": [
                {"name": "base", "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]},
                {"name": "turret", "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]},
                {"name": "arm", "translation": [0, 0, 0], "rotation": [0, 0, 0, 1], "scale": [1, 1, 1]},
            ],
            "accessors": [],
            "bufferViews": [],
            "animations": [{"name": "yaw_param", "samplers": [], "channels": []}],
        },
        binary=bytearray(),
    )
    times = [0.0, 0.5, 1.0]
    t_acc = pack_float_accessor(mot, [(t,) for t in times], "SCALAR", include_bounds=True)
    samplers = mot.doc["animations"][0]["samplers"]
    channels = mot.doc["animations"][0]["channels"]

    pivot_turret = RigidXform(QUAT_IDENTITY, (0.0, 0.5, 0.0))
    pivot_arm = RigidXform(QUAT_IDENTITY, (0.0, 1.0, 0.0))

    for n_idx, lname in enumerate(("base", "turret", "arm")):
        ts_out = []
        rs_out = []
        for t in times:
            if lname == "base":
                tw = RigidXform()
            else:
                q_yaw = q_from_axis_angle((0.0, 1.0, 0.0), math.radians(90.0 * t))
                tw_turret = pivot_turret.compose(RigidXform(q_yaw, (0.0, 0.0, 0.0))).compose(
                    pivot_turret.inverse()
                )
                if lname == "arm" and inject_arm_drift_deg != 0.0:
                    q_err = q_from_axis_angle((1.0, 0.0, 0.0), math.radians(inject_arm_drift_deg * t))
                    mw_arm = tw_turret.compose(pivot_arm).compose(RigidXform(q_err, (0.0, 0.0, 0.0)))
                    tw = mw_arm.compose(pivot_arm.inverse())
                else:
                    tw = tw_turret
            ts_out.append(tw.trans)
            rs_out.append(tw.rot)
        pa = pack_float_accessor(mot, ts_out, "VEC3")
        ra = pack_float_accessor(mot, rs_out, "VEC4")
        sp = len(samplers)
        samplers.append({"input": t_acc, "output": pa, "interpolation": "LINEAR"})
        channels.append({"sampler": sp, "target": {"node": n_idx, "path": "translation"}})
        sr = len(samplers)
        samplers.append({"input": t_acc, "output": ra, "interpolation": "LINEAR"})
        channels.append({"sampler": sr, "target": {"node": n_idx, "path": "rotation"}})

    mot_path = tmp_path / "yaw.glb"
    write_glb(mot_path, mot)
    return vis_path, mot_path


def test_coord_roundtrip_and_rigid_inverse() -> None:
    v = (1.25, -3.4, 0.77)
    assert v_dist(yup_to_zup_vec3(zup_to_yup_vec3(v)), v) < 1e-12
    xf = RigidXform(q_from_axis_angle((0.3, 0.7, -0.2), 1.13), (2.0, -1.5, 4.2))
    assert v_dist(xf.inverse().apply(xf.apply(v)), v) < 1e-12


def test_assert_unquantized_rejects_khr_and_i16() -> None:
    g1 = GlbDocument(doc={"extensionsUsed": ["KHR_mesh_quantization"]}, binary=bytearray())
    with pytest.raises(ValueError, match="KHR_mesh_quantization"):
        assert_unquantized(g1, "test")
    g2 = GlbDocument(
        doc={
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "accessors": [{"componentType": 5122, "type": "VEC3", "count": 3}],
        },
        binary=bytearray(),
    )
    with pytest.raises(ValueError, match="componentType=5122"):
        assert_unquantized(g2, "test")


def test_mode_b_skeleton_splice_and_verify(tmp_path: Path) -> None:
    vis, mot = _make_visual_and_motion(tmp_path)
    out = tmp_path / "out_mode_b.glb"
    rep = splice_asset(vis, _two_link_manifest("skeleton"), [("yaw_param", mot)], out)
    assert rep["max_skin_math_err_m"] < 1e-12
    assert rep["clips"][0]["active_bones"] == ["turret"]
    assert rep["clips"][0]["channel_count"] == 1  # pure hinge rotation only!

    vrep = verify_godot_glb(out, expect_mode="skeleton", expect_clips=["yaw_param"])
    assert vrep["ok"] is True
    assert vrep["skins"] == 1
    assert vrep["joint_count"] == 3
    assert vrep["collision_nodes"] == 3
    assert vrep["bug_115869_clean"] is True


def test_mode_b_rejects_unlocked_hinge_drift(tmp_path: Path) -> None:
    vis, mot = _make_visual_and_motion(tmp_path, inject_arm_drift_deg=0.95)
    out = tmp_path / "bad.glb"
    with pytest.raises(ValueError, match="locked hinge link 'arm' drifted"):
        splice_asset(vis, _two_link_manifest("skeleton"), [("yaw_param", mot)], out)


def test_verify_rejects_godot_115869_mesh_suffix(tmp_path: Path) -> None:
    vis, mot = _make_visual_and_motion(tmp_path)
    out = tmp_path / "flat.glb"
    splice_asset(vis, _two_link_manifest("flat"), [("yaw_param", mot)], out, mode="flat")
    glb = read_glb(out)
    glb.doc["meshes"][-1]["name"] = "arm_col_01-convcolonly"  # forbidden!
    broken = tmp_path / "broken_115869.glb"
    write_glb(broken, glb)
    with pytest.raises(ValueError, match="#115869"):
        verify_godot_glb(broken, expect_mode="flat")
