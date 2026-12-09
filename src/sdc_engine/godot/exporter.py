"""Godot 4 export wrapper with WebGL2 C# guard, `<= 42 MB` wasm gate, and `.pck` smoke check."""

from __future__ import annotations

import configparser
import gzip
import subprocess
import time
from pathlib import Path
from typing import Any, Literal

from sdc_engine.config import ToolchainConfig
from sdc_engine.godot.bridge_headless import extract_godot_errors
from sdc_engine.godot.check_project import _iter_project_files, _unquote
from sdc_engine.platform_paths import godot_export_templates_dir

DEFAULT_WEB_WASM_MAX_MB = 42.0


def parse_export_presets(project_dir: Path) -> list[dict[str, Any]]:
    ep = project_dir / "export_presets.cfg"
    if not ep.is_file():
        return []
    parser = configparser.RawConfigParser()
    parser.read_string(ep.read_text("utf-8", errors="replace"))
    out: list[dict[str, Any]] = []
    for sec in parser.sections():
        if sec.startswith("preset.") and sec.count(".") == 1:
            opt = f"{sec}.options"
            thread_sup = None
            if parser.has_section(opt) and parser.has_option(opt, "variant/thread_support"):
                thread_sup = parser.get(opt, "variant/thread_support").strip().lower() == "true"
            out.append(
                {
                    "section": sec,
                    "name": _unquote(parser.get(sec, "name", fallback="")),
                    "platform": _unquote(parser.get(sec, "platform", fallback="")),
                    "export_path": _unquote(parser.get(sec, "export_path", fallback="")),
                    "thread_support": thread_sup,
                }
            )
    return out


def check_export_templates(cfg: ToolchainConfig) -> tuple[bool, Path]:
    ver_dir = (
        cfg.lock.get("godot", {})
        .get("export_templates", {})
        .get("version_dir", "4.7.2.stable")
    )
    tpl_dir = godot_export_templates_dir(str(ver_dir))
    installed = tpl_dir.is_dir() and any(tpl_dir.iterdir())
    return installed, tpl_dir


def inspect_web_wasm(out_dir: Path, *, max_uncompressed_mb: float = DEFAULT_WEB_WASM_MAX_MB) -> dict[str, Any]:
    """Measure uncompressed and gzipped size of exported WebGL2 `.wasm` payload."""
    wasms = sorted(out_dir.glob("*.wasm"))
    if not wasms:
        return {"ok": False, "error": f"No .wasm artifact found in {out_dir}"}
    wasm = wasms[0]
    raw = wasm.read_bytes()
    gz = gzip.compress(raw, compresslevel=6)
    raw_mb = round(len(raw) / (1024.0 * 1024.0), 3)
    gz_mb = round(len(gz) / (1024.0 * 1024.0), 3)
    within = raw_mb <= max_uncompressed_mb
    return {
        "ok": within,
        "file": str(wasm),
        "uncompressed_bytes": len(raw),
        "uncompressed_mb": raw_mb,
        "gzipped_bytes": len(gz),
        "gzipped_mb": gz_mb,
        "max_uncompressed_mb": max_uncompressed_mb,
        "error": None
        if within
        else f"{wasm.name} is {raw_mb:.2f} MB uncompressed (exceeds <= {max_uncompressed_mb:.1f} MB gate)",
    }


def export_godot_project(
    project_dir: Path,
    preset: str,
    out_path: Path,
    *,
    mode: Literal["release", "debug", "pack"] = "release",
    cfg: ToolchainConfig | None = None,
    smoke_main_pack: bool = False,
    smoke_frames: int = 3,
    max_web_wasm_mb: float | None = None,
    strict_web_threads: bool = False,
    timeout_s: int = 300,
) -> dict[str, Any]:
    """Export a Godot 4 project preset with WebGL2 C# / wasm-size / template guards."""
    tc = cfg or ToolchainConfig.discover()
    root = project_dir.resolve()
    out_resolved = out_path.resolve()
    presets = parse_export_presets(root)
    match = next((p for p in presets if p["name"] == preset), None)
    if match is None:
        avail = [p["name"] for p in presets]
        raise ValueError(f"Export preset {preset!r} not found in {root / 'export_presets.cfg'} (available: {avail})")

    platform_name = str(match["platform"])
    is_web = platform_name.lower() == "web"
    warnings: list[str] = []

    # Hard WebGL2 C# guard (no official C# Web export in Godot 4.7.2 or 4.8 RC2)
    cs_files = [p for p in _iter_project_files(root) if p.suffix in (".cs", ".csproj")]
    if is_web and cs_files:
        raise ValueError(
            f"WebGL2 export preset {preset!r} blocked: project contains {len(cs_files)} C# file(s) "
            "(.cs/.csproj). Godot 4.7/4.8 does not support official C# Web export; use GDScript-only."
        )
    if is_web and match.get("thread_support") is True:
        msg = f"Web preset {preset!r} has variant/thread_support=true (requires COOP/COEP headers)."
        if strict_web_threads:
            raise ValueError(msg)
        warnings.append(msg)

    # Full binary exports need installed export templates; `--export-pack` does not.
    if mode in ("release", "debug"):
        has_tpl, tpl_dir = check_export_templates(tc)
        if not has_tpl:
            raise FileNotFoundError(
                f"Godot export templates missing at {tpl_dir}. "
                "Install via `sdc setup --with-godot-templates` "
                "or run with `mode='pack'` (--export-pack) for a zero-template .pck check."
            )

    flag = {"release": "--export-release", "debug": "--export-debug", "pack": "--export-pack"}[mode]
    out_resolved.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(tc.require("godot")),
        "--headless",
        "--path",
        str(root),
        flag,
        preset,
        str(out_resolved),
    ]
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    ms = round((time.perf_counter() - t0) * 1000.0, 2)
    err_lines = extract_godot_errors(proc.stdout, proc.stderr)
    ok = proc.returncode == 0 and out_resolved.is_file() and not err_lines

    wasm_info: dict[str, Any] | None = None
    if ok and is_web and mode != "pack":
        limit = (
            max_web_wasm_mb
            if max_web_wasm_mb is not None
            else float(tc.lock.get("godot", {}).get("webgl2_wasm_max_mb", DEFAULT_WEB_WASM_MAX_MB))
        )
        wasm_info = inspect_web_wasm(out_resolved.parent, max_uncompressed_mb=limit)
        if not wasm_info.get("ok"):
            ok = False

    pck_smoke: dict[str, Any] | None = None
    if ok and mode == "pack" and smoke_main_pack:
        t_sm = time.perf_counter()
        sp = subprocess.run(
            [
                str(tc.require("godot")),
                "--headless",
                "--main-pack",
                str(out_resolved),
                "--quit-after",
                str(smoke_frames),
            ],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        sm_errs = extract_godot_errors(sp.stdout, sp.stderr)
        sm_ok = sp.returncode == 0 and not sm_errs
        if not sm_ok:
            ok = False
        pck_smoke = {
            "ok": sm_ok,
            "exit_code": sp.returncode,
            "elapsed_ms": round((time.perf_counter() - t_sm) * 1000.0, 2),
            "error_lines": sm_errs,
        }

    return {
        "ok": ok,
        "preset": preset,
        "platform": platform_name,
        "mode": mode,
        "output": str(out_resolved),
        "bytes": out_resolved.stat().st_size if out_resolved.is_file() else 0,
        "elapsed_ms": ms,
        "exit_code": proc.returncode,
        "error_lines": err_lines,
        "warnings": warnings,
        "web_wasm": wasm_info,
        "main_pack_smoke": pck_smoke,
    }
