"""Subprocess-only wrapper for `sculta` (GPL-3.0-or-later, strict OS boundary).

Never embeds or links any `sculta-*` Rust crate; communicates exclusively over
CLI arguments, stdin/stdout JSON, and output artifact files.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sdc_engine.glb.io import assert_unquantized, read_glb
from sdc_engine.workers import WorkerResult, exec_subprocess


def eval_sculta(
    sculta_bin: Path,
    script_path: Path,
    out_glb: Path,
    *,
    render_png: Path | None = None,
    render_view: str = "quad",
    render_size: int = 512,
    draw_svg: Path | None = None,
    scene: bool = True,
    strict: bool = True,
    critique: bool = True,
    profile: str = "mechanical",
    unit: str = "m",
    pivot: str | None = None,
    smooth_deg: float | None = None,
    report_json: Path | None = None,
    timeout_s: int = 90,
) -> WorkerResult:
    """Evaluate a `.sculta` source file into a watertight unquantized multi-part `.glb`."""
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(sculta_bin), "eval", "--unit", unit, "--json"]
    if scene:
        cmd.append("--scene")
    cmd.append("--strict" if strict else "--no-strict")
    if critique:
        cmd.extend(["--critique", "--profile", profile])
    if pivot is not None:
        cmd.extend(["--pivot", pivot])
    if smooth_deg is not None:
        cmd.extend(["--smooth", str(smooth_deg)])
    cmd.extend(["--out", str(out_glb)])
    if render_png is not None:
        render_png.parent.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--render", str(render_png), "--view", render_view, "--size", str(render_size)])
    if draw_svg is not None:
        draw_svg.parent.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--draw", str(draw_svg)])
    cmd.append(str(script_path))

    rc, ms, stdout, stderr = exec_subprocess("sculta", cmd, timeout_s=timeout_s)
    payload: dict[str, Any] = json.loads(stdout) if stdout.strip() else {}
    if report_json is not None:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(payload, indent=2), "utf-8")

    if strict and not payload.get("ok", False):
        raise RuntimeError(f"sculta reported ok=false for {script_path}: {payload}")

    glb = read_glb(out_glb)
    assert_unquantized(glb, f"sculta:{out_glb.name}")

    # Enforce strict topology and zero intersecting mechanical contacts when critique runs.
    lint = payload.get("lint", {})
    findings = lint.get("findings", [])
    intersections = [
        c for c in lint.get("contacts", []) if str(c.get("kind", "")).upper() == "INTERSECTING"
    ]
    if strict and intersections:
        raise RuntimeError(
            f"sculta mechanical critique found {len(intersections)} INTERSECTING pair(s): {intersections}"
        )

    parts = payload.get("parts", {})
    total_tris = sum(int(p.get("tris", 0)) for p in parts.values())
    all_watertight = all(bool(p.get("watertight", False)) for p in parts.values()) if parts else False
    if strict and parts and not all_watertight:
        bad = [k for k, p in parts.items() if not p.get("watertight", False)]
        raise RuntimeError(f"sculta non-watertight part(s): {bad}")

    outputs = {"glb": str(out_glb)}
    if render_png is not None:
        outputs["render_png"] = str(render_png)
    if draw_svg is not None:
        outputs["draw_svg"] = str(draw_svg)
    if report_json is not None:
        outputs["report_json"] = str(report_json)

    metrics = {
        "core_ms": payload.get("elapsed_ms"),
        "parts": sorted(parts.keys()),
        "part_count": len(parts),
        "total_tris": total_tris,
        "all_watertight": all_watertight,
        "lint_clean": lint.get("clean"),
        "lint_findings": len(findings),
        "intersections": len(intersections),
        "glb_bytes": out_glb.stat().st_size,
    }
    return WorkerResult(
        tool="sculta",
        cmd=tuple(cmd),
        exit_code=rc,
        elapsed_ms=ms,
        stdout=stdout,
        stderr=stderr,
        outputs=outputs,
        metrics=metrics,
    )
