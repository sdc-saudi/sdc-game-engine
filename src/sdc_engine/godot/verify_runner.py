"""Deterministic multi-stage Godot 4 verification runner (`sdc verify`).

Executes:
  1. Static project graph & 4.8-RC2 forward-gate check (`check_godot_project`)
  2. `gdlint` style/parse check (when available on PATH)
  3. Headless `godot --import` (skipped with `--skip-import`)
  4. Autoload-safe compile-all (`check_scripts_compile.gd`)
  5. Conditional `dotnet build` gate (runs ONLY when `.csproj` files exist;
     validates SDK major >= 8 for 4.7.x and >= 10 for 4.8+)
  6. Lazy shader compilation (`compile_shaders.gd`)
  7. Headless smoke run (when `run/main_scene` is configured or `--smoke-scene` given)
  8. Optional `SceneTree` test scripts (`tests/test_*.gd`)
  9. Optional hardware visual proof capture (`--capture-script`, `DISPLAY=:0`)

Every Godot invocation greps combined stdout + stderr for
`^\\s*(SCRIPT ERROR|ERROR|SHADER ERROR):` because Godot exits 0 on script errors.
"""

from __future__ import annotations

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from sdc_engine.config import ToolchainConfig
from sdc_engine.godot.bridge_headless import HeadlessBridge, extract_godot_errors
from sdc_engine.godot.check_project import _iter_project_files, check_godot_project
from sdc_engine.resources import godot_script_path

MAIN_SCENE_RE = re.compile(r'^\s*run/main_scene\s*=\s*"([^"]+)"', re.MULTILINE)


def _extract_tagged_json(stdout: str, prefix: str) -> dict[str, Any]:
    for line in stdout.splitlines():
        if line.startswith(prefix):
            try:
                return json.loads(line[len(prefix) :])
            except json.JSONDecodeError:
                pass
    return {}


def _check_dotnet_gate(project_dir: Path, cfg: ToolchainConfig, godot_minor: tuple[int, int]) -> dict[str, Any]:
    csprojs = [p for p in _iter_project_files(project_dir) if p.suffix == ".csproj"]
    if not csprojs:
        return {"stage": "dotnet_build", "status": "skipped", "ok": True, "reason": "no .csproj files (GDScript-only)"}
    if cfg.dotnet is None:
        return {
            "stage": "dotnet_build",
            "status": "failed",
            "ok": False,
            "error": "Project contains .csproj file(s) but `dotnet` SDK is not installed.",
        }
    min_major = 10 if godot_minor >= (4, 8) else 8
    sdk_proc = subprocess.run(
        [str(cfg.dotnet), "--list-sdks"],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    majors: list[int] = []
    for ln in sdk_proc.stdout.splitlines():
        m = re.match(r"^(\d+)\.", ln.strip())
        if m:
            majors.append(int(m.group(1)))
    if not majors or max(majors) < min_major:
        return {
            "stage": "dotnet_build",
            "status": "failed",
            "ok": False,
            "error": f"Godot {godot_minor[0]}.{godot_minor[1]} requires .NET SDK >= {min_major}.0 (found {majors})",
        }
    t0 = time.perf_counter()
    built: list[dict[str, Any]] = []
    all_ok = True
    for cp in csprojs:
        pr = subprocess.run(
            [str(cfg.dotnet), "build", str(cp), "--nologo"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        ok = pr.returncode == 0
        if not ok:
            all_ok = False
        built.append({"csproj": str(cp.relative_to(project_dir)), "exit": pr.returncode, "ok": ok})
    return {
        "stage": "dotnet_build",
        "status": "passed" if all_ok else "failed",
        "ok": all_ok,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "sdk_majors": sorted(set(majors)),
        "min_required_major": min_major,
        "projects": built,
    }


def verify_godot_project(
    project_dir: Path,
    *,
    cfg: ToolchainConfig | None = None,
    skip_import: bool = False,
    skip_gdlint: bool = False,
    run_tests: bool = True,
    test_scripts: list[str] | None = None,
    smoke_scene: str | None = None,
    smoke_frames: int = 5,
    capture_script: str | None = None,
    capture_out: Path | None = None,
    strict_format: bool = True,
    enforce_48_gates: bool = True,
    require_uids: bool = False,
    log_dir: Path | None = None,
) -> dict[str, Any]:
    """Run deterministic Godot 4 verification gates and return structured JSON report."""
    t_all = time.perf_counter()
    tc = cfg or ToolchainConfig.discover()
    root = project_dir.resolve()
    stages: list[dict[str, Any]] = []
    all_ok = True

    def record(entry: dict[str, Any]) -> None:
        nonlocal all_ok
        stages.append(entry)
        if not entry.get("ok", False):
            all_ok = False

    # 1. Static graph & 4.8 forward-gate check
    t0 = time.perf_counter()
    static_rep = check_godot_project(
        root,
        strict_format=strict_format,
        enforce_48_gates=enforce_48_gates,
        require_uids=require_uids,
    )
    record(
        {
            "stage": "static_check",
            "status": "passed" if static_rep["ok"] else "failed",
            "ok": static_rep["ok"],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "error_count": static_rep["error_count"],
            "warning_count": static_rep["warning_count"],
            "advisory_count": static_rep["advisory_count"],
            "files_checked": static_rep["files_checked"],
            "issues": static_rep["issues"],
        }
    )

    godot_minor_list = static_rep["fingerprint"].get("godot_minor", [4, 7])
    godot_minor = (int(godot_minor_list[0]), int(godot_minor_list[1]))

    # 2. gdlint
    gd_files = [p for p in _iter_project_files(root) if p.suffix == ".gd"]
    if skip_gdlint or not gd_files:
        record({"stage": "gdlint", "status": "skipped", "ok": True, "files": len(gd_files)})
    elif tc.gdlint is None:
        record({"stage": "gdlint", "status": "skipped", "ok": True, "reason": "gdlint not installed"})
    else:
        t0 = time.perf_counter()
        pr = subprocess.run(
            [str(tc.gdlint), *[str(p) for p in gd_files]],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
        record(
            {
                "stage": "gdlint",
                "status": "passed" if pr.returncode == 0 else "failed",
                "ok": pr.returncode == 0,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
                "files": len(gd_files),
                "output": (pr.stdout + pr.stderr).strip()[-1000:],
            }
        )

    # Stop before engine stages if project.godot itself is missing or godot binary absent.
    if not (root / "project.godot").is_file() or tc.godot is None:
        if tc.godot is None:
            record({"stage": "godot_binary", "status": "failed", "ok": False, "error": "godot binary not found"})
        return {
            "ok": all_ok,
            "project_dir": str(root),
            "fingerprint": static_rep["fingerprint"],
            "elapsed_ms": round((time.perf_counter() - t_all) * 1000.0, 2),
            "stages": stages,
        }

    hl = HeadlessBridge(tc.godot)
    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)

    # 3. Headless --import
    if skip_import:
        record({"stage": "godot_import", "status": "skipped", "ok": True})
    else:
        imp = hl.import_assets(root)
        if log_dir:
            (log_dir / "godot_import.log").write_text(imp.stdout + "\n" + imp.stderr, "utf-8")
        record(
            {
                "stage": "godot_import",
                "status": "passed" if imp.ok else "failed",
                "ok": imp.ok,
                "elapsed_ms": imp.elapsed_ms,
                "exit_code": imp.exit_code,
                "error_lines": imp.data.get("error_lines", []),
            }
        )

    # 4. Autoload-safe compile-all scripts
    compile_gd = str(godot_script_path("check_scripts_compile.gd"))
    cmp_res = hl.run_script(root, compile_gd, headless=True)
    cmp_json = _extract_tagged_json(cmp_res.stdout, "SDC_COMPILE_JSON:")
    cmp_ok = cmp_res.ok and bool(cmp_json.get("ok", cmp_res.exit_code == 0))
    if log_dir:
        (log_dir / "compile_scripts.log").write_text(cmp_res.stdout + "\n" + cmp_res.stderr, "utf-8")
    record(
        {
            "stage": "compile_scripts",
            "status": "passed" if cmp_ok else "failed",
            "ok": cmp_ok,
            "elapsed_ms": cmp_res.elapsed_ms,
            "scripts_checked": cmp_json.get("scripts_checked", 0),
            "failed": cmp_json.get("failed", []),
            "error_lines": cmp_res.data.get("error_lines", []),
        }
    )

    # 5. Conditional dotnet build gate
    record(_check_dotnet_gate(root, tc, godot_minor))

    # 6. Lazy shader compilation
    shader_gd = str(godot_script_path("compile_shaders.gd"))
    sh_res = hl.run_script(root, shader_gd, headless=True)
    sh_json = _extract_tagged_json(sh_res.stdout, "SDC_SHADERS_JSON:")
    sh_ok = sh_res.ok and bool(sh_json.get("ok", sh_res.exit_code == 0))
    if log_dir:
        (log_dir / "compile_shaders.log").write_text(sh_res.stdout + "\n" + sh_res.stderr, "utf-8")
    record(
        {
            "stage": "compile_shaders",
            "status": "passed" if sh_ok else "failed",
            "ok": sh_ok,
            "elapsed_ms": sh_res.elapsed_ms,
            "shaders_checked": sh_json.get("shaders_checked", 0),
            "failed": sh_json.get("failed", []),
            "error_lines": sh_res.data.get("error_lines", []),
        }
    )

    # 7. Headless smoke run (when main_scene is defined or smoke_scene explicitly passed)
    pg_text = (root / "project.godot").read_text("utf-8", errors="replace")
    ms_match = MAIN_SCENE_RE.search(pg_text)
    target_scene = smoke_scene or (ms_match.group(1) if ms_match else None)
    if target_scene:
        sm = hl.run_command(root, "quit_after_frames", {"frames": smoke_frames, "scene": target_scene})
        if log_dir:
            (log_dir / "smoke_run.log").write_text(sm.stdout + "\n" + sm.stderr, "utf-8")
        errs = extract_godot_errors(sm.stdout, sm.stderr)
        record(
            {
                "stage": "smoke_run",
                "status": "passed" if (sm.exit_code == 0 and not errs) else "failed",
                "ok": sm.exit_code == 0 and not errs,
                "scene": target_scene,
                "frames": smoke_frames,
                "elapsed_ms": sm.elapsed_ms,
                "exit_code": sm.exit_code,
                "error_lines": errs,
            }
        )
    else:
        record({"stage": "smoke_run", "status": "skipped", "ok": True, "reason": "no run/main_scene configured"})

    # 8. SceneTree test scripts
    discovered_tests: list[str] = []
    if test_scripts:
        discovered_tests = list(test_scripts)
    elif run_tests and (root / "tests").is_dir():
        discovered_tests = [
            "res://" + str(p.relative_to(root).as_posix())
            for p in sorted((root / "tests").glob("test_*.gd"))
        ]
    if discovered_tests:
        for tscript in discovered_tests:
            tr = hl.run_script(root, tscript, headless=True)
            if log_dir:
                slug = Path(tscript).stem
                (log_dir / f"{slug}.log").write_text(tr.stdout + "\n" + tr.stderr, "utf-8")
            record(
                {
                    "stage": f"test:{Path(tscript).name}",
                    "status": "passed" if tr.ok else "failed",
                    "ok": tr.ok,
                    "script": tscript,
                    "elapsed_ms": tr.elapsed_ms,
                    "exit_code": tr.exit_code,
                    "error_lines": tr.data.get("error_lines", []),
                }
            )
    else:
        record({"stage": "tests", "status": "skipped", "ok": True, "reason": "no tests/test_*.gd found"})

    # 9. Optional visual capture
    if capture_script:
        out_png = capture_out or (root / "exports" / "verify_capture.png")
        cap = hl.capture_screenshot(root, out_png, script_res=capture_script)
        record(
            {
                "stage": "visual_capture",
                "status": "passed" if cap.ok else "failed",
                "ok": cap.ok,
                "script": capture_script,
                "output": str(out_png),
                "elapsed_ms": cap.elapsed_ms,
                "error_lines": cap.data.get("error_lines", []),
            }
        )

    return {
        "ok": all_ok,
        "project_dir": str(root),
        "fingerprint": static_rep["fingerprint"],
        "elapsed_ms": round((time.perf_counter() - t_all) * 1000.0, 2),
        "stages": stages,
    }
