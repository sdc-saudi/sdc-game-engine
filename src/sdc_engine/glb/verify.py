"""Post-splice binary glTF 2.0 structural & hardening contract verifier."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sdc_engine.glb.io import assert_unquantized, read_glb, unpack_accessor
from sdc_engine.glb.splice import GODOT_COLLISION_SUFFIXES
from sdc_engine.schema import SCHEMA_VERSION

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def verify_godot_glb(
    glb_path: Path,
    *,
    expect_mode: str | None = None,
    expect_clips: list[str] | None = None,
    expect_hulls: bool = True,
    expect_extras: bool = True,
    require_png_only: bool = True,
) -> dict[str, Any]:
    """Validate an exported `.glb` against all SDC & Godot 4.7.2 safety invariants."""
    glb = read_glb(glb_path)
    doc = glb.doc
    errors: list[str] = []

    try:
        assert_unquantized(glb, glb_path.name)
    except ValueError as exc:
        errors.append(str(exc))

    # 1. Verify zero NaN/Inf across every FLOAT accessor in the file.
    float_accessors_checked = 0
    for idx, acc in enumerate(doc.get("accessors", ())):
        if int(acc.get("componentType", 0)) == 5126:
            try:
                unpack_accessor(glb, idx, check_finite=True)
                float_accessors_checked += 1
            except ValueError as exc:
                errors.append(str(exc))

    # 2. Godot #115869 guard: NO mesh name may carry a collision suffix.
    bad_meshes = [
        m.get("name", "")
        for m in doc.get("meshes", ())
        if any(str(m.get("name", "")).endswith(sfx) for sfx in GODOT_COLLISION_SUFFIXES)
    ]
    if bad_meshes:
        errors.append(f"Godot #115869 violation — collision suffix on mesh data: {bad_meshes}")

    col_nodes = [
        str(n.get("name", ""))
        for n in doc.get("nodes", ())
        if any(str(n.get("name", "")).endswith(sfx) for sfx in GODOT_COLLISION_SUFFIXES)
    ]
    if expect_hulls and not col_nodes:
        errors.append("Expected at least one -col/-convcolonly collision node, found 0")

    # 3. Verify embedded images are valid PNGs (magic header check).
    image_mimes: list[str] = []
    for idx, im in enumerate(doc.get("images", ())):
        mime = str(im.get("mimeType", ""))
        image_mimes.append(mime)
        if require_png_only and mime != "image/png":
            errors.append(f"image[{idx}] mimeType={mime!r}, expected 'image/png'")
        if "bufferView" in im:
            bv = doc["bufferViews"][int(im["bufferView"])]
            off = int(bv.get("byteOffset", 0))
            hdr = bytes(glb.binary[off : off + 8])
            if mime == "image/png" and hdr != PNG_SIGNATURE:
                errors.append(f"image[{idx}] declares image/png but lacks PNG magic signature")

    # 4. Verify skinning structure in Mode B.
    skins = doc.get("skins", [])
    mesh_attrs = sorted(
        {
            attr
            for m in doc.get("meshes", ())
            for p in m.get("primitives", ())
            for attr in p.get("attributes", {})
        }
    )
    if expect_mode == "skeleton":
        if len(skins) != 1:
            errors.append(f"Mode B expects 1 skin, found {len(skins)}")
        else:
            sk = skins[0]
            jcount = len(sk.get("joints", ()))
            ibm_idx = sk.get("inverseBindMatrices")
            if ibm_idx is None:
                errors.append("Mode B skin missing inverseBindMatrices")
            else:
                ibm_acc = doc["accessors"][int(ibm_idx)]
                if int(ibm_acc["count"]) != jcount or ibm_acc["type"] != "MAT4":
                    errors.append(
                        f"Mode B inverseBindMatrices mismatch: count={ibm_acc['count']} vs joints={jcount}"
                    )
        for req_attr in ("POSITION", "NORMAL", "JOINTS_0", "WEIGHTS_0"):
            if req_attr not in mesh_attrs:
                errors.append(f"Mode B missing required mesh attribute {req_attr!r}")

    # 5. Verify animations match expectations.
    anim_names = [str(a.get("name", "")) for a in doc.get("animations", ())]
    if expect_clips is not None:
        missing_clips = [c for c in expect_clips if c not in anim_names]
        if missing_clips:
            errors.append(f"Missing expected animation clip(s): {missing_clips} (have {anim_names})")

    # 6. Verify `extras.anymachine` manifest JSON.
    manifest_found: dict[str, Any] | None = None
    for n in doc.get("nodes", ()):
        ex = n.get("extras")
        if isinstance(ex, dict) and "anymachine" in ex:
            raw = ex["anymachine"]
            try:
                parsed = json.loads(raw) if isinstance(raw, str) else raw
                if isinstance(parsed, dict):
                    manifest_found = parsed
            except json.JSONDecodeError as exc:
                errors.append(f"Invalid JSON in node {n.get('name')!r} extras.anymachine: {exc}")
    if expect_extras:
        if manifest_found is None:
            errors.append("Missing extras.anymachine manifest on scene root node")
        elif manifest_found.get("schema") != SCHEMA_VERSION:
            errors.append(
                f"Unexpected extras.anymachine schema {manifest_found.get('schema')!r}"
            )

    # 7. Check occlusionTexture strengths across materials.
    ao_strengths = [
        float(m["occlusionTexture"].get("strength", 1.0))
        for m in doc.get("materials", ())
        if "occlusionTexture" in m
    ]

    report = {
        "ok": not errors,
        "path": str(glb_path),
        "bytes": glb_path.stat().st_size,
        "nodes": len(doc.get("nodes", ())),
        "meshes": len(doc.get("meshes", ())),
        "skins": len(skins),
        "joint_count": len(skins[0]["joints"]) if skins else 0,
        "collision_nodes": len(col_nodes),
        "bug_115869_clean": not bad_meshes,
        "images": len(image_mimes),
        "image_mimes": image_mimes,
        "attributes": mesh_attrs,
        "animations": anim_names,
        "ao_strengths": ao_strengths,
        "float_accessors_checked": float_accessors_checked,
        "manifest_schema": manifest_found.get("schema") if manifest_found else None,
        "errors": errors,
    }
    if errors:
        raise ValueError("GLB verification failed:\n  - " + "\n  - ".join(errors))
    return report
