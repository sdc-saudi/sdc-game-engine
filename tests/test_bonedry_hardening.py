"""Unit tests for BoneDry worker hardening (`--strict` & locked sibling joints)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sdc_engine.glb.io import GlbDocument, write_glb
from sdc_engine.schema import AssetManifest
from sdc_engine.workers import bonedry

ROOT = Path(__file__).resolve().parent.parent


def test_generate_param_bd_locks_all_unactuated_joints() -> None:
    m = AssetManifest.load(ROOT / "assets" / "hero_turret" / "manifest.json")
    script = bonedry.generate_param_bd(m, m.params["yaw"])
    assert 'assembly = load("-")' in script
    assert 'actuate("yaw", from=0, to=120, ease="linear")' in script
    assert 'actuate("pitch", from=0, to=0, ease="linear")' in script
    assert 'actuate("recoil", from=0, to=0, ease="linear")' in script
    assert "lint(swept_collision=true)" in script


def test_enforce_locked_joints_patches_missing_before_lint() -> None:
    m = AssetManifest.load(ROOT / "assets" / "hero_turret" / "manifest.json")
    raw = (
        'assembly = load("-")\n'
        'clip = rig | animate(name="yaw_param", duration=1, fps=24, loop=false)\n'
        '  | actuate("yaw", from=0, to=120, ease="linear")\n'
        "  | lint(swept_collision=true)\n"
    )
    patched, missing = bonedry.enforce_locked_joints(raw, m)
    assert set(missing) == {"pitch", "recoil"}
    assert patched.index('actuate("pitch"') < patched.index("| lint(")
    assert patched.index('actuate("recoil"') < patched.index("| lint(")


def test_eval_bonedry_clip_always_passes_strict_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured_cmd: list[str] = []

    def fake_exec(tool: str, cmd: list[str], **kwargs):
        captured_cmd.extend(cmd)
        out_idx = cmd.index("--out") + 1
        out_p = Path(cmd[out_idx])
        write_glb(out_p, GlbDocument(doc={"asset": {"version": "2.0"}}, binary=bytearray()))
        return 0, 1.5, json.dumps({"clip_name": "yaw_param", "clip_frames": 25}), ""

    monkeypatch.setattr(bonedry, "exec_subprocess", fake_exec)
    vis = tmp_path / "vis.glb"
    vis.write_bytes(b"stub")
    out = tmp_path / "mot.glb"
    res = bonedry.eval_bonedry_clip(Path("/fake/bonedry"), vis, "clip = x", out)
    assert "--strict" in captured_cmd
    assert res.metrics["strict_forced"] is True
