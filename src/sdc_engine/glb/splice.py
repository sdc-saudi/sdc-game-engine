"""Clean-room MIT multi-clip GLB splicer (Mode A flat + Mode B Skeleton3D).

Combines an unquantized `hullyeah` visual `.glb` (preserving `TEXCOORD_0`,
`VEC4 TANGENT`, embedded PNG Normal/ORM/Albedo maps, LODs, and `UCX_*` convex
collision hulls) with zero or more baked rigid `bonedry` motion `.glb` clips.

Supported modes:
  - **Mode A (`flat`):** Static props or flat world-space animated link nodes.
  - **Mode B (`skeleton`, default for articulated assets):** Converts BoneDry's
    flat world-space rigid tracks `T^W_i(k)` into a TRUE nested glTF `skins[0]`
    (`Skeleton3D` in Godot 4.7.2) with exact bind pivots `B_i = (I, p_i)`,
    `inverseBindMatrices[i] = B_i^-1`, unified single-draw-call rigid skinning
    (`JOINTS_0` + `WEIGHTS_0`), parent-relative local tracks
    `M^L_i(k) = (M^W_parent(k))^-1 * M^W_i(k)`, hemisphere-aligned quaternions,
    and **sparse channel pruning** on single-parameter `*_param` clips so Godot
    `AnimationTree` blends multiple independent `0..1` parameters simultaneously
    with zero overwrite.

Godot 4.7.2 collision guarantee (#115869):
  - `-convcolonly` is applied STRICTLY to glTF `nodes[i].name`.
  - `meshes[m].name` ALWAYS receives a clean suffix-free identifier (`*_mesh`).
"""

from __future__ import annotations

import copy
import json
import re
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdc_engine.glb.io import (
    ARRAY_BUFFER,
    ELEMENT_ARRAY_BUFFER,
    GlbDocument,
    append_accessor,
    assert_unquantized,
    pack_float_accessor,
    read_glb,
    translate_node_meshes,
    unpack_accessor,
    write_glb,
)
from sdc_engine.glb.math3d import (
    QUAT_IDENTITY,
    Quat,
    RigidXform,
    Vec3,
    mat4_col_major_translation,
    q_align_hemisphere,
    q_angle_rad,
    q_conj,
    q_from_unit_vecs,
    q_mul,
    q_norm,
    q_off_axis_tilt_deg,
    q_rotate_vec3,
    v_dist,
    v_len,
    v_neg,
    v_norm,
    v_scale,
    v_sub,
    zup_to_yup_vec3,
)
from sdc_engine.schema import AssetManifest

GODOT_COLLISION_SUFFIXES = ("-col", "-colonly", "-convcol", "-convcolonly")


@dataclass(frozen=True)
class MotionClipData:
    name: str
    times: list[float]
    tracks: dict[str, list[RigidXform]]  # link_name -> per-frame world RigidXform
    is_single_param: bool
    param_name: str | None = None


def _load_motion_clip(
    clip_name: str,
    motion_path: Path,
    expected_links: set[str],
    *,
    is_single_param: bool,
    param_name: str | None = None,
) -> MotionClipData:
    rig = read_glb(motion_path)
    assert_unquantized(rig, f"motion:{motion_path.name}")
    if rig.doc.get("skins"):
        raise ValueError(f"{motion_path}: skinned input clip is not supported by rigid splicer")
    anims = rig.doc.get("animations", [])
    if len(anims) != 1:
        raise ValueError(f"{motion_path}: expected 1 animation clip, found {len(anims)}")
    anim = anims[0]
    nodes = rig.doc["nodes"]

    times: list[float] | None = None
    raw_t: dict[str, list[Vec3]] = {}
    raw_r: dict[str, list[Quat]] = {}

    for ch in anim.get("channels", ()):
        target = ch["target"]
        prop = target["path"]
        link_node = nodes[int(target["node"])]
        lname = str(link_node["name"])
        if lname not in expected_links:
            raise ValueError(f"{motion_path}: channel targets unknown link {lname!r}")
        if prop not in ("translation", "rotation"):
            raise ValueError(f"{motion_path}: unsupported rigid channel path {prop!r} on {lname!r}")
        t_bind = link_node.get("translation", [0.0, 0.0, 0.0])
        r_bind = link_node.get("rotation", [0.0, 0.0, 0.0, 1.0])
        s_bind = link_node.get("scale", [1.0, 1.0, 1.0])
        if (
            any(abs(float(x)) > 1e-6 for x in t_bind)
            or any(abs(float(a) - b) > 1e-6 for a, b in zip(r_bind, QUAT_IDENTITY, strict=True))
            or any(abs(float(x) - 1.0) > 1e-6 for x in s_bind)
        ):
            raise ValueError(f"{motion_path}: non-identity bind transform on BoneDry node {lname!r}")

        sampler = anim["samplers"][int(ch["sampler"])]
        stamps = [float(r[0]) for r in unpack_accessor(rig, int(sampler["input"]))]
        if not stamps:
            raise ValueError(f"{motion_path}: empty time sampler on {lname}/{prop}")
        if times is None:
            times = stamps
        elif len(stamps) != len(times) or any(
            abs(a - b) > 1e-6 for a, b in zip(stamps, times, strict=True)
        ):
            raise ValueError(f"{motion_path}: mismatched timestamps on {lname}/{prop}")

        vals = unpack_accessor(rig, int(sampler["output"]))
        if len(vals) != len(times):
            raise ValueError(f"{motion_path}: sample count mismatch on {lname}/{prop}")
        if prop == "translation":
            raw_t[lname] = [(float(v[0]), float(v[1]), float(v[2])) for v in vals]
        else:
            raw_r[lname] = [q_norm((float(v[0]), float(v[1]), float(v[2]), float(v[3]))) for v in vals]

    if times is None:
        raise ValueError(f"{motion_path}: clip contains no channels")
    if set(raw_t.keys()) != expected_links or set(raw_r.keys()) != expected_links:
        missing_t = sorted(expected_links - set(raw_t.keys()))
        missing_r = sorted(expected_links - set(raw_r.keys()))
        raise ValueError(
            f"{motion_path}: missing tracks (translation={missing_t}, rotation={missing_r})"
        )

    tracks = {
        lname: [RigidXform(rot=raw_r[lname][k], trans=raw_t[lname][k]) for k in range(len(times))]
        for lname in sorted(expected_links)
    }
    return MotionClipData(
        name=clip_name,
        times=times,
        tracks=tracks,
        is_single_param=is_single_param,
        param_name=param_name,
    )


def _classify_visual_nodes(
    doc: dict[str, Any], link_names: set[str]
) -> tuple[dict[str, int], dict[str, list[int]], dict[str, list[int]]]:
    """Partition flat unquantized Hullyeah nodes into links, UCX hulls, and LODs."""
    nodes = doc.get("nodes", [])
    seen: set[str] = set()
    link_idx: dict[str, int] = {}
    hulls: dict[str, list[int]] = {k: [] for k in sorted(link_names)}
    lods: dict[str, list[int]] = {k: [] for k in sorted(link_names)}

    for idx, node in enumerate(nodes):
        name = node.get("name")
        if not name or name in seen:
            raise ValueError(f"Visual GLB must have unique non-empty node names; bad node {idx}: {name!r}")
        seen.add(name)
        extra_keys = set(node.keys()) - {"mesh", "name", "extras"}
        if extra_keys:
            raise ValueError(
                f"Visual GLB node {name!r} has non-flat keys {sorted(extra_keys)}; "
                "expected flat identity unquantized Hullyeah nodes"
            )
        if name in link_names:
            link_idx[name] = idx
            continue
        hull_owners = [
            owner
            for owner in link_names
            if re.fullmatch(rf"UCX_{re.escape(owner)}(?:_\d+)?", name)
        ]
        lod_owners = [
            owner
            for owner in link_names
            if re.fullmatch(rf"{re.escape(owner)}_LOD\d+", name)
        ]
        if len(hull_owners) == 1:
            hulls[hull_owners[0]].append(idx)
        elif len(lod_owners) == 1:
            lods[lod_owners[0]].append(idx)
        else:
            raise ValueError(f"Cannot resolve unique owner link for helper node {name!r}")

    missing = sorted(link_names - set(link_idx.keys()))
    if missing:
        raise ValueError(f"Visual GLB is missing link node(s) declared in manifest: {missing}")
    return link_idx, hulls, lods


def _clean_hull_name_godot(
    doc: dict[str, Any],
    node_idx: int,
    owner: str,
    ordinal: int,
    suffix: str,
    *,
    layer: int,
    mask: int,
) -> str:
    """Apply collision suffix STRICTLY to glTF node name, never mesh name (#115869)."""
    node = doc["nodes"][node_idx]
    new_node_name = f"{owner}_col_{ordinal:02d}{suffix}"
    node["name"] = new_node_name
    node["extras"] = {
        "sdc_collider": True,
        "owner_bone": owner,
        "collision_layer": layer,
        "collision_mask": mask,
    }
    mesh_idx = node.get("mesh")
    if mesh_idx is not None:
        doc["meshes"][int(mesh_idx)]["name"] = f"{owner}_col_{ordinal:02d}_mesh"
    return new_node_name


def _apply_analytical_pistons(
    manifest: AssetManifest,
    clip: MotionClipData,
    *,
    stroke_tol_m: float = 5.0e-4,
) -> dict[str, dict[str, float]]:
    """Replace custom piston `cylinder_link`/`rod_link` tracks with exact dual-aim kinematics.

    For each declared piston with Sculta-authored `cylinder_link` / `rod_link`:
      - Tracks world anchor points `p_base(k) = T_base(k) * A0` and `p_target(k) = T_target(k) * B0`.
      - Enforces `[stroke_min, stroke_max]` bounds with strict tolerance.
      - Computes twist-free shortest-arc rotation relative to `base` (`u0 -> u_local(k)`),
        guaranteeing zero clevis detachment (`0.0 mm`) and exact coaxiality (`< 1e-12 mm`)
        at every keyframe in both Mode A (`flat`) and Mode B (`skeleton`).
    """
    metrics: dict[str, dict[str, float]] = {}
    if not manifest.pistons:
        return metrics
    n_frames = len(clip.times)
    for pist in manifest.pistons:
        if not pist.cylinder_link and not pist.rod_link:
            continue
        a0 = zup_to_yup_vec3(pist.base_anchor_zup)
        b0 = zup_to_yup_vec3(pist.target_anchor_zup)
        d0 = v_sub(b0, a0)
        l0 = v_len(d0)
        if l0 < 1e-6:
            raise ValueError(f"Piston {pist.name!r}: base and target anchors coincide")
        u0 = v_norm(d0)
        base_frames = clip.tracks[pist.base]
        tgt_frames = clip.tracks[pist.target]
        cyl_frames: list[RigidXform] = []
        rod_frames: list[RigidXform] = []
        min_s = float("inf")
        max_s = 0.0
        max_coax_mm = 0.0
        max_pin_mm = 0.0
        s_lo, s_hi = pist.stroke
        for k in range(n_frames):
            tb = base_frames[k]
            tt = tgt_frames[k]
            pk_b = tb.apply(a0)
            pk_t = tt.apply(b0)
            dk = v_sub(pk_t, pk_b)
            sk = v_len(dk)
            if sk < s_lo - stroke_tol_m or sk > s_hi + stroke_tol_m:
                raise ValueError(
                    f"Clip {clip.name!r} piston {pist.name!r} frame {k}: stroke {sk:.5f} m "
                    f"outside declared bounds [{s_lo:.5f}, {s_hi:.5f}] m"
                )
            min_s = min(min_s, sk)
            max_s = max(max_s, sk)
            uk = v_scale(dk, 1.0 / sk)
            # Compute aim arc inside base's rotated frame so yaw introduces zero twist.
            u_local = q_rotate_vec3(q_conj(tb.rot), uk)
            q_aim_local = q_from_unit_vecs(u0, u_local)
            r_world = q_norm(q_mul(tb.rot, q_aim_local))
            xf_cyl = RigidXform(rot=r_world, trans=v_sub(pk_b, q_rotate_vec3(r_world, a0)))
            xf_rod = RigidXform(rot=r_world, trans=v_sub(pk_t, q_rotate_vec3(r_world, b0)))
            cyl_frames.append(xf_cyl)
            rod_frames.append(xf_rod)
            # Check pin lock & coaxial ray error at midpoint sample along u0.
            pin_err = max(v_dist(xf_cyl.apply(a0), pk_b), v_dist(xf_rod.apply(b0), pk_t))
            mid_cyl = q_rotate_vec3(xf_cyl.rot, u0)
            coax_err = v_dist(mid_cyl, uk) * (0.5 * l0)
            max_pin_mm = max(max_pin_mm, pin_err * 1000.0)
            max_coax_mm = max(max_coax_mm, coax_err * 1000.0)

        if pist.cylinder_link:
            clip.tracks[pist.cylinder_link] = cyl_frames
        if pist.rod_link:
            clip.tracks[pist.rod_link] = rod_frames
        metrics[pist.name] = {
            "rest_stroke_mm": round(l0 * 1000.0, 4),
            "min_stroke_mm": round(min_s * 1000.0, 4),
            "max_stroke_mm": round(max_s * 1000.0, 4),
            "max_pin_detach_mm": round(max_pin_mm, 6),
            "max_coaxial_err_mm": round(max_coax_mm, 6),
        }
    return metrics


def _set_ao_strength(doc: dict[str, Any], *, keep_ao: bool) -> None:
    for mat in doc.get("materials", ()):
        if "occlusionTexture" in mat:
            mat["occlusionTexture"]["strength"] = 1.0 if keep_ao else 0.0


def _check_single_param_drift(
    manifest: AssetManifest,
    clip: MotionClipData,
    local_tracks: dict[str, list[RigidXform]],
    rest_local_t: dict[str, Vec3],
    *,
    max_locked_hinge_deg: float,
    max_locked_slider_rot_deg: float,
    max_locked_slider_trans_mm: float,
    max_driven_off_axis_deg: float,
) -> dict[str, Any]:
    """Validate precision on driven and locked joints for a single-param clip."""
    if not clip.param_name or clip.param_name not in manifest.params:
        return {}
    pm = manifest.params[clip.param_name]
    jspec = manifest.joints[pm.joint]
    driven_child = jspec.child
    axis_yup = zup_to_yup_vec3(jspec.axis_zup)
    joint_by_child = {j.child: j for j in manifest.joints.values()}
    piston_links = {
        x
        for p in manifest.pistons
        for x in (p.cylinder_link, p.rod_link)
        if x is not None
    }

    max_locked_hinge = 0.0
    worst_hinge = ""
    max_locked_slider_rot = 0.0
    worst_slider_rot = ""
    max_locked_slider_tr_mm = 0.0
    worst_slider_tr = ""
    max_driven_off_deg = 0.0

    for lname, frames in local_tracks.items():
        if lname == manifest.root_link or lname in piston_links:
            continue
        if lname == driven_child:
            if jspec.type == "hinge":
                for xf in frames:
                    tilt = q_off_axis_tilt_deg(xf.rot, axis_yup)
                    if tilt > max_driven_off_deg:
                        max_driven_off_deg = tilt
            continue
        child_j = joint_by_child.get(lname)
        jtype = child_j.type if child_j else "fixed"
        rt = rest_local_t[lname]
        if jtype == "slider":
            for xf in frames:
                ang_deg = q_angle_rad(xf.rot) * (180.0 / 3.141592653589793)
                if ang_deg > max_locked_slider_rot:
                    max_locked_slider_rot = ang_deg
                    worst_slider_rot = lname
                d_mm = v_dist(xf.trans, rt) * 1000.0
                if d_mm > max_locked_slider_tr_mm:
                    max_locked_slider_tr_mm = d_mm
                    worst_slider_tr = lname
        else:
            for xf in frames:
                ang_deg = q_angle_rad(xf.rot) * (180.0 / 3.141592653589793)
                if ang_deg > max_locked_hinge:
                    max_locked_hinge = ang_deg
                    worst_hinge = lname

    if max_locked_hinge > max_locked_hinge_deg:
        raise ValueError(
            f"Clip {clip.name!r}: locked hinge link {worst_hinge!r} drifted "
            f"{max_locked_hinge:.4f} deg (limit {max_locked_hinge_deg:.4f} deg). "
            "Ensure un-actuated joints are explicitly locked via actuate(..., from=rest, to=rest)."
        )
    if max_locked_slider_tr_mm > max_locked_slider_trans_mm:
        raise ValueError(
            f"Clip {clip.name!r}: locked slider link {worst_slider_tr!r} slid "
            f"{max_locked_slider_tr_mm:.4f} mm (limit {max_locked_slider_trans_mm:.4f} mm)."
        )
    if max_locked_slider_rot > max_locked_slider_rot_deg:
        raise ValueError(
            f"Clip {clip.name!r}: locked slider link {worst_slider_rot!r} rotated "
            f"{max_locked_slider_rot:.4f} deg (limit {max_locked_slider_rot_deg:.4f} deg)."
        )
    if max_driven_off_deg > max_driven_off_axis_deg:
        raise ValueError(
            f"Clip {clip.name!r}: driven link {driven_child!r} tilted "
            f"{max_driven_off_deg:.4f} deg off hinge axis (limit {max_driven_off_axis_deg:.4f} deg)."
        )

    slider_children = {j.child for j in manifest.joints.values() if j.type == "slider"}
    max_trans_drift_m = 0.0
    for lname, frames in local_tracks.items():
        if lname in slider_children:
            continue
        rt = rest_local_t[lname]
        for xf in frames:
            d = v_dist(xf.trans, rt)
            if d > max_trans_drift_m:
                max_trans_drift_m = d

    return {
        "driven_joint": pm.joint,
        "driven_link": driven_child,
        "max_driven_off_axis_deg": round(max_driven_off_deg, 5),
        "max_locked_joint_deg": round(max_locked_hinge, 5),
        "worst_locked_hinge": worst_hinge or None,
        "max_locked_slider_rot_deg": round(max_locked_slider_rot, 5),
        "max_locked_slider_trans_mm": round(max_locked_slider_tr_mm, 4),
        "max_non_slider_trans_drift_mm": round(max_trans_drift_m * 1000.0, 4),
    }


def _build_unified_skinned_mesh(
    glb: GlbDocument,
    ordered_link_names: list[str],
    link_node_idx: dict[str, int],
    mesh_name: str,
) -> dict[str, Any]:
    """Merge all link visual primitives grouped by material into 1 skinned glTF mesh."""
    use_u16_joints = len(ordered_link_names) > 255
    joint_ctype = 5123 if use_u16_joints else 5121
    joint_fmt = "<HHHH" if use_u16_joints else "<BBBB"

    # Bucket primitives by material index (None supported).
    buckets: dict[int | None, list[tuple[int, dict[str, Any]]]] = {}
    for j_idx, lname in enumerate(ordered_link_names):
        m_idx = int(glb.doc["nodes"][link_node_idx[lname]]["mesh"])
        mesh = glb.doc["meshes"][m_idx]
        for prim in mesh.get("primitives", ()):
            mat_id = prim.get("material")
            buckets.setdefault(int(mat_id) if mat_id is not None else None, []).append((j_idx, prim))

    out_primitives: list[dict[str, Any]] = []
    for mat_id, items in buckets.items():
        all_have_normal = all("NORMAL" in p["attributes"] for _, p in items)
        all_have_tangent = all("TANGENT" in p["attributes"] for _, p in items)
        all_have_uv0 = all("TEXCOORD_0" in p["attributes"] for _, p in items)
        all_have_color0 = all("COLOR_0" in p["attributes"] for _, p in items)

        pos_rows: list[tuple[float, float, float]] = []
        nrm_rows: list[tuple[float, float, float]] = []
        tan_rows: list[tuple[float, float, float, float]] = []
        uv0_rows: list[tuple[float, float]] = []
        col_rows: list[tuple[float, float, float, float]] = []
        joint_bytes = bytearray()
        weight_rows: list[tuple[float, float, float, float]] = []
        idx_list: list[int] = []

        j_struct = struct.Struct(joint_fmt)
        for j_idx, prim in items:
            attrs = prim["attributes"]
            base_v = len(pos_rows)
            p_data = unpack_accessor(glb, int(attrs["POSITION"]))
            v_count = len(p_data)
            pos_rows.extend((float(r[0]), float(r[1]), float(r[2])) for r in p_data)

            if all_have_normal:
                n_data = unpack_accessor(glb, int(attrs["NORMAL"]))
                nrm_rows.extend((float(r[0]), float(r[1]), float(r[2])) for r in n_data)
            if all_have_tangent:
                t_data = unpack_accessor(glb, int(attrs["TANGENT"]))
                tan_rows.extend((float(r[0]), float(r[1]), float(r[2]), float(r[3])) for r in t_data)
            if all_have_uv0:
                u_data = unpack_accessor(glb, int(attrs["TEXCOORD_0"]))
                uv0_rows.extend((float(r[0]), float(r[1])) for r in u_data)
            if all_have_color0:
                c_acc = glb.doc["accessors"][int(attrs["COLOR_0"])]
                c_data = unpack_accessor(glb, int(attrs["COLOR_0"]))
                scale = (
                    65535.0
                    if c_acc["componentType"] == 5123
                    else (255.0 if c_acc["componentType"] == 5121 else 1.0)
                )
                for r in c_data:
                    a = float(r[3]) / scale if len(r) == 4 else 1.0
                    col_rows.append((float(r[0]) / scale, float(r[1]) / scale, float(r[2]) / scale, a))

            packed_j = j_struct.pack(j_idx, 0, 0, 0)
            joint_bytes.extend(packed_j * v_count)
            weight_rows.extend([(1.0, 0.0, 0.0, 0.0)] * v_count)

            if "indices" in prim:
                raw_i = unpack_accessor(glb, int(prim["indices"]))
                idx_list.extend(base_v + int(r[0]) for r in raw_i)
            else:
                idx_list.extend(range(base_v, base_v + v_count))

        new_attrs: dict[str, int] = {
            "POSITION": pack_float_accessor(
                glb, pos_rows, "VEC3", include_bounds=True, target=ARRAY_BUFFER
            )
        }
        if all_have_normal:
            new_attrs["NORMAL"] = pack_float_accessor(glb, nrm_rows, "VEC3", target=ARRAY_BUFFER)
        if all_have_tangent:
            new_attrs["TANGENT"] = pack_float_accessor(glb, tan_rows, "VEC4", target=ARRAY_BUFFER)
        if all_have_uv0:
            new_attrs["TEXCOORD_0"] = pack_float_accessor(glb, uv0_rows, "VEC2", target=ARRAY_BUFFER)
        if all_have_color0:
            new_attrs["COLOR_0"] = pack_float_accessor(glb, col_rows, "VEC4", target=ARRAY_BUFFER)

        new_attrs["JOINTS_0"] = append_accessor(
            glb, bytes(joint_bytes), joint_ctype, "VEC4", len(pos_rows), target=ARRAY_BUFFER
        )
        new_attrs["WEIGHTS_0"] = pack_float_accessor(glb, weight_rows, "VEC4", target=ARRAY_BUFFER)

        idx_bytes = struct.pack(f"<{len(idx_list)}I", *idx_list)
        idx_acc = append_accessor(
            glb,
            idx_bytes,
            5125,
            "SCALAR",
            len(idx_list),
            min_vals=[0] if idx_list else None,
            max_vals=[max(idx_list)] if idx_list else None,
            target=ELEMENT_ARRAY_BUFFER,
        )
        new_prim: dict[str, Any] = {
            "attributes": new_attrs,
            "indices": idx_acc,
            "mode": 4,
        }
        if mat_id is not None:
            new_prim["material"] = mat_id
        out_primitives.append(new_prim)

    return {"name": mesh_name, "primitives": out_primitives}


def _compact_glb_unused(glb: GlbDocument) -> None:
    """Drop unreferenced meshes, accessors, and bufferViews after merging Mode B visual meshes."""
    used_meshes: set[int] = {int(n["mesh"]) for n in glb.doc.get("nodes", ()) if "mesh" in n}
    mesh_remap: dict[int, int] = {}
    new_meshes: list[dict[str, Any]] = []
    for old_m in sorted(used_meshes):
        mesh_remap[old_m] = len(new_meshes)
        new_meshes.append(glb.doc["meshes"][old_m])
    for n in glb.doc.get("nodes", ()):
        if "mesh" in n:
            n["mesh"] = mesh_remap[int(n["mesh"])]
    glb.doc["meshes"] = new_meshes

    used_accs: set[int] = set()
    for m in glb.doc.get("meshes", ()):
        for p in m.get("primitives", ()):
            used_accs.update(int(v) for v in p.get("attributes", {}).values())
            if "indices" in p:
                used_accs.add(int(p["indices"]))
            for tgt in p.get("targets", ()):
                used_accs.update(int(v) for v in tgt.values())
    for sk in glb.doc.get("skins", ()):
        if "inverseBindMatrices" in sk:
            used_accs.add(int(sk["inverseBindMatrices"]))
    for anim in glb.doc.get("animations", ()):
        for s in anim.get("samplers", ()):
            used_accs.add(int(s["input"]))
            used_accs.add(int(s["output"]))

    acc_remap: dict[int, int] = {}
    new_accs: list[dict[str, Any]] = []
    for old_a in sorted(used_accs):
        acc_remap[old_a] = len(new_accs)
        new_accs.append(glb.doc["accessors"][old_a])
    for m in glb.doc.get("meshes", ()):
        for p in m.get("primitives", ()):
            p["attributes"] = {k: acc_remap[int(v)] for k, v in p["attributes"].items()}
            if "indices" in p:
                p["indices"] = acc_remap[int(p["indices"])]
            for tgt in p.get("targets", ()):
                for k in list(tgt.keys()):
                    tgt[k] = acc_remap[int(tgt[k])]
    for sk in glb.doc.get("skins", ()):
        if "inverseBindMatrices" in sk:
            sk["inverseBindMatrices"] = acc_remap[int(sk["inverseBindMatrices"])]
    for anim in glb.doc.get("animations", ()):
        for s in anim.get("samplers", ()):
            s["input"] = acc_remap[int(s["input"])]
            s["output"] = acc_remap[int(s["output"])]
    glb.doc["accessors"] = new_accs

    used_bvs: set[int] = {
        int(a["bufferView"]) for a in glb.doc.get("accessors", ()) if "bufferView" in a
    }
    used_bvs.update(int(im["bufferView"]) for im in glb.doc.get("images", ()) if "bufferView" in im)
    old_bvs = glb.doc.get("bufferViews", [])
    old_bin = bytes(glb.binary)
    new_bvs: list[dict[str, Any]] = []
    new_bin = bytearray()
    bv_remap: dict[int, int] = {}
    for old_b in sorted(used_bvs):
        bv = dict(old_bvs[old_b])
        pad = (-len(new_bin)) % 4
        if pad:
            new_bin.extend(b"\0" * pad)
        off = int(bv.get("byteOffset", 0))
        length = int(bv["byteLength"])
        bv["buffer"] = 0
        bv["byteOffset"] = len(new_bin)
        new_bin.extend(old_bin[off : off + length])
        bv_remap[old_b] = len(new_bvs)
        new_bvs.append(bv)
    for a in glb.doc.get("accessors", ()):
        if "bufferView" in a:
            a["bufferView"] = bv_remap[int(a["bufferView"])]
    for im in glb.doc.get("images", ()):
        if "bufferView" in im:
            im["bufferView"] = bv_remap[int(im["bufferView"])]
    glb.doc["bufferViews"] = new_bvs
    glb.binary = new_bin


def splice_asset(
    visual_glb_path: Path,
    manifest: AssetManifest,
    motion_specs: list[tuple[str, Path]],
    out_glb_path: Path,
    *,
    mode: str | None = None,
    keep_ao: bool = True,
    ao_mode_result: str = "isolated_part",
    tier: str = "fast",
    collision_suffix: str = "-convcolonly",
    sparse_param_tracks: bool = True,
    rot_prune_rad: float = 2.0e-3,  # ~0.115 deg: prunes minor XPBD lock noise
    trans_prune_m: float = 2.5e-4,  # 0.25 mm: keeps real sliders, prunes hinge dust
    max_locked_tilt_deg: float = 0.25,  # tight hinge gate (rejects unlocked ~0.93+ deg drift)
    max_locked_slider_rot_deg: float = 1.25,  # passive XPBD prismatic angular compliance (pruned in Mode B)
    max_locked_slider_trans_mm: float = 0.50,  # rejects unlocked slider motion
    max_driven_off_axis_deg: float = 0.15,
) -> dict[str, Any]:
    """Splice visual GLB + BoneDry motion clips into a verified Godot 4.7.2 `.glb`."""
    if collision_suffix not in GODOT_COLLISION_SUFFIXES:
        raise ValueError(f"Unsupported Godot collision suffix: {collision_suffix!r}")
    effective_mode = mode or manifest.splice_mode
    if effective_mode not in ("flat", "skeleton"):
        raise ValueError(f"mode must be 'flat' or 'skeleton', got {effective_mode!r}")

    glb = read_glb(visual_glb_path)
    assert_unquantized(glb, f"splice:visual:{visual_glb_path.name}")

    ordered_links = manifest.topological_links()
    ordered_names = [lk.name for lk in ordered_links]
    link_set = set(ordered_names)
    link_idx, hulls_by_link, lods_by_link = _classify_visual_nodes(glb.doc, link_set)

    param_by_clip = {pm.clip: pm.name for pm in manifest.params.values()}
    clips = [
        _load_motion_clip(
            cname,
            mpath,
            link_set,
            is_single_param=cname in param_by_clip,
            param_name=param_by_clip.get(cname),
        )
        for cname, mpath in motion_specs
    ]
    piston_reports: dict[str, dict[str, dict[str, float]]] = {
        clip.name: _apply_analytical_pistons(manifest, clip) for clip in clips
    }

    layer = manifest.conditioning.collision_layer
    mask = manifest.conditioning.collision_mask
    extras_dict = manifest.to_godot_extras(ao_mode_result=ao_mode_result, tier=tier)
    extras_dict["splice_mode"] = effective_mode
    clip_reports: list[dict[str, Any]] = []
    hull_counts = {k: len(hulls_by_link[k]) for k in ordered_names}
    lod_counts = {k: len(lods_by_link[k]) for k in ordered_names}
    max_skin_equiv_err_m = 0.0

    if effective_mode == "flat" or manifest.kind == "static":
        nodes = glb.doc["nodes"]
        for owner in ordered_names:
            for ord_i, h_idx in enumerate(hulls_by_link[owner], start=1):
                _clean_hull_name_godot(
                    glb.doc, h_idx, owner, ord_i, collision_suffix, layer=layer, mask=mask
                )
                nodes[link_idx[owner]].setdefault("children", []).append(h_idx)
            for l_idx in lods_by_link[owner]:
                nodes[link_idx[owner]].setdefault("children", []).append(l_idx)

        root_idx = len(nodes)
        nodes.append(
            {
                "name": manifest.asset,
                "children": [link_idx[k] for k in ordered_names],
                "extras": {"anymachine": json.dumps(extras_dict, separators=(",", ":"))},
            }
        )
        glb.doc["scenes"][glb.doc.get("scene", 0)]["nodes"] = [root_idx]

        gl_anims: list[dict[str, Any]] = []
        for clip in clips:
            t_acc = pack_float_accessor(
                glb, [(t,) for t in clip.times], "SCALAR", include_bounds=True
            )
            samplers: list[dict[str, Any]] = []
            channels: list[dict[str, Any]] = []
            for lname in ordered_names:
                frames = clip.tracks[lname]
                aligned_r: list[Quat] = []
                prev_q: Quat | None = None
                for xf in frames:
                    q = q_align_hemisphere(prev_q, xf.rot)
                    aligned_r.append(q)
                    prev_q = q
                pos_acc = pack_float_accessor(glb, [xf.trans for xf in frames], "VEC3")
                rot_acc = pack_float_accessor(glb, aligned_r, "VEC4")
                s_pos = len(samplers)
                samplers.append({"input": t_acc, "output": pos_acc, "interpolation": "LINEAR"})
                channels.append({"sampler": s_pos, "target": {"node": link_idx[lname], "path": "translation"}})
                s_rot = len(samplers)
                samplers.append({"input": t_acc, "output": rot_acc, "interpolation": "LINEAR"})
                channels.append({"sampler": s_rot, "target": {"node": link_idx[lname], "path": "rotation"}})
            gl_anims.append({"name": clip.name, "samplers": samplers, "channels": channels})
            clip_reports.append(
                {
                    "name": clip.name,
                    "samples": len(clip.times),
                    "duration_s": round(clip.times[-1], 6),
                    "channel_count": len(channels),
                    "sparse": False,
                }
            )
        if gl_anims:
            glb.doc["animations"] = gl_anims
    else:
        # Mode B: TRUE hierarchical Skeleton3D + unified rigid skinned mesh + sparse local tracks.
        pivots_yup: dict[str, Vec3] = {
            lk.name: zup_to_yup_vec3(lk.anchor_zup) for lk in ordered_links
        }
        parents: dict[str, str | None] = {lk.name: lk.parent for lk in ordered_links}
        rest_local_t: dict[str, Vec3] = {}
        for lk in ordered_links:
            p = pivots_yup[lk.name]
            if lk.parent is None:
                rest_local_t[lk.name] = p
            else:
                rest_local_t[lk.name] = v_sub(p, pivots_yup[lk.parent])

        # Sample one test vertex per link to assert exact skinning math M^W_i * B_i^-1 * v == T^W_i * v.
        probe_verts: dict[str, Vec3] = {}
        for lname in ordered_names:
            mesh = glb.doc["meshes"][int(glb.doc["nodes"][link_idx[lname]]["mesh"])]
            p0 = unpack_accessor(glb, int(mesh["primitives"][0]["attributes"]["POSITION"]))[0]
            probe_verts[lname] = (float(p0[0]), float(p0[1]), float(p0[2]))

        # Build unified single-draw-call skinned mesh before replacing node tree.
        skinned_mesh_name = f"{manifest.asset}_skinned_mesh"
        skinned_mesh_def = _build_unified_skinned_mesh(
            glb, ordered_names, link_idx, skinned_mesh_name
        )
        skinned_mesh_idx = len(glb.doc["meshes"])
        glb.doc["meshes"].append(skinned_mesh_def)

        # Shift UCX_* hull vertices into joint-local coordinates (-pivot_owner) so they
        # align accurately when parented directly under their joint node (BoneAttachment3D).
        hull_offsets: dict[str, Vec3] = {}
        for owner in ordered_names:
            neg_p = v_neg(pivots_yup[owner])
            for h_idx in hulls_by_link[owner]:
                hull_offsets[glb.doc["nodes"][h_idx]["name"]] = neg_p
            for l_idx in lods_by_link[owner]:
                hull_offsets[glb.doc["nodes"][l_idx]["name"]] = neg_p
        translate_node_meshes(glb, hull_offsets)

        # Rename hull nodes strictly on node.name (#115869 clean) and retain only hull/LOD nodes.
        old_nodes = glb.doc["nodes"]
        new_nodes: list[dict[str, Any]] = []
        joint_node_indices: dict[str, int] = {}

        # Reserve indices 0..L-1 for joint nodes in topological order.
        for lk in ordered_links:
            joint_node_indices[lk.name] = len(new_nodes)
            tx, ty, tz = rest_local_t[lk.name]
            jnode: dict[str, Any] = {
                "name": lk.name,
                "translation": [tx, ty, tz],
                "rotation": [0.0, 0.0, 0.0, 1.0],
                "scale": [1.0, 1.0, 1.0],
            }
            new_nodes.append(jnode)

        # Wire parent -> child joint hierarchy.
        for lk in ordered_links:
            if lk.parent is not None:
                new_nodes[joint_node_indices[lk.parent]].setdefault("children", []).append(
                    joint_node_indices[lk.name]
                )

        # Attach shifted hull & LOD nodes directly under their owning joint node.
        for owner in ordered_names:
            parent_j = joint_node_indices[owner]
            for ord_i, old_h_idx in enumerate(hulls_by_link[owner], start=1):
                _clean_hull_name_godot(
                    glb.doc, old_h_idx, owner, ord_i, collision_suffix, layer=layer, mask=mask
                )
                h_node = copy.deepcopy(old_nodes[old_h_idx])
                new_h_idx = len(new_nodes)
                new_nodes.append(h_node)
                new_nodes[parent_j].setdefault("children", []).append(new_h_idx)
            for old_l_idx in lods_by_link[owner]:
                l_node = copy.deepcopy(old_nodes[old_l_idx])
                new_l_idx = len(new_nodes)
                new_nodes.append(l_node)
                new_nodes[parent_j].setdefault("children", []).append(new_l_idx)

        # Skinned mesh node (sibling of root joint under AssetRoot per glTF 2.0 spec).
        skin_mesh_node_idx = len(new_nodes)
        new_nodes.append(
            {
                "name": f"{manifest.asset}_mesh",
                "mesh": skinned_mesh_idx,
                "skin": 0,
            }
        )

        # Scene root wrapper carrying AnyMachine extras.
        root_joint_idx = joint_node_indices[manifest.root_link]
        root_idx = len(new_nodes)
        new_nodes.append(
            {
                "name": manifest.asset,
                "children": [root_joint_idx, skin_mesh_node_idx],
                "extras": {"anymachine": json.dumps(extras_dict, separators=(",", ":"))},
            }
        )
        glb.doc["nodes"] = new_nodes
        glb.doc["scenes"][glb.doc.get("scene", 0)]["nodes"] = [root_idx]

        # Build inverseBindMatrices (MAT4 column-major pure translation by -pivot_i).
        ibm_rows = [mat4_col_major_translation(v_neg(pivots_yup[name])) for name in ordered_names]
        ibm_acc = pack_float_accessor(glb, ibm_rows, "MAT4")
        glb.doc["skins"] = [
            {
                "name": f"{manifest.asset}_skeleton",
                "joints": [joint_node_indices[name] for name in ordered_names],
                "skeleton": root_joint_idx,
                "inverseBindMatrices": ibm_acc,
            }
        ]

        # Convert world rigid tracks T^W_i(k) -> parent-relative local joint tracks M^L_i(k).
        bind_xf = {name: RigidXform(rot=QUAT_IDENTITY, trans=pivots_yup[name]) for name in ordered_names}
        bind_inv = {name: bind_xf[name].inverse() for name in ordered_names}

        gl_anims = []
        for clip in clips:
            n_frames = len(clip.times)
            world_joint: dict[str, list[RigidXform]] = {}
            for lname in ordered_names:
                b = bind_xf[lname]
                bi = bind_inv[lname]
                pv = probe_verts[lname]
                wj_list: list[RigidXform] = []
                for k in range(n_frames):
                    tw = clip.tracks[lname][k]
                    mw = tw.compose(b)
                    wj_list.append(mw)
                    # Identity check: mw * b^-1 * pv == tw * pv
                    err = v_dist(mw.apply(bi.apply(pv)), tw.apply(pv))
                    if err > max_skin_equiv_err_m:
                        max_skin_equiv_err_m = err
                world_joint[lname] = wj_list

            local_tracks: dict[str, list[RigidXform]] = {}
            for lname in ordered_names:
                par = parents[lname]
                if par is None:
                    local_tracks[lname] = list(world_joint[lname])
                else:
                    local_tracks[lname] = [
                        world_joint[par][k].inverse().compose(world_joint[lname][k])
                        for k in range(n_frames)
                    ]

            drift_info: dict[str, Any] = {}
            if clip.is_single_param:
                drift_info = _check_single_param_drift(
                    manifest,
                    clip,
                    local_tracks,
                    rest_local_t,
                    max_locked_hinge_deg=max_locked_tilt_deg,
                    max_locked_slider_rot_deg=max_locked_slider_rot_deg,
                    max_locked_slider_trans_mm=max_locked_slider_trans_mm,
                    max_driven_off_axis_deg=max_driven_off_axis_deg,
                )

            t_acc = pack_float_accessor(
                glb, [(t,) for t in clip.times], "SCALAR", include_bounds=True
            )
            samplers = []
            channels = []
            active_bones: list[str] = []
            do_sparse = sparse_param_tracks and clip.is_single_param
            # For single-param clips, isolate strictly the parameter's owned bones
            # (driven joint child + extra_bones + hydraulic pistons spanning the joint)
            # so locked cantilever slider compliance never pollutes orthogonal BlendTree tracks.
            allowed_sparse_links: set[str] | None = None
            if do_sparse and clip.param_name and clip.param_name in manifest.params:
                allowed_sparse_links = set(manifest.param_bones(clip.param_name))

            for lname in ordered_names:
                if allowed_sparse_links is not None and lname not in allowed_sparse_links:
                    continue
                frames = local_tracks[lname]
                rt = rest_local_t[lname]
                max_rot = max(q_angle_rad(xf.rot) for xf in frames)
                max_tr = max(v_dist(xf.trans, rt) for xf in frames)
                emit_rot = (not do_sparse) or (max_rot > rot_prune_rad)
                emit_tr = (not do_sparse) or (max_tr > trans_prune_m)
                if not emit_rot and not emit_tr:
                    continue
                active_bones.append(lname)
                j_node_id = joint_node_indices[lname]
                if emit_tr:
                    pos_acc = pack_float_accessor(glb, [xf.trans for xf in frames], "VEC3")
                    sp = len(samplers)
                    samplers.append({"input": t_acc, "output": pos_acc, "interpolation": "LINEAR"})
                    channels.append({"sampler": sp, "target": {"node": j_node_id, "path": "translation"}})
                if emit_rot:
                    aligned_r = []
                    prev_q = None
                    for xf in frames:
                        q = q_align_hemisphere(prev_q, xf.rot)
                        aligned_r.append(q)
                        prev_q = q
                    rot_acc = pack_float_accessor(glb, aligned_r, "VEC4")
                    sr = len(samplers)
                    samplers.append({"input": t_acc, "output": rot_acc, "interpolation": "LINEAR"})
                    channels.append({"sampler": sr, "target": {"node": j_node_id, "path": "rotation"}})

            if not channels:
                raise ValueError(
                    f"Clip {clip.name!r} produced 0 channels after sparse pruning "
                    "(did the driven joint actually move?)"
                )

            gl_anims.append({"name": clip.name, "samplers": samplers, "channels": channels})
            clip_reports.append(
                {
                    "name": clip.name,
                    "samples": n_frames,
                    "duration_s": round(clip.times[-1], 6),
                    "channel_count": len(channels),
                    "active_bones": active_bones,
                    "sparse": do_sparse,
                    **drift_info,
                    **({"pistons": piston_reports[clip.name]} if piston_reports.get(clip.name) else {}),
                }
            )

        if gl_anims:
            glb.doc["animations"] = gl_anims

        _compact_glb_unused(glb)

    _set_ao_strength(glb.doc, keep_ao=keep_ao)
    glb.doc.setdefault("asset", {}).setdefault("extras", {})["sdc_pipeline"] = (
        f"sdc-game-engine/v1:{effective_mode}"
    )
    out_bytes = write_glb(out_glb_path, glb)

    return {
        "output": str(out_glb_path),
        "bytes": out_bytes,
        "splice_mode": effective_mode,
        "keep_ao": keep_ao,
        "ao_mode_result": ao_mode_result,
        "links": ordered_names,
        "hull_counts": hull_counts,
        "lod_counts": lod_counts,
        "max_skin_math_err_m": max_skin_equiv_err_m,
        "clips": clip_reports,
    }
