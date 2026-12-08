"""Clean-room binary glTF 2.0 (.glb) reader, writer, buffer builder, and invariants."""

from __future__ import annotations

import copy
import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sdc_engine.glb.math3d import Vec3

GLTF_MAGIC = b"glTF"
GLTF_VERSION = 2
CHUNK_JSON = b"JSON"
CHUNK_BIN = b"BIN\0"

COMPONENT_FORMATS: dict[int, tuple[str, int]] = {
    5120: ("b", 1),  # BYTE
    5121: ("B", 1),  # UNSIGNED_BYTE
    5122: ("h", 2),  # SHORT
    5123: ("H", 2),  # UNSIGNED_SHORT
    5125: ("I", 4),  # UNSIGNED_INT
    5126: ("f", 4),  # FLOAT
}

TYPE_WIDTHS: dict[str, int] = {
    "SCALAR": 1,
    "VEC2": 2,
    "VEC3": 3,
    "VEC4": 4,
    "MAT2": 4,
    "MAT3": 9,
    "MAT4": 16,
}

ARRAY_BUFFER = 34962
ELEMENT_ARRAY_BUFFER = 34963


@dataclass
class GlbDocument:
    doc: dict[str, Any]
    binary: bytearray

    def clone(self) -> GlbDocument:
        return GlbDocument(doc=copy.deepcopy(self.doc), binary=bytearray(self.binary))


def read_glb(path: Path) -> GlbDocument:
    raw = path.read_bytes()
    if len(raw) < 20:
        raise ValueError(f"Truncated GLB file ({len(raw)} bytes): {path}")
    magic, version, total_len = struct.unpack_from("<4sII", raw, 0)
    if magic != GLTF_MAGIC or version != GLTF_VERSION:
        raise ValueError(f"Invalid GLB header in {path}: magic={magic!r}, version={version}")
    if total_len != len(raw):
        raise ValueError(f"GLB length mismatch in {path}: header={total_len}, file={len(raw)}")

    json_len, json_type = struct.unpack_from("<I4s", raw, 12)
    if json_type != CHUNK_JSON:
        raise ValueError(f"First GLB chunk must be JSON in {path}, got {json_type!r}")
    json_end = 20 + json_len
    if json_end > len(raw):
        raise ValueError(f"Truncated JSON chunk in {path}")
    doc = json.loads(raw[20:json_end].decode("utf-8"))

    if json_end == len(raw):
        return GlbDocument(doc=doc, binary=bytearray())
    if json_end + 8 > len(raw):
        raise ValueError(f"Truncated BIN chunk header in {path}")
    bin_len, bin_type = struct.unpack_from("<I4s", raw, json_end)
    if bin_type != CHUNK_BIN:
        raise ValueError(f"Expected BIN chunk in {path}, got {bin_type!r}")
    bin_start = json_end + 8
    bin_end = bin_start + bin_len
    if bin_end != len(raw):
        raise ValueError(f"BIN chunk size mismatch in {path}: {bin_len} vs {len(raw) - bin_start}")
    return GlbDocument(doc=doc, binary=bytearray(raw[bin_start:bin_end]))


def write_glb(path: Path, glb: GlbDocument) -> int:
    doc = copy.deepcopy(glb.doc)
    bin_bytes = bytes(glb.binary)
    bin_pad = (-len(bin_bytes)) % 4
    bin_padded = bin_bytes + (b"\0" * bin_pad)
    if bin_padded:
        doc["buffers"] = [{"byteLength": len(bin_padded)}]
    else:
        doc.pop("buffers", None)

    json_bytes = json.dumps(doc, separators=(",", ":"), allow_nan=False).encode("utf-8")
    json_pad = (-len(json_bytes)) % 4
    json_padded = json_bytes + (b" " * json_pad)

    total = 12 + 8 + len(json_padded) + (8 + len(bin_padded) if bin_padded else 0)
    parts = [
        struct.pack("<4sII", GLTF_MAGIC, GLTF_VERSION, total),
        struct.pack("<I4s", len(json_padded), CHUNK_JSON),
        json_padded,
    ]
    if bin_padded:
        parts.append(struct.pack("<I4s", len(bin_padded), CHUNK_BIN))
        parts.append(bin_padded)

    payload = b"".join(parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return len(payload)


def append_buffer_view(
    glb: GlbDocument,
    data: bytes,
    *,
    target: int | None = None,
    align: int = 4,
) -> int:
    pad = (-len(glb.binary)) % align
    if pad:
        glb.binary.extend(b"\0" * pad)
    offset = len(glb.binary)
    glb.binary.extend(data)
    view: dict[str, Any] = {
        "buffer": 0,
        "byteOffset": offset,
        "byteLength": len(data),
    }
    if target is not None:
        view["target"] = target
    views = glb.doc.setdefault("bufferViews", [])
    views.append(view)
    return len(views) - 1


def append_accessor(
    glb: GlbDocument,
    data: bytes,
    component_type: int,
    acc_type: str,
    count: int,
    *,
    min_vals: list[float] | list[int] | None = None,
    max_vals: list[float] | list[int] | None = None,
    normalized: bool = False,
    target: int | None = None,
) -> int:
    _, elem_bytes = COMPONENT_FORMATS[component_type]
    bv_idx = append_buffer_view(glb, data, target=target, align=max(4, elem_bytes))
    acc: dict[str, Any] = {
        "bufferView": bv_idx,
        "componentType": component_type,
        "count": count,
        "type": acc_type,
    }
    if normalized:
        acc["normalized"] = True
    if min_vals is not None:
        acc["min"] = list(min_vals)
    if max_vals is not None:
        acc["max"] = list(max_vals)
    accs = glb.doc.setdefault("accessors", [])
    accs.append(acc)
    return len(accs) - 1


def unpack_accessor(glb: GlbDocument, acc_idx: int, *, check_finite: bool = True) -> list[tuple[Any, ...]]:
    acc = glb.doc["accessors"][acc_idx]
    if "sparse" in acc:
        raise ValueError(f"Sparse accessor {acc_idx} is not supported")
    ctype = int(acc["componentType"])
    atype = str(acc["type"])
    if ctype not in COMPONENT_FORMATS or atype not in TYPE_WIDTHS:
        raise ValueError(f"Unsupported accessor {acc_idx}: componentType={ctype}, type={atype}")
    fmt_char, elem_size = COMPONENT_FORMATS[ctype]
    width = TYPE_WIDTHS[atype]
    row = struct.Struct("<" + fmt_char * width)
    bv = glb.doc["bufferViews"][acc["bufferView"]]
    start = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    stride = int(bv.get("byteStride", elem_size * width))
    count = int(acc["count"])
    is_float = ctype == 5126
    out: list[tuple[Any, ...]] = []
    for i in range(count):
        vals = row.unpack_from(glb.binary, start + i * stride)
        if check_finite and is_float and any(not math.isfinite(v) for v in vals):
            raise ValueError(f"Non-finite float in accessor {acc_idx} element {i}: {vals!r}")
        out.append(vals)
    return out


def pack_float_accessor(
    glb: GlbDocument,
    rows: list[tuple[float, ...]],
    acc_type: str,
    *,
    include_bounds: bool = False,
    target: int | None = None,
) -> int:
    width = TYPE_WIDTHS[acc_type]
    st = struct.Struct("<" + "f" * width)
    buf = bytearray(len(rows) * st.size)
    mins = [math.inf] * width
    maxs = [-math.inf] * width
    for i, r in enumerate(rows):
        if len(r) != width:
            raise ValueError(f"Expected row width {width} for {acc_type}, got {len(r)}")
        if any(not math.isfinite(v) for v in r):
            raise ValueError(f"Non-finite value packing {acc_type} row {i}: {r!r}")
        st.pack_into(buf, i * st.size, *r)
        if include_bounds:
            for k, v in enumerate(r):
                if v < mins[k]:
                    mins[k] = v
                if v > maxs[k]:
                    maxs[k] = v
    return append_accessor(
        glb,
        bytes(buf),
        5126,
        acc_type,
        len(rows),
        min_vals=mins if (include_bounds and rows) else None,
        max_vals=maxs if (include_bounds and rows) else None,
        target=target,
    )


def assert_unquantized(glb: GlbDocument, label: str = "glb") -> None:
    """Hardening gate: forbid `KHR_mesh_quantization` on mid-pipeline GLBs."""
    for ext_field in ("extensionsUsed", "extensionsRequired"):
        if "KHR_mesh_quantization" in glb.doc.get(ext_field, ()):
            raise ValueError(
                f"{label}: KHR_mesh_quantization is forbidden mid-pipeline "
                "(only hullyeah decodes quantized i16/i8 attributes)."
            )
    for m_idx, mesh in enumerate(glb.doc.get("meshes", ())):
        for p_idx, prim in enumerate(mesh.get("primitives", ())):
            pos_idx = prim.get("attributes", {}).get("POSITION")
            if pos_idx is None:
                continue
            ctype = glb.doc["accessors"][pos_idx].get("componentType")
            if ctype != 5126:
                raise ValueError(
                    f"{label}: mesh[{m_idx}].prim[{p_idx}] POSITION componentType={ctype}, "
                    "expected 5126 (FLOAT, unquantized)."
                )


def compute_node_bboxes_yup(glb: GlbDocument) -> dict[str, tuple[Vec3, Vec3]]:
    """Return world-space (min, max) AABBs for flat identity mesh nodes."""
    out: dict[str, tuple[Vec3, Vec3]] = {}
    meshes = glb.doc.get("meshes", ())
    for node in glb.doc.get("nodes", ()):
        if "mesh" not in node or "name" not in node:
            continue
        mesh = meshes[node["mesh"]]
        mn = [math.inf, math.inf, math.inf]
        mx = [-math.inf, -math.inf, -math.inf]
        tx, ty, tz = node.get("translation", (0.0, 0.0, 0.0))
        has_pts = False
        for prim in mesh.get("primitives", ()):
            pos_idx = prim.get("attributes", {}).get("POSITION")
            if pos_idx is None:
                continue
            for x, y, z in unpack_accessor(glb, pos_idx):
                px, py, pz = x + tx, y + ty, z + tz
                has_pts = True
                if px < mn[0]:
                    mn[0] = px
                if py < mn[1]:
                    mn[1] = py
                if pz < mn[2]:
                    mn[2] = pz
                if px > mx[0]:
                    mx[0] = px
                if py > mx[1]:
                    mx[1] = py
                if pz > mx[2]:
                    mx[2] = pz
        if has_pts:
            out[node["name"]] = ((mn[0], mn[1], mn[2]), (mx[0], mx[1], mx[2]))
    return out


def translate_node_meshes(glb: GlbDocument, offsets_yup: dict[str, Vec3]) -> None:
    """Translate POSITION vertices of matched nodes in Y-up glTF space.

    Clones shared POSITION accessors if two nodes share a mesh with different
    offsets, leaving NORMAL, TANGENT, TEXCOORD_0, and indices bit-identical.
    """
    meshes = glb.doc.get("meshes", ())
    # Track usage counts of mesh indices so shared meshes are cloned safely.
    mesh_users: dict[int, list[dict[str, Any]]] = {}
    for node in glb.doc.get("nodes", ()):
        if "mesh" in node:
            mesh_users.setdefault(int(node["mesh"]), []).append(node)

    pos_users: dict[int, int] = {}
    for mesh in meshes:
        for prim in mesh.get("primitives", ()):
            pidx = prim.get("attributes", {}).get("POSITION")
            if pidx is not None:
                pos_users[pidx] = pos_users.get(pidx, 0) + 1

    st = struct.Struct("<fff")
    for node in glb.doc.get("nodes", ()):
        name = node.get("name")
        if name not in offsets_yup or "mesh" not in node:
            continue
        dx, dy, dz = offsets_yup[name]
        if dx == 0.0 and dy == 0.0 and dz == 0.0:
            continue
        m_idx = int(node["mesh"])
        if len(mesh_users[m_idx]) > 1:
            cloned_mesh = copy.deepcopy(meshes[m_idx])
            glb.doc["meshes"].append(cloned_mesh)
            new_m_idx = len(glb.doc["meshes"]) - 1
            node["mesh"] = new_m_idx
            mesh_users[m_idx].remove(node)
            mesh_users[new_m_idx] = [node]
            mesh = cloned_mesh
            for prim in mesh.get("primitives", ()):
                pidx = prim.get("attributes", {}).get("POSITION")
                if pidx is not None:
                    pos_users[pidx] = pos_users.get(pidx, 0) + 1
        else:
            mesh = meshes[m_idx]

        for prim in mesh.get("primitives", ()):
            pidx = prim.get("attributes", {}).get("POSITION")
            if pidx is None:
                continue
            acc = glb.doc["accessors"][pidx]
            if acc.get("componentType") != 5126 or acc.get("type") != "VEC3":
                raise ValueError(f"Node {name!r}: expected FLOAT VEC3 POSITION, got {acc}")
            rows = [(x + dx, y + dy, z + dz) for x, y, z in unpack_accessor(glb, pidx)]
            if pos_users.get(pidx, 1) > 1:
                new_pidx = pack_float_accessor(
                    glb, rows, "VEC3", include_bounds=True, target=ARRAY_BUFFER
                )
                prim["attributes"]["POSITION"] = new_pidx
                pos_users[pidx] -= 1
                pos_users[new_pidx] = 1
            else:
                bv = glb.doc["bufferViews"][acc["bufferView"]]
                start = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
                stride = int(bv.get("byteStride", 12))
                mins = [math.inf, math.inf, math.inf]
                maxs = [-math.inf, -math.inf, -math.inf]
                for i, (px, py, pz) in enumerate(rows):
                    st.pack_into(glb.binary, start + i * stride, px, py, pz)
                    if px < mins[0]:
                        mins[0] = px
                    if py < mins[1]:
                        mins[1] = py
                    if pz < mins[2]:
                        mins[2] = pz
                    if px > maxs[0]:
                        maxs[0] = px
                    if py > maxs[1]:
                        maxs[1] = py
                    if pz > maxs[2]:
                        maxs[2] = pz
                if rows:
                    acc["min"] = mins
                    acc["max"] = maxs
