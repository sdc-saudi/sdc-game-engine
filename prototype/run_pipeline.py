#!/usr/bin/env python3
"""Run and time the full SDC cross-engine pipeline prototype end-to-end.

Stages:
  1. Sculta:   parametric .sculta -> watertight multi-part GLB + quad PNG + SVG + critique JSON
  2. Hullyeah: repair + LSCM UV pack + tangent-space PBR map bake (512^2) + per-part convex hulls
  3. BoneDry:  rigid 2-DoF joint rig + swept CCD lint + 3 clips (yaw_param, pitch_param, patrol)
  4. Splicer:  multi-clip GLB splice + UCX_* -> -convcolonly node rename + AnyMachine extras
  5. Jolteon:  OpenPBR EEVEE-Lite AgX 4-view studio verification render (--strict oracle)
  6. Godot 4:  headless --import + compile-all + Jolt collider & seek(t) kinematics check
  7. Godot 4:  optional DISPLAY=:0 hardware viewport screenshot capture (wrapped in timeout)
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJ = ROOT.parent
BIN = PROJ / "tools" / "bin"
ASSETS = ROOT / "assets"
BUILD = ROOT / "build"
GODOT_APP = ROOT / "godot_app"
LOG_DIR = Path("/home/zerox/Dev/hq/_system/scratchpad")


def run_step(label: str, cmd: list[str], timeout: int = 60, check: bool = True) -> dict:
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=timeout)
    ms = round((time.perf_counter() - t0) * 1000.0, 2)
    res = {
        "label": label,
        "ms": ms,
        "exit": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
    }
    print(f"[{label:22}] exit={proc.returncode}  {ms:8.1f} ms")
    if check and proc.returncode != 0:
        print("STDOUT:", proc.stdout[-1500:])
        print("STDERR:", proc.stderr[-1500:])
        raise RuntimeError(f"step failed: {label} (exit={proc.returncode})")
    return res


def main() -> None:
    BUILD.mkdir(parents=True, exist_ok=True)
    (GODOT_APP / "assets").mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}

    # 1. Sculta CAD + critique + quad preview + blueprint
    r1 = run_step(
        "sculta_eval",
        [
            str(BIN / "sculta"),
            "eval",
            "--scene",
            "--strict",
            "--critique",
            "--profile",
            "mechanical",
            "--out",
            str(BUILD / "01_cad.glb"),
            "--render",
            str(BUILD / "01_sculta_quad.png"),
            "--view",
            "quad",
            "--size",
            "512",
            "--draw",
            str(BUILD / "01_blueprint.svg"),
            "--json",
            str(ASSETS / "turret_hinge.sculta"),
        ],
    )
    timings["sculta_eval_ms"] = r1["ms"]
    (BUILD / "01_sculta_report.json").write_text(r1["stdout"], "utf-8")

    # 1b. Quick pivot preservation check via stdin
    pivot_code = (ASSETS / "turret_hinge.sculta").read_text("utf-8") + (
        "\nturret = turret | pivot((0, 0, 0.062))\n"
        "arm = arm | pivot((0, 0, 0.132))\n"
    )
    t0 = time.perf_counter()
    rp = subprocess.run(
        [str(BIN / "sculta"), "eval", "--scene", "--strict", "--out", str(BUILD / "01_cad_pivots.glb"), "-"],
        check=False,
        input=pivot_code,
        capture_output=True,
        text=True,
        timeout=30,
    )
    timings["sculta_pivots_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
    if rp.returncode != 0:
        print("WARN pivot check failed:", rp.stderr[:600])

    # 2. Hullyeah conditioning + UV pack + 512^2 baked Normal/ORM/Albedo + per-part convex hulls
    hull_pipe = (
        "| weld(preserve_parts=true) | fix_normals() | uv_pack() "
        "| bake_maps(res=512) | decompose(per_part=true, max_hulls=6)"
    )
    r2 = run_step(
        "hullyeah_condition",
        [
            str(BIN / "hullyeah"),
            "eval",
            "--in",
            str(BUILD / "01_cad.glb"),
            "--strict",
            "--json",
            "-e",
            hull_pipe,
            "--out",
            str(BUILD / "02_visual.glb"),
            "--render",
            str(BUILD / "02_hullyeah_studio.png"),
        ],
        timeout=120,
    )
    timings["hullyeah_condition_ms"] = r2["ms"]
    (BUILD / "02_hullyeah_report.json").write_text(r2["stdout"], "utf-8")

    # 3. BoneDry rigid rigging + swept CCD lint for all 3 clips
    for cname in ("yaw_param", "pitch_param", "patrol"):
        rb = run_step(
            f"bonedry_{cname}",
            [
                str(BIN / "bonedry"),
                "eval",
                "--strict",
                "--json",
                "--in",
                str(BUILD / "02_visual.glb"),
                "--out",
                str(BUILD / f"03_motion_{cname}.glb"),
                str(ASSETS / f"{cname}.bd"),
            ],
            timeout=60,
        )
        timings[f"bonedry_{cname}_ms"] = rb["ms"]
        (BUILD / f"03_bonedry_{cname}.json").write_text(rb["stdout"], "utf-8")

    # 4. Multi-clip splice + UCX_* -> -convcolonly rename + AnyMachine extras
    final_glb = BUILD / "03_turret_hinge_godot.glb"
    r4 = run_step(
        "sdc_splice",
        [
            sys.executable,
            str(ROOT / "scripts" / "sdc_splice.py"),
            "--visual",
            str(BUILD / "02_visual.glb"),
            "--motion",
            f"yaw_param={BUILD / '03_motion_yaw_param.glb'}",
            "--motion",
            f"pitch_param={BUILD / '03_motion_pitch_param.glb'}",
            "--motion",
            f"patrol-loop={BUILD / '03_motion_patrol.glb'}",
            "--manifest",
            str(ASSETS / "turret_hinge_manifest.json"),
            "--root-name",
            "TurretHinge",
            "--out",
            str(final_glb),
        ],
    )
    timings["sdc_splice_ms"] = r4["ms"]
    (BUILD / "03_splice_report.json").write_text(r4["stdout"], "utf-8")

    # 5. Jolteon OpenPBR EEVEE-Lite AgX 4-view verification render
    r5 = run_step(
        "jolteon_4view",
        [
            str(BIN / "jolteon"),
            "render",
            str(BUILD / "02_visual.glb"),
            "--mode",
            "fast",
            "--backend",
            "cpu",
            "--res",
            "640x640",
            "--tone",
            "agx",
            "--env",
            "studio_3point",
            "--sheet",
            "4view",
            "--strict",
            "--out",
            str(BUILD / "02_jolteon_4view.png"),
        ],
        timeout=90,
    )
    timings["jolteon_4view_ms"] = r5["ms"]
    (BUILD / "02_jolteon_stdout.txt").write_text(r5["stdout"] + "\n" + r5["stderr"], "utf-8")

    # 6. Copy into Godot 4.7.2 app, headless --import, and headless verification
    shutil.copy2(final_glb, GODOT_APP / "assets" / "turret_hinge.glb")
    r6a = run_step(
        "godot_import",
        ["godot", "--headless", "--path", str(GODOT_APP), "--import"],
        timeout=90,
    )
    timings["godot_import_ms"] = r6a["ms"]

    r6b = run_step(
        "godot_verify",
        ["godot", "--headless", "--path", str(GODOT_APP), "--script", "res://scripts/verify_scene.gd"],
        timeout=60,
    )
    timings["godot_verify_ms"] = r6b["ms"]
    (LOG_DIR / "godot_verify.log").write_text(r6b["stdout"] + "\n---STDERR---\n" + r6b["stderr"], "utf-8")

    # Check Godot stderr/stdout for silent SCRIPT ERROR / ERROR lines!
    err_lines = [
        ln for ln in (r6b["stdout"] + "\n" + r6b["stderr"]).splitlines()
        if re.match(r"^\s*(SCRIPT ERROR|ERROR):", ln)
    ]

    # 7. Hardware Godot capture if DISPLAY is set
    capture_ok = False
    if os.environ.get("DISPLAY"):
        r7 = run_step(
            "godot_capture",
            ["timeout", "25", "godot", "--path", str(GODOT_APP), "--script", "res://scripts/capture_frame.gd"],
            timeout=35,
            check=False,
        )
        timings["godot_capture_ms"] = r7["ms"]
        capture_ok = r7["exit"] == 0 and "GODOT_CAPTURES_OK" in r7["stdout"]
        (LOG_DIR / "godot_capture.log").write_text(r7["stdout"] + "\n---STDERR---\n" + r7["stderr"], "utf-8")

    # Inspect pivot GLB node translations
    pivot_nodes = {}
    if (BUILD / "01_cad_pivots.glb").exists():
        sys.path.insert(0, str(ROOT / "scripts"))
        from sdc_splice import read_glb
        pdoc, _ = read_glb(BUILD / "01_cad_pivots.glb")
        for n in pdoc.get("nodes", []):
            pivot_nodes[n.get("name", "?")] = {
                k: n[k] for k in ("translation", "rotation", "scale") if k in n
            }

    summary = {
        "timings_ms": timings,
        "total_rust_plus_splice_ms": round(
            timings["sculta_eval_ms"]
            + timings["hullyeah_condition_ms"]
            + timings["bonedry_yaw_param_ms"]
            + timings["bonedry_pitch_param_ms"]
            + timings["bonedry_patrol_ms"]
            + timings["sdc_splice_ms"],
            2,
        ),
        "file_sizes_bytes": {
            p.name: p.stat().st_size
            for p in sorted(BUILD.glob("*"))
            if p.is_file()
        },
        "pivot_glb_nodes": pivot_nodes,
        "godot_error_lines": err_lines,
        "godot_capture_ok": capture_ok,
    }
    (BUILD / "pipeline_summary.json").write_text(json.dumps(summary, indent=2), "utf-8")
    print("\n=== SUMMARY ===")
    print(json.dumps(summary, indent=2))
    print("\n=== GODOT VERIFY OUTPUT ===")
    print(r6b["stdout"])


if __name__ == "__main__":
    main()
