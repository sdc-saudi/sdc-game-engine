"""Hardened subprocess wrapper for `jolteon` (MIT) headless OpenPBR renderer."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from sdc_engine.workers import WorkerResult, exec_subprocess

HEADER_RE = re.compile(
    r"OK\s+\[(?P<ms>[\d.]+)ms\s+(?P<backend>[^\]]+)\]\s+(?P<w>\d+)x(?P<h>\d+)\s+hash=(?P<hash>[0-9a-fA-F]+)\s+strict=(?P<strict>\w+)"
)
PHOTO_RE = re.compile(
    r"Y_p05=(?P<p05>[\d.]+)\s+p50=(?P<p50>[\d.]+)\s+p95=(?P<p95>[\d.]+)\s+\|\s+black=(?P<black>[\d.]+)%\s+blown=(?P<blown>[\d.]+)%\s+stdev=(?P<stdev>[\d.]+)"
)
CAM_RE = re.compile(r"clip=(?P<clip>\d+)\s+nan=(?P<nan>\d+)")


def parse_jolteon_oracle(stdout: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    hm = HEADER_RE.search(stdout)
    if hm:
        out["core_ms"] = float(hm.group("ms"))
        out["backend"] = hm.group("backend")
        out["resolution"] = [int(hm.group("w")), int(hm.group("h"))]
        out["hash"] = hm.group("hash")
        out["strict"] = hm.group("strict")
    pm = PHOTO_RE.search(stdout)
    if pm:
        out["y_p05"] = float(pm.group("p05"))
        out["y_p50"] = float(pm.group("p50"))
        out["y_p95"] = float(pm.group("p95"))
        out["black_pct"] = float(pm.group("black"))
        out["blown_pct"] = float(pm.group("blown"))
        out["stdev"] = float(pm.group("stdev"))
    cm = CAM_RE.search(stdout)
    if cm:
        out["clip_border_px"] = int(cm.group("clip"))
        out["nan_count"] = int(cm.group("nan"))
    return out


def render_jolteon(
    jolteon_bin: Path,
    in_glb: Path,
    out_png: Path,
    *,
    mode: str = "fast",
    backend: str = "cpu",
    res: str = "640x640",
    spp: int | None = None,
    tone: str = "agx",
    env: str = "studio_3point",
    sheet: str | None = "4view",
    strict: bool = True,
    log_path: Path | None = None,
    timeout_s: int = 120,
) -> WorkerResult:
    """Render an OpenPBR AgX verification frame or contact sheet via `jolteon`."""
    out_png.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        str(jolteon_bin),
        "render",
        str(in_glb),
        "--mode",
        mode,
        "--backend",
        backend,
        "--res",
        res,
        "--tone",
        tone,
        "--env",
        env,
        "--strict" if strict else "--no-strict",
        "--out",
        str(out_png),
    ]
    if sheet:
        cmd.extend(["--sheet", sheet])
    if spp is not None:
        cmd.extend(["--spp", str(spp)])

    rc, ms, stdout, stderr = exec_subprocess("jolteon", cmd, timeout_s=timeout_s)
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(stdout + ("\n---STDERR---\n" + stderr if stderr else ""), "utf-8")

    oracle = parse_jolteon_oracle(stdout)
    if strict and oracle.get("strict") not in (None, "PASS"):
        raise RuntimeError(f"jolteon strict oracle failed: {oracle}")
    if oracle.get("nan_count", 0) != 0:
        raise RuntimeError(f"jolteon produced NaN pixels: {oracle}")

    outputs = {"png": str(out_png)}
    if log_path is not None:
        outputs["log"] = str(log_path)
    return WorkerResult(
        tool="jolteon",
        cmd=tuple(cmd),
        exit_code=rc,
        elapsed_ms=ms,
        stdout=stdout,
        stderr=stderr,
        outputs=outputs,
        metrics={**oracle, "png_bytes": out_png.stat().st_size},
    )
