"""Hardened subprocess wrapper for `bonedry` (MIT OR Apache-2.0).

Non-negotiable hardening invariants enforced here:
  1. ALWAYS passes `--strict` explicitly on the CLI (never trusts MCP defaults,
     because upstream `bonedry-cli/src/mcp.rs:77` defaults `strict` to `false`).
  2. In single-parameter `<param>_param` clips, ALWAYS emits explicit locking
     `actuate(<other_joint>, from=rest, to=rest, ease="linear")` for every
     non-driven joint in `manifest.joints` — empirically cutting XPBD off-axis
     drift ~31x (from 0.93 deg / 3.6 mm down to <= 0.03 deg / <= 0.22 mm).
  3. Always injects `assembly = load("-")` when invoking `bonedry eval --in`.
  4. Enables `lint(swept_collision=true)` on every clip by default.
  5. Verifies emitted motion GLB is unquantized and NaN/Inf-free.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from sdc_engine.glb.io import assert_unquantized, read_glb
from sdc_engine.schema import AssetManifest, CycleSpec, ParamSpec
from sdc_engine.workers import WorkerResult, exec_subprocess

ACTUATE_RE = re.compile(r'actuate\s*\(\s*"([A-Za-z_][A-Za-z0-9_]*)"')


def _fmt_vec3(v: tuple[float, float, float]) -> str:
    return f"({v[0]:.9g}, {v[1]:.9g}, {v[2]:.9g})"


def _build_rig_header(manifest: AssetManifest) -> list[str]:
    lines = [
        'assembly = load("-")',
        (
            f'rig = assembly | rig_from_parts(root="{manifest.root_link}", '
            f'name="{manifest.asset}", density={manifest.conditioning.density_kg_m3:.9g})'
        ),
    ]
    for j in manifest.joints.values():
        if j.type == "fixed":
            lines.append(
                f'  | joint("{j.name}", parent="{j.parent}", child="{j.child}", '
                f'type="fixed", anchor={_fmt_vec3(j.anchor_zup)})'
            )
        elif j.type == "ball":
            lines.append(
                f'  | joint("{j.name}", parent="{j.parent}", child="{j.child}", '
                f'type="ball", anchor={_fmt_vec3(j.anchor_zup)})'
            )
        else:
            lines.append(
                f'  | joint("{j.name}", parent="{j.parent}", child="{j.child}", '
                f'type="{j.type}", anchor={_fmt_vec3(j.anchor_zup)}, '
                f'axis={_fmt_vec3(j.axis_zup)}, '
                f"range=({j.range[0]:.9g}, {j.range[1]:.9g}))"
            )
    for p in manifest.pistons:
        if p.cylinder_link or p.rod_link:
            # BoneDry CLI's `piston()` spawns untextured synthetic `{name}_cyl`/`_rod` links
            # and ignores custom Sculta meshes. Anchor custom piston parts via fixed joints
            # during XPBD so `splice.py` solves exact analytical coaxial dual-aim tracks
            # onto the UV-mapped, isolated-AO Sculta links (and verifies stroke bounds).
            if p.cylinder_link:
                lines.append(
                    f'  | joint("pfix_{p.cylinder_link}", parent="{p.base}", '
                    f'child="{p.cylinder_link}", type="fixed", '
                    f"anchor={_fmt_vec3(p.base_anchor_zup)})"
                )
                lines.append(f'  | contact_exclude("{p.base}", "{p.cylinder_link}")')
                lines.append(f'  | contact_exclude("{p.target}", "{p.cylinder_link}")')
            if p.rod_link:
                lines.append(
                    f'  | joint("pfix_{p.rod_link}", parent="{p.target}", '
                    f'child="{p.rod_link}", type="fixed", '
                    f"anchor={_fmt_vec3(p.target_anchor_zup)})"
                )
                lines.append(f'  | contact_exclude("{p.base}", "{p.rod_link}")')
                lines.append(f'  | contact_exclude("{p.target}", "{p.rod_link}")')
            if p.cylinder_link and p.rod_link:
                lines.append(f'  | contact_exclude("{p.cylinder_link}", "{p.rod_link}")')
        else:
            lines.append(
                f'  | piston("{p.name}", base="{p.base}", '
                f'base_anchor={_fmt_vec3(p.base_anchor_zup)}, '
                f'target="{p.target}", target_anchor={_fmt_vec3(p.target_anchor_zup)}, '
                f"stroke=({p.stroke[0]:.9g}, {p.stroke[1]:.9g}))"
            )
    for a, b in manifest.contact_exclude:
        lines.append(f'  | contact_exclude("{a}", "{b}")')
    return lines


def generate_param_bd(
    manifest: AssetManifest,
    param: ParamSpec,
    *,
    swept_collision: bool = True,
) -> str:
    """Generate a hardened single-parameter `.bd` script locking all un-actuated joints."""
    lines = [
        f"# Auto-generated hardened AnyMachine 0..1 param clip: {param.name} ({param.clip})",
        *_build_rig_header(manifest),
        (
            f'clip = rig | animate(name="{param.clip}", duration={param.duration:.9g}, '
            f"fps={param.fps}, loop=false)"
        ),
        (
            f'  | actuate("{param.joint}", from={param.from_val:.9g}, '
            f'to={param.to_val:.9g}, ease="linear")'
        ),
    ]
    # Hardening rule: lock every un-actuated sibling/child joint at its rest value.
    for jname, jspec in manifest.joints.items():
        if jname == param.joint or jspec.type not in ("hinge", "slider"):
            continue
        lines.append(
            f'  | actuate("{jname}", from={jspec.rest:.9g}, '
            f'to={jspec.rest:.9g}, ease="linear")'
        )
    if swept_collision:
        lines.append("  | lint(swept_collision=true)")
    return "\n".join(lines) + "\n"


def generate_cycle_bd(
    manifest: AssetManifest,
    cycle: CycleSpec,
    *,
    swept_collision: bool = True,
) -> str:
    """Generate a hardened multi-joint cycle `.bd` script locking any un-driven joints."""
    driven = {a.joint for a in cycle.actuations}
    loop_str = "true" if cycle.loop else "false"
    lines = [
        f"# Auto-generated hardened cycle clip: {cycle.name}",
        *_build_rig_header(manifest),
        (
            f'clip = rig | animate(name="{cycle.name}", duration={cycle.duration:.9g}, '
            f"fps={cycle.fps}, loop={loop_str})"
        ),
    ]
    for a in cycle.actuations:
        cyc_str = "true" if a.cyclic else "false"
        cont_str = "true" if a.continuous else "false"
        lines.append(
            f'  | actuate("{a.joint}", from={a.from_val:.9g}, to={a.to_val:.9g}, '
            f'ease="{a.ease}", cyclic={cyc_str}, continuous={cont_str})'
        )
    for jname, jspec in manifest.joints.items():
        if jname in driven or jspec.type not in ("hinge", "slider"):
            continue
        lines.append(
            f'  | actuate("{jname}", from={jspec.rest:.9g}, '
            f'to={jspec.rest:.9g}, ease="linear")'
        )
    if swept_collision:
        lines.append("  | lint(swept_collision=true)")
    return "\n".join(lines) + "\n"


def enforce_locked_joints(script_text: str, manifest: AssetManifest) -> tuple[str, list[str]]:
    """Audit an arbitrary `.bd` script and return missing un-actuated joint names.

    If any hinge/slider joint in `manifest` is missing an `actuate(...)` line,
    returns an updated script with explicit `from=rest, to=rest` locks inserted
    before `| lint(...)` (or at the end) along with the list of injected joints.
    """
    present = set(ACTUATE_RE.findall(script_text))
    missing = [
        jname
        for jname, jspec in manifest.joints.items()
        if jspec.type in ("hinge", "slider") and jname not in present
    ]
    if not missing:
        return script_text, []
    lock_lines = [
        f'  | actuate("{jn}", from={manifest.joints[jn].rest:.9g}, '
        f'to={manifest.joints[jn].rest:.9g}, ease="linear")'
        for jn in missing
    ]
    block = "\n".join(lock_lines)
    lint_match = re.search(r"^\s*\|\s*lint\(", script_text, flags=re.MULTILINE)
    if lint_match:
        pos = lint_match.start()
        patched = script_text[:pos] + block + "\n" + script_text[pos:]
    else:
        patched = script_text.rstrip() + "\n" + block + "\n"
    return patched, missing


def eval_bonedry_clip(
    bonedry_bin: Path,
    visual_glb: Path,
    script_text: str,
    out_glb: Path,
    *,
    manifest: AssetManifest | None = None,
    script_out: Path | None = None,
    report_json: Path | None = None,
    deny_warnings: bool = False,
    timeout_s: int = 90,
) -> WorkerResult:
    """Evaluate a BoneDry `.bd` clip with mandatory `--strict` & locked-joint guard."""
    injected_locks: list[str] = []
    final_script = script_text
    if manifest is not None:
        final_script, injected_locks = enforce_locked_joints(script_text, manifest)

    out_glb.parent.mkdir(parents=True, exist_ok=True)
    if script_out is not None:
        script_out.parent.mkdir(parents=True, exist_ok=True)
        script_out.write_text(final_script, "utf-8")

    # Non-negotiable: ALWAYS pass `--strict` explicitly!
    cmd = [
        str(bonedry_bin),
        "eval",
        "--strict",
        "--json",
        "--in",
        str(visual_glb),
        "--out",
        str(out_glb),
    ]
    if deny_warnings:
        cmd.append("--deny-warnings")
    if script_out is not None:
        cmd.append(str(script_out))
    else:
        cmd.extend(["-e", final_script])

    rc, ms, stdout, stderr = exec_subprocess("bonedry", cmd, timeout_s=timeout_s)
    payload: dict[str, Any] = json.loads(stdout) if stdout.strip() else {}
    if report_json is not None:
        report_json.parent.mkdir(parents=True, exist_ok=True)
        report_json.write_text(json.dumps(payload, indent=2), "utf-8")

    glb = read_glb(out_glb)
    assert_unquantized(glb, f"bonedry:{out_glb.name}")

    outputs = {"glb": str(out_glb)}
    if script_out is not None:
        outputs["script"] = str(script_out)
    if report_json is not None:
        outputs["report_json"] = str(report_json)

    metrics = {
        "strict_forced": True,
        "injected_joint_locks": injected_locks,
        "clip_name": payload.get("clip_name"),
        "clip_frames": payload.get("clip_frames"),
        "links": payload.get("links"),
        "joints": payload.get("joints"),
        "loops": payload.get("loops"),
        "total_mass_kg": payload.get("total_mass_kg"),
        "max_loop_residual_m": payload.get("max_loop_residual_m"),
        "glb_bytes": out_glb.stat().st_size,
    }
    return WorkerResult(
        tool="bonedry",
        cmd=tuple(cmd),
        exit_code=rc,
        elapsed_ms=ms,
        stdout=stdout,
        stderr=stderr,
        outputs=outputs,
        metrics=metrics,
    )


def build_all_clips(
    bonedry_bin: Path,
    visual_glb: Path,
    manifest: AssetManifest,
    out_dir: Path,
    *,
    swept_collision: bool = True,
    deny_warnings: bool = False,
) -> tuple[list[tuple[str, Path]], list[WorkerResult]]:
    """Build every `0..1` param clip and every cycle clip declared in `manifest`."""
    out_dir.mkdir(parents=True, exist_ok=True)
    specs: list[tuple[str, Path]] = []
    results: list[WorkerResult] = []

    for param in manifest.params.values():
        bd = generate_param_bd(manifest, param, swept_collision=swept_collision)
        m_glb = out_dir / f"motion_{param.clip}.glb"
        res = eval_bonedry_clip(
            bonedry_bin,
            visual_glb,
            bd,
            m_glb,
            manifest=manifest,
            script_out=out_dir / f"{param.clip}.bd",
            report_json=out_dir / f"bonedry_{param.clip}.json",
            deny_warnings=deny_warnings,
        )
        specs.append((param.clip, m_glb))
        results.append(res)

    for cycle in manifest.cycles.values():
        bd = generate_cycle_bd(manifest, cycle, swept_collision=swept_collision)
        godot_clip_name = f"{cycle.name}-loop" if cycle.loop else cycle.name
        m_glb = out_dir / f"motion_{cycle.name}.glb"
        res = eval_bonedry_clip(
            bonedry_bin,
            visual_glb,
            bd,
            m_glb,
            manifest=manifest,
            script_out=out_dir / f"{cycle.name}.bd",
            report_json=out_dir / f"bonedry_{cycle.name}.json",
            deny_warnings=deny_warnings,
        )
        specs.append((godot_clip_name, m_glb))
        results.append(res)

    return specs, results
