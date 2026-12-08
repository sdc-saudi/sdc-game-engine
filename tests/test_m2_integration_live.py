"""Live M2 integration check across sculta, hullyeah, bonedry, splice (Mode A & B)."""

from __future__ import annotations

from pathlib import Path

import pytest

from sdc_engine.config import ToolchainConfig
from sdc_engine.glb.splice import splice_asset
from sdc_engine.glb.verify import verify_godot_glb
from sdc_engine.schema import AssetManifest
from sdc_engine.workers.bonedry import build_all_clips
from sdc_engine.workers.hullyeah import condition_hullyeah
from sdc_engine.workers.sculta import eval_sculta


def test_hero_turret_live_mode_a_and_mode_b(tmp_path: Path) -> None:
    tc = ToolchainConfig.discover()
    if not (tc.sculta and tc.hullyeah and tc.bonedry):
        pytest.skip("Local pure-Rust toolchain binaries not built yet")

    asset_dir = tc.root / "assets" / "hero_turret"
    manifest = AssetManifest.load(asset_dir / "manifest.json")

    cad = tmp_path / "cad.glb"
    r_sc = eval_sculta(tc.sculta, asset_dir / "geometry.sculta", cad)
    assert r_sc.metrics["all_watertight"] is True
    assert r_sc.metrics["intersections"] == 0

    vis = tmp_path / "visual.glb"
    r_hy = condition_hullyeah(
        tc.hullyeah,
        cad,
        vis,
        bake_res=256,
        explode_ao=True,
        max_hulls=manifest.conditioning.max_hulls,
    )
    assert r_hy.metrics["uv_overlap"] == 0
    assert r_hy.metrics["quantized"] is False
    ao = r_hy.metrics["ao_summary"]
    assert ao["ao_mode_result"] == "isolated_part"
    assert ao["isolated_mean_ao"] > ao["assembled_mean_ao"]
    assert ao["max_ghost_shadow_removed_u8"] > 100

    motion_specs, bd_res = build_all_clips(tc.bonedry, vis, manifest, tmp_path / "mot")
    assert all(r.metrics["strict_forced"] for r in bd_res)

    out_b = tmp_path / "hero_mode_b.glb"
    rep_b = splice_asset(vis, manifest, motion_specs, out_b, mode="skeleton", keep_ao=True)
    assert rep_b["max_skin_math_err_m"] < 1e-12
    v_b = verify_godot_glb(
        out_b,
        expect_mode="skeleton",
        expect_clips=["yaw_param", "pitch_param", "recoil_param", "patrol-loop"],
    )
    assert v_b["ao_strengths"] == [1.0]
    assert v_b["bug_115869_clean"] is True

    out_a = tmp_path / "hero_mode_a.glb"
    splice_asset(vis, manifest, motion_specs, out_a, mode="flat", keep_ao=True)
    v_a = verify_godot_glb(
        out_a,
        expect_mode="flat",
        expect_clips=["yaw_param", "pitch_param", "recoil_param", "patrol-loop"],
    )
    assert v_a["skins"] == 0
    assert v_a["bug_115869_clean"] is True
