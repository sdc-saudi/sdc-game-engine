"""Unit tests for automatic JPEG/WebP -> PNG GLB image guard."""

from __future__ import annotations

import base64
import io
from pathlib import Path

from PIL import Image, features

from sdc_engine.glb.io import (
    ARRAY_BUFFER,
    GlbDocument,
    append_buffer_view,
    pack_float_accessor,
    read_glb,
    write_glb,
)
from sdc_engine.ingest.texture_guard import ensure_png_textures

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _make_base_glb() -> GlbDocument:
    glb = GlbDocument(
        doc={
            "asset": {"version": "2.0"},
            "scene": 0,
            "scenes": [{"nodes": [0]}],
            "nodes": [{"name": "tri", "mesh": 0}],
            "meshes": [{"name": "tri_m", "primitives": [{"attributes": {}, "material": 0}]}],
            "materials": [{"name": "mat0", "pbrMetallicRoughness": {}}],
            "textures": [],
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
    return glb


def test_converts_embedded_jpeg_and_downscales_oversized_png(tmp_path: Path) -> None:
    glb = _make_base_glb()

    jpeg_buf = io.BytesIO()
    Image.new("RGB", (64, 32), (200, 90, 40)).save(jpeg_buf, format="JPEG", quality=90)
    bv_jpg = append_buffer_view(glb, jpeg_buf.getvalue())

    big_png_buf = io.BytesIO()
    Image.new("RGBA", (300, 150), (40, 120, 220, 255)).save(big_png_buf, format="PNG")
    bv_big = append_buffer_view(glb, big_png_buf.getvalue())

    glb.doc["images"] = [
        {"bufferView": bv_jpg, "mimeType": "image/jpeg"},
        {"bufferView": bv_big, "mimeType": "image/png"},
    ]
    glb.doc["textures"] = [{"source": 0}, {"source": 1}]
    glb.doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
    glb.doc["materials"][0]["normalTexture"] = {"index": 1}

    src = tmp_path / "genai_jpeg.glb"
    dst = tmp_path / "guarded.glb"
    write_glb(src, glb)

    rep = ensure_png_textures(src, dst, max_dim=128)
    assert rep.changed is True
    assert rep.total_images == 2
    assert rep.converted_count == 1
    assert rep.resized_count == 1
    assert any("normalTexture" in w for w in rep.warnings)

    out_glb = read_glb(dst)
    for idx, im in enumerate(out_glb.doc["images"]):
        assert im["mimeType"] == "image/png"
        bv = out_glb.doc["bufferViews"][im["bufferView"]]
        off = bv.get("byteOffset", 0)
        payload = bytes(out_glb.binary[off : off + bv["byteLength"]])
        assert payload[:8] == PNG_MAGIC
        with Image.open(io.BytesIO(payload)) as pil:
            assert max(pil.size) <= 128
            if idx == 0:
                assert pil.size == (64, 32)
            else:
                assert pil.size == (128, 64)


def test_passthrough_when_already_valid_png(tmp_path: Path) -> None:
    glb = _make_base_glb()
    png_buf = io.BytesIO()
    Image.new("RGB", (32, 32), (10, 20, 30)).save(png_buf, format="PNG")
    bv = append_buffer_view(glb, png_buf.getvalue())
    glb.doc["images"] = [{"bufferView": bv, "mimeType": "image/png"}]
    src = tmp_path / "ok.glb"
    dst = tmp_path / "out.glb"
    write_glb(src, glb)

    rep = ensure_png_textures(src, dst, max_dim=128, copy_if_unchanged=False)
    assert rep.changed is False
    assert rep.converted_count == 0
    assert rep.resized_count == 0
    assert not dst.exists()


def test_converts_webp_data_uri_when_supported(tmp_path: Path) -> None:
    if not features.check("webp"):
        return
    glb = _make_base_glb()
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), (90, 180, 60)).save(buf, format="WEBP")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    glb.doc["images"] = [{"uri": f"data:image/webp;base64,{b64}", "mimeType": "image/webp"}]
    src = tmp_path / "webp.glb"
    dst = tmp_path / "webp_out.glb"
    write_glb(src, glb)

    rep = ensure_png_textures(src, dst, max_dim=128)
    assert rep.changed is True
    assert rep.converted_count == 1
    out = read_glb(dst)
    assert "uri" not in out.doc["images"][0]
    assert out.doc["images"][0]["mimeType"] == "image/png"
