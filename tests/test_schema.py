"""Unit tests for `anymachine.sdc/v1` manifest schema validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from sdc_engine.schema import AssetManifest

ROOT = Path(__file__).resolve().parent.parent


def test_load_hero_turret_manifest() -> None:
    m = AssetManifest.load(ROOT / "assets" / "hero_turret" / "manifest.json")
    assert m.asset == "hero_turret"
    assert m.splice_mode == "skeleton"
    assert [lk.name for lk in m.topological_links()] == [
        "base",
        "turret",
        "arm",
        "barrel",
        "pist_cyl_l",
        "pist_cyl_r",
        "pist_rod_l",
        "pist_rod_r",
    ]
    extras = m.to_godot_extras()
    assert extras["schema"] == "anymachine.sdc/v1"
    assert set(extras["params"].keys()) == {"yaw", "pitch", "recoil"}
    assert extras["params"]["yaw"]["bone"] == "turret"
    assert extras["params"]["yaw"]["bones"] == ["turret"]
    assert extras["params"]["pitch"]["bone"] == "arm"
    assert extras["params"]["pitch"]["bones"] == [
        "arm",
        "pist_cyl_l",
        "pist_rod_l",
        "pist_cyl_r",
        "pist_rod_r",
    ]
    assert extras["params"]["recoil"]["bone"] == "barrel"
    assert extras["params"]["recoil"]["bones"] == ["barrel"]


def test_rejects_hyphenated_identifiers() -> None:
    bad = {
        "schema": "anymachine.sdc/v1",
        "asset": "my-turret",
        "kind": "static",
        "root_link": "base",
    }
    with pytest.raises(ValueError, match="no hyphens"):
        AssetManifest.from_dict(bad)


def test_rejects_cyclic_links() -> None:
    bad = {
        "schema": "anymachine.sdc/v1",
        "asset": "cyclic",
        "kind": "articulated",
        "root_link": "root",
        "links": [
            {"name": "root", "parent": None},
            {"name": "a", "parent": "b"},
            {"name": "b", "parent": "a"},
        ],
    }
    with pytest.raises(ValueError, match="Cycle detected"):
        AssetManifest.from_dict(bad)


def test_rejects_non_linear_param_interpolation() -> None:
    bad = {
        "schema": "anymachine.sdc/v1",
        "asset": "bad_interp",
        "kind": "articulated",
        "root_link": "base",
        "links": [{"name": "base", "parent": None}, {"name": "arm", "parent": "base"}],
        "joints": {
            "j": {
                "parent": "base",
                "child": "arm",
                "type": "hinge",
                "anchor_zup": [0, 0, 0],
                "axis_zup": [0, 0, 1],
                "range": [0, 90],
            }
        },
        "params": {
            "open": {"joint": "j", "from": 0, "to": 90, "interpolation": "CUBICSPLINE"}
        },
    }
    with pytest.raises(ValueError, match="LINEAR"):
        AssetManifest.from_dict(bad)
