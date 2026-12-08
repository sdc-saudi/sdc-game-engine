"""Automatic non-PNG (JPEG/WebP/etc.) -> PNG GLB image guard for `hullyeah`.

`hullyeah` v0.4.0 (`io.rs:587`) decodes PNG textures exclusively and silently
drops embedded JPEG/WebP images common in Meshy/Tripo GenAI GLBs. This guard
inspects every embedded image (`bufferView` or `data:` URI), transcodes non-PNG
payloads to PNG via Pillow, enforces `<= max_dim` resolution, and warns if the
source GLB carries secondary texture slots (`normalTexture`, `emissiveTexture`,
`metallicRoughnessTexture`) that `hullyeah` does not rebake.
"""

from __future__ import annotations

import base64
import io
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image

from sdc_engine.glb.io import append_buffer_view, read_glb, write_glb


@dataclass(frozen=True)
class ImageConversionRecord:
    index: int
    original_mime: str
    original_size: tuple[int, int]
    final_size: tuple[int, int]
    converted_to_png: bool
    resized: bool


@dataclass(frozen=True)
class TextureGuardReport:
    source: str
    output: str
    changed: bool
    total_images: int
    converted_count: int
    resized_count: int
    records: tuple[ImageConversionRecord, ...]
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "output": self.output,
            "changed": self.changed,
            "total_images": self.total_images,
            "converted_count": self.converted_count,
            "resized_count": self.resized_count,
            "records": [
                {
                    "index": r.index,
                    "original_mime": r.original_mime,
                    "original_size": list(r.original_size),
                    "final_size": list(r.final_size),
                    "converted_to_png": r.converted_to_png,
                    "resized": r.resized,
                }
                for r in self.records
            ],
            "warnings": list(self.warnings),
        }


def _decode_data_uri(uri: str) -> tuple[str, bytes]:
    header, b64 = uri.split(",", 1)
    mime = "application/octet-stream"
    if header.startswith("data:"):
        meta = header[5:]
        if ";" in meta:
            mime = meta.split(";", 1)[0] or mime
        elif meta:
            mime = meta
    return mime, base64.b64decode(b64)


def ensure_png_textures(
    src_glb: Path,
    dst_glb: Path,
    *,
    max_dim: int = 2048,
    copy_if_unchanged: bool = True,
) -> TextureGuardReport:
    """Copy or rewrite `src_glb` -> `dst_glb` ensuring every embedded image is PNG <= `max_dim`."""
    glb = read_glb(src_glb)
    images = glb.doc.get("images", [])
    warnings: list[str] = []

    # Warn if source materials carry secondary maps hullyeah drops on import.
    for m_idx, mat in enumerate(glb.doc.get("materials", ())):
        mname = mat.get("name", f"mat_{m_idx}")
        pbr = mat.get("pbrMetallicRoughness", {})
        for slot in ("normalTexture", "occlusionTexture", "emissiveTexture"):
            if slot in mat:
                warnings.append(
                    f"material {mname!r} has {slot} (hullyeah only imports baseColorTexture; preserve separately if needed)"
                )
        if "metallicRoughnessTexture" in pbr:
            warnings.append(
                f"material {mname!r} has metallicRoughnessTexture (hullyeah does not rebake source ORM maps)"
            )

    if not images:
        if copy_if_unchanged and src_glb.resolve() != dst_glb.resolve():
            dst_glb.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_glb, dst_glb)
        return TextureGuardReport(
            source=str(src_glb),
            output=str(dst_glb if copy_if_unchanged else src_glb),
            changed=False,
            total_images=0,
            converted_count=0,
            resized_count=0,
            records=(),
            warnings=tuple(warnings),
        )

    records: list[ImageConversionRecord] = []
    changed = False
    converted_count = 0
    resized_count = 0
    new_payloads: dict[int, bytes] = {}

    for idx, img_entry in enumerate(images):
        orig_mime = str(img_entry.get("mimeType", ""))
        if "bufferView" in img_entry:
            bv = glb.doc["bufferViews"][img_entry["bufferView"]]
            off = int(bv.get("byteOffset", 0))
            length = int(bv["byteLength"])
            raw = bytes(glb.binary[off : off + length])
        elif "uri" in img_entry and str(img_entry["uri"]).startswith("data:"):
            uri_mime, raw = _decode_data_uri(str(img_entry["uri"]))
            orig_mime = orig_mime or uri_mime
        else:
            warnings.append(f"image[{idx}] uses external URI {img_entry.get('uri')!r}; skipped")
            continue

        with Image.open(io.BytesIO(raw)) as pil_img:
            pil_fmt = (pil_img.format or "").upper()
            orig_size = pil_img.size
            if not orig_mime:
                orig_mime = f"image/{pil_fmt.lower()}" if pil_fmt else "application/octet-stream"

            is_png = pil_fmt == "PNG" and orig_mime == "image/png" and "bufferView" in img_entry
            w, h = orig_size
            needs_resize = max(w, h) > max_dim
            if needs_resize:
                scale = max_dim / float(max(w, h))
                new_size = (max(1, round(w * scale)), max(1, round(h * scale)))
            else:
                new_size = orig_size

            if not is_png or needs_resize:
                work = pil_img
                if needs_resize:
                    work = work.resize(new_size, Image.Resampling.LANCZOS)
                if work.mode not in ("RGB", "RGBA", "L", "LA"):
                    work = work.convert("RGBA" if "A" in work.getbands() else "RGB")
                out_buf = io.BytesIO()
                work.save(out_buf, format="PNG", optimize=True)
                new_payloads[idx] = out_buf.getvalue()
                changed = True
                did_convert = pil_fmt != "PNG" or orig_mime != "image/png"
                if did_convert:
                    converted_count += 1
                if needs_resize:
                    resized_count += 1
                records.append(
                    ImageConversionRecord(
                        index=idx,
                        original_mime=orig_mime,
                        original_size=orig_size,
                        final_size=new_size,
                        converted_to_png=did_convert,
                        resized=needs_resize,
                    )
                )
            else:
                records.append(
                    ImageConversionRecord(
                        index=idx,
                        original_mime=orig_mime,
                        original_size=orig_size,
                        final_size=orig_size,
                        converted_to_png=False,
                        resized=False,
                    )
                )

    if not changed:
        if copy_if_unchanged and src_glb.resolve() != dst_glb.resolve():
            dst_glb.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_glb, dst_glb)
    else:
        for idx, png_bytes in new_payloads.items():
            entry = glb.doc["images"][idx]
            entry.pop("uri", None)
            entry["mimeType"] = "image/png"
            entry["bufferView"] = append_buffer_view(glb, png_bytes, align=4)
        # Compact bufferViews so discarded JPEG/WebP bytes are not left behind.
        _compact_buffer_views(glb)
        write_glb(dst_glb, glb)

    return TextureGuardReport(
        source=str(src_glb),
        output=str(dst_glb),
        changed=changed,
        total_images=len(images),
        converted_count=converted_count,
        resized_count=resized_count,
        records=tuple(records),
        warnings=tuple(warnings),
    )


def _compact_buffer_views(glb: Any) -> None:
    """Keep only bufferViews referenced by accessors or images."""
    used: set[int] = set()
    for acc in glb.doc.get("accessors", ()):
        if "bufferView" in acc:
            used.add(int(acc["bufferView"]))
    for img in glb.doc.get("images", ()):
        if "bufferView" in img:
            used.add(int(img["bufferView"]))

    old_views = glb.doc.get("bufferViews", [])
    old_bin = bytes(glb.binary)
    new_views: list[dict[str, Any]] = []
    new_bin = bytearray()
    remap: dict[int, int] = {}

    for old_idx in sorted(used):
        view = dict(old_views[old_idx])
        pad = (-len(new_bin)) % 4
        if pad:
            new_bin.extend(b"\0" * pad)
        src_off = int(view.get("byteOffset", 0))
        length = int(view["byteLength"])
        view["buffer"] = 0
        view["byteOffset"] = len(new_bin)
        new_bin.extend(old_bin[src_off : src_off + length])
        remap[old_idx] = len(new_views)
        new_views.append(view)

    for acc in glb.doc.get("accessors", ()):
        if "bufferView" in acc:
            acc["bufferView"] = remap[int(acc["bufferView"])]
    for img in glb.doc.get("images", ()):
        if "bufferView" in img:
            img["bufferView"] = remap[int(img["bufferView"])]

    glb.doc["bufferViews"] = new_views
    glb.binary = new_bin
