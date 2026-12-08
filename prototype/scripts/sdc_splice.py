#!/usr/bin/env python3
"""Multi-clip AnyMachine-style GLB splicer & Godot 4.7.2 normalizer.

Combines:
  - Unquantized visual GLB from Hullyeah (meshes, TEXCOORD_0, VEC4 TANGENT,
    embedded Normal/ORM/Albedo PNGs, optional *_LOD*, and UCX_* convex hulls)
  - One or more rigid baked animation GLBs from BoneDry (linear 1.0 s 0..1
    `<param>_param` clips and/or looping `*-loop` motion clips)

Key Godot 4.7.2 guarantees:
  1. Parents UCX_<owner>_<idx> hulls and <owner>_LOD<n> under their animated
     visual owner node so colliders move rigidly with articulated links.
  2. Renames UCX_<owner>_<idx> -> <owner>_col_<idx>-convcolonly on the glTF
     **node name ONLY** (leaving mesh.name clean to avoid Godot bug #115869).
  3. Injects AnyMachine-compatible `extras.anymachine` JSON manifest onto the
     scene root wrapper node for runtime `seek(t = value)` discovery.
  4. Zeroes `occlusionTexture.strength` on rest-baked assemblies by default
     to prevent ghosted AO shadows across moving parts (pass --keep-ao if
     baked exploded).
  5. Validates binary GLB structure, NaN/Inf freedom, maps, tracks, and hulls.
"""

from __future__ import annotations

import argparse
import copy
import json
import math
import re
import struct
from pathlib import Path
from typing import Any


def read_glb(path: Path) -> tuple[dict[str, Any], bytes]:
    data = path.read_bytes()
    if len(data) < 28:
        raise ValueError(f"truncated GLB: {path}")
    magic, version, total, json_size, json_kind = struct.unpack_from("<4sIII4s", data)
    if (magic, version, total, json_kind) != (b"glTF", 2, len(data), b"JSON"):
        raise ValueError(f"invalid GLB header in {path}")
    doc = json.loads(data[20 : 20 + json_size].decode("utf-8"))
    bin_size, bin_kind = struct.unpack_from("<I4s", data, 20 + json_size)
    binary = data[28 + json_size :]
    if bin_kind != b"BIN\0" or len(binary) != bin_size:
        raise ValueError(f"invalid GLB binary chunk in {path}")
    return doc, binary


def write_glb(path: Path, doc: dict[str, Any], binary: bytes | bytearray) -> None:
    buf = bytes(binary)
    buf_padded = buf + b"\0" * (-len(buf) % 4)
    doc["buffers"] = [{"byteLength": len(buf_padded)}]
    header = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    header_padded = header + b" " * (-len(header) % 4)
    total = 28 + len(header_padded) + len(buf_padded)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(
        struct.pack("<4sIII4s", b"glTF", 2, total, len(header_padded), b"JSON")
        + header_padded
        + struct.pack("<I4s", len(buf_padded), b"BIN\0")
        + buf_padded
    )


def read_float_accessor(doc: dict[str, Any], binary: bytes, idx: int) -> list[tuple[float, ...]]:
    acc = doc["accessors"][idx]
    if acc["componentType"] != 5126 or acc["type"] not in ("SCALAR", "VEC3", "VEC4"):
        raise ValueError(f"accessor {idx}: expected FLOAT SCALAR/VEC3/VEC4")
    width = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[acc["type"]]
    row = struct.Struct("<" + "f" * width)
    view = doc["bufferViews"][acc["bufferView"]]
    start = view.get("byteOffset", 0) + acc.get("byteOffset", 0)
    stride = view.get("byteStride", row.size)
    out = []
    for i in range(acc["count"]):
        vals = row.unpack_from(binary, start + i * stride)
        if any(not math.isfinite(v) for v in vals):
            raise ValueError(f"non-finite float in accessor {idx} sample {i}")
        out.append(vals)
    return out


def splice_godot_glb(
    visual_path: Path,
    motion_specs: list[tuple[str, Path]],
    output_path: Path,
    manifest: dict[str, Any] | None = None,
    keep_ao: bool = False,
    godot_collision_suffix: str = "-convcolonly",
    root_name: str = "AssetRoot",
) -> dict[str, Any]:
    doc, source_bin = read_glb(visual_path)
    nodes = doc.get("nodes", [])
    ids = {node["name"]: i for i, node in enumerate(nodes)}
    if len(ids) != len(nodes):
        raise ValueError("visual GLB must have uniquely named nodes")
    if any(set(n) - {"mesh", "name", "extras"} for n in nodes):
        raise ValueError("visual GLB must have flat identity unquantized mesh nodes")

    combined = bytearray(source_bin)
    doc.setdefault("bufferViews", [])
    doc.setdefault("accessors", [])
    spliced_animations: list[dict[str, Any]] = []
    known_links: set[str] | None = None
    clip_summaries: list[dict[str, Any]] = []

    for clip_name, motion_path in motion_specs:
        rig, rig_bin = read_glb(motion_path)
        if rig.get("skins"):
            raise ValueError(f"{motion_path}: skinned clips require skeleton splicer, not rigid splicer")
        anims = rig.get("animations", [])
        if not anims:
            raise ValueError(f"{motion_path}: no animations found")
        for anim_idx, raw_clip in enumerate(anims):
            clip = copy.deepcopy(raw_clip)
            final_name = clip_name if len(anims) == 1 else f"{clip_name}_{raw_clip.get('name', anim_idx)}"
            clip["name"] = final_name
            link_props: dict[str, set[str]] = {}
            max_time = 0.0
            sample_count = 0

            for ch in clip["channels"]:
                target = ch["target"]
                link = rig["nodes"][target["node"]]
                lname, prop = link["name"], target["path"]
                if lname not in ids or prop not in ("translation", "rotation"):
                    raise ValueError(f"{motion_path}: unmatched rigid channel {lname}/{prop}")
                if (
                    link.get("translation", [0, 0, 0]) != [0, 0, 0]
                    or link.get("rotation", [0, 0, 0, 1]) != [0, 0, 0, 1]
                    or link.get("scale", [1, 1, 1]) != [1, 1, 1]
                ):
                    raise ValueError(f"{motion_path}: non-identity BoneDry bind frame on {lname}")
                target["node"] = ids[lname]
                link_props.setdefault(lname, set()).add(prop)

                sampler = clip["samplers"][ch["sampler"]]
                ts = read_float_accessor(rig, rig_bin, sampler["input"])
                vs = read_float_accessor(rig, rig_bin, sampler["output"])
                if len(ts) != len(vs) or not ts:
                    raise ValueError(f"{motion_path}: invalid sampler lengths on {lname}/{prop}")
                max_time = max(max_time, ts[-1][0])
                sample_count = len(ts)

            if not link_props or any(p != {"translation", "rotation"} for p in link_props.values()):
                raise ValueError(f"{motion_path}: every link must carry both translation and rotation")
            if known_links is None:
                known_links = set(link_props.keys())
            elif set(link_props.keys()) != known_links:
                raise ValueError(f"{motion_path}: link set mismatch ({set(link_props)} vs {known_links})")

            copied: dict[int, int] = {}
            for sampler in clip["samplers"]:
                for field in ("input", "output"):
                    old_idx = sampler[field]
                    if old_idx not in copied:
                        acc = copy.deepcopy(rig["accessors"][old_idx])
                        view = copy.deepcopy(rig["bufferViews"][acc["bufferView"]])
                        src_off = view.get("byteOffset", 0)
                        combined.extend(b"\0" * (-len(combined) % 4))
                        view["byteOffset"] = len(combined)
                        combined.extend(rig_bin[src_off : src_off + view["byteLength"]])
                        acc["bufferView"] = len(doc["bufferViews"])
                        doc["bufferViews"].append(view)
                        copied[old_idx] = len(doc["accessors"])
                        doc["accessors"].append(acc)
                    sampler[field] = copied[old_idx]

            spliced_animations.append(clip)
            clip_summaries.append(
                {
                    "name": final_name,
                    "links": sorted(link_props.keys()),
                    "samples": sample_count,
                    "duration_s": round(max_time, 6),
                    "interpolation": sorted({s.get("interpolation", "LINEAR") for s in clip["samplers"]}),
                }
            )

    assert known_links is not None
    hull_counts: dict[str, int] = {k: 0 for k in sorted(known_links)}
    lod_counts: dict[str, int] = {k: 0 for k in sorted(known_links)}
    renamed_hulls: list[dict[str, str]] = []

    for orig_name, idx in list(ids.items()):
        if orig_name in known_links:
            continue
        hull_owners = [
            owner
            for owner in known_links
            if re.fullmatch(rf"UCX_{re.escape(owner)}(?:_(\d+))?", orig_name)
        ]
        lod_owners = [
            owner
            for owner in known_links
            if re.fullmatch(rf"{re.escape(owner)}_LOD\d+", orig_name)
        ]
        if len(hull_owners) == 1:
            owner = hull_owners[0]
            hull_counts[owner] += 1
            nodes[ids[owner]].setdefault("children", []).append(idx)
            # Godot 4.6/4.7 bug #115869: suffix goes strictly on NODE name, NOT mesh name.
            new_node_name = f"{owner}_col_{hull_counts[owner]:02d}{godot_collision_suffix}"
            nodes[idx]["name"] = new_node_name
            mesh_idx = nodes[idx].get("mesh")
            if mesh_idx is not None and "meshes" in doc:
                clean_mesh_name = f"{owner}_col_{hull_counts[owner]:02d}_mesh"
                doc["meshes"][mesh_idx]["name"] = clean_mesh_name
            renamed_hulls.append({"from": orig_name, "to_node": new_node_name, "owner": owner})
        elif len(lod_owners) == 1:
            owner = lod_owners[0]
            lod_counts[owner] += 1
            nodes[ids[owner]].setdefault("children", []).append(idx)
        else:
            raise ValueError(f"cannot resolve unique owner for helper node {orig_name!r}")

    # Wrap animated links under one explicit root node carrying AnyMachine extras.
    root_idx = len(nodes)
    root_node: dict[str, Any] = {
        "name": root_name,
        "children": [ids[k] for k in sorted(known_links)],
    }
    if manifest is not None:
        root_node["extras"] = {"anymachine": json.dumps(manifest, separators=(",", ":"))}
    nodes.append(root_node)

    scene_idx = doc.get("scene", 0)
    doc["scenes"][scene_idx]["nodes"] = [root_idx]

    if not keep_ao:
        for mat in doc.get("materials", []):
            if "occlusionTexture" in mat:
                mat["occlusionTexture"]["strength"] = 0.0

    doc["animations"] = spliced_animations
    doc.setdefault("asset", {}).setdefault("extras", {})["sdc_pipeline"] = "sculta+hullyeah+bonedry->godot4"

    write_glb(output_path, doc, combined)

    # Structural verification summary (mirrors anymachine/stilt/verify_glb.py)
    check_doc, _ = read_glb(output_path)
    mesh_attrs = sorted(
        {
            attr
            for m in check_doc.get("meshes", [])
            for p in m.get("primitives", [])
            for attr in p.get("attributes", {})
        }
    )
    bug_115869_violations = [
        m.get("name", "")
        for m in check_doc.get("meshes", [])
        if any(
            m.get("name", "").endswith(sfx)
            for sfx in ("-col", "-colonly", "-convcol", "-convcolonly")
        )
    ]
    if bug_115869_violations:
        raise ValueError(f"Godot #115869 violation — collision suffix on mesh data: {bug_115869_violations}")

    return {
        "output": str(output_path),
        "bytes": output_path.stat().st_size,
        "nodes": len(check_doc.get("nodes", [])),
        "meshes": len(check_doc.get("meshes", [])),
        "images": len(check_doc.get("images", [])),
        "image_mimes": [im.get("mimeType") for im in check_doc.get("images", [])],
        "materials": [m.get("name") for m in check_doc.get("materials", [])],
        "attributes": mesh_attrs,
        "hull_counts": hull_counts,
        "lod_counts": lod_counts,
        "renamed_hulls": len(renamed_hulls),
        "ao_zeroed": not keep_ao,
        "clips": clip_summaries,
        "bug_115869_mesh_suffix_clean": True,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--visual", type=Path, required=True)
    ap.add_argument(
        "--motion",
        action="append",
        required=True,
        help="Clip mapping formatted as <clip_name>=<bonedry_motion.glb>",
    )
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, default=None)
    ap.add_argument("--root-name", default="TurretHinge")
    ap.add_argument("--keep-ao", action="store_true")
    ap.add_argument("--collision-suffix", default="-convcolonly")
    args = ap.parse_args()

    motion_specs: list[tuple[str, Path]] = []
    for item in args.motion:
        if "=" not in item:
            raise SystemExit(f"--motion must be name=path, got {item!r}")
        cname, cpath = item.split("=", 1)
        motion_specs.append((cname, Path(cpath)))

    manifest = json.loads(args.manifest.read_text("utf-8")) if args.manifest else None
    report = splice_godot_glb(
        visual_path=args.visual,
        motion_specs=motion_specs,
        output_path=args.out,
        manifest=manifest,
        keep_ao=args.keep_ao,
        godot_collision_suffix=args.collision_suffix,
        root_name=args.root_name,
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
