"""Unit & live tests for SHA-256 DAG planner, caching, failure preservation, and rollback."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from sdc_engine.config import ToolchainConfig
from sdc_engine.planner import (
    AssetPlanner,
    BuildRequest,
    BuildStageError,
    RevisionConflictError,
    resolve_stage_order,
)


def test_resolve_stage_order_fast_hero_and_static() -> None:
    assert resolve_stage_order(("godot_glb", "preview"), tier="fast", kind="articulated") == [
        "cad",
        "visual",
        "motion",
        "godot_glb",
        "preview",
    ]
    assert resolve_stage_order(("godot_glb", "preview"), tier="hero", kind="articulated") == [
        "cad",
        "visual",
        "hero_bake",
        "motion",
        "godot_glb",
        "preview",
    ]
    assert resolve_stage_order(("godot_glb",), tier="fast", kind="static") == [
        "cad",
        "visual",
        "godot_glb",
    ]
    assert resolve_stage_order(("cad",), tier="hero", kind="articulated") == ["cad"]
    with pytest.raises(ValueError, match="Unknown goal"):
        resolve_stage_order(("nonexistent",), tier="fast", kind="static")


def test_planner_cache_corrupt_invalidation_and_rollback(tmp_path: Path) -> None:
    tc = ToolchainConfig.discover()
    if not (tc.sculta and tc.hullyeah and tc.bonedry and tc.jolteon):
        pytest.skip("Local pure-Rust toolchain binaries not built")

    planner = AssetPlanner(tc, artifacts_dir=tmp_path / "artifacts")

    # 1. Dry-run plan_only writes nothing.
    plan = planner.build(
        BuildRequest(asset="hero_turret", bake_res=128, preview_res="128x128", plan_only=True)
    )
    assert plan["plan_only"] is True
    assert [s["action"] for s in plan["stages"]] == ["run"] * 5
    assert not (tmp_path / "artifacts" / "hero_turret" / "r1").exists()

    # 2. Cold build commits r1.
    r1 = planner.build(
        BuildRequest(asset="hero_turret", bake_res=128, preview_res="128x128")
    )
    assert r1["revision"] == 1
    assert r1["reused_revision"] is False
    assert r1["ran_stages"] == ["cad", "visual", "motion", "godot_glb", "preview"]
    assert r1["cached_stages"] == []
    assert planner.resolve_current_dir("hero_turret") == Path(r1["revision_dir"]).resolve()
    cjson = json.loads(
        (tmp_path / "artifacts" / "hero_turret" / "current.json").read_text(encoding="utf-8")
    )
    assert cjson["revision"] == 1 and cjson["dir"] == "r1"
    if cjson["pointer_mode"] == "symlink":
        assert (tmp_path / "artifacts" / "hero_turret" / "current").resolve() == Path(r1["revision_dir"])

    # 3. Identical second build hits 100% SHA-256 cache & reuses r1.
    r1_again = planner.build(
        BuildRequest(asset="hero_turret", bake_res=128, preview_res="128x128")
    )
    assert r1_again["revision"] == 1
    assert r1_again["reused_revision"] is True
    assert r1_again["ran_stages"] == []
    assert r1_again["cached_stages"] == ["cad", "visual", "motion", "godot_glb", "preview"]

    # 4. Downstream-only parameter change commits r2 running ONLY `preview`.
    r2 = planner.build(
        BuildRequest(
            asset="hero_turret",
            bake_res=128,
            preview_res="128x128",
            preview_sheet="turn6",
        )
    )
    assert r2["revision"] == 2
    assert r2["ran_stages"] == ["preview"]
    assert r2["cached_stages"] == ["cad", "visual", "motion", "godot_glb"]

    # 5. Corrupting a cached file auto-invalidates that stage's SHA-256 cache entry.
    prev_key = r2["stages"]["preview"]["cache_key"][:24]
    cached_png = (
        tmp_path
        / "artifacts"
        / "hero_turret"
        / "cache"
        / "preview"
        / prev_key
        / "files"
        / "04_jolteon_preview.png"
    )
    data = bytearray(cached_png.read_bytes())
    data[0] ^= 0xFF
    cached_png.write_bytes(bytes(data))
    r3 = planner.build(
        BuildRequest(
            asset="hero_turret",
            bake_res=128,
            preview_res="128x128",
            preview_sheet="turn6",
        )
    )
    assert r3["revision"] == 3
    assert r3["ran_stages"] == ["preview"]

    # 6. Optimistic revision lock conflict fails cleanly.
    with pytest.raises(RevisionConflictError):
        planner.build(BuildRequest(asset="hero_turret", goals=("cad",), expected_revision=1))

    # 7. Broken edit override fails at `cad`, preserves active r3 & writes failed/error.json.
    with pytest.raises(BuildStageError) as exc_info:
        planner.build(
            BuildRequest(
                asset="hero_turret",
                goals=("cad",),
                geometry_override="bad = @@@ invalid",
            )
        )
    assert exc_info.value.stage == "cad"
    assert exc_info.value.active_revision == 3
    err_json = json.loads((exc_info.value.failed_dir / "error.json").read_text("utf-8"))
    assert err_json["active_revision_preserved"] == 3
    assert planner.inspect("hero_turret")["current_revision"] == 3

    # 8. Rollback r3 -> r1 updates state.json & current symlink.
    rb = planner.rollback("hero_turret", to_revision=1)
    assert rb["from_revision"] == 3
    assert rb["current_revision"] == 1
    assert planner.resolve_current_dir("hero_turret") == (
        tmp_path / "artifacts" / "hero_turret" / "r1"
    ).resolve()
    if rb.get("pointer_mode") == "symlink":
        assert (tmp_path / "artifacts" / "hero_turret" / "current").resolve().name == "r1"

    # 9. Clean dry-run vs apply soft-moves to _trash keeping active r1 intact.
    dry = planner.clean("hero_turret", keep_revisions=1, apply=False)
    assert dry["dry_run"] is True
    assert len(dry["candidates"]) >= 1
    applied = planner.clean("hero_turret", keep_revisions=1, apply=True)
    assert applied["dry_run"] is False
    assert (tmp_path / "artifacts" / "hero_turret" / "r1" / "receipt.json").is_file()
    assert (tmp_path / "artifacts" / "_trash").is_dir()
