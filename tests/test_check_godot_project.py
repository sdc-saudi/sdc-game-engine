"""Unit tests for deterministic Godot 4.3-4.8 RC2 static project validator."""

from __future__ import annotations

from pathlib import Path

from sdc_engine.godot.check_project import check_godot_project


def _write_clean_project(root: Path, *, minor: str = "4.7") -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.godot").write_text(
        "config_version=5\n\n"
        "[application]\n"
        'config/name="CleanTest"\n'
        f'config/features=PackedStringArray("{minor}", "Forward Plus")\n\n'
        "[physics]\n"
        '3d/physics_engine="Jolt Physics"\n',
        encoding="utf-8",
    )
    (root / "scripts").mkdir(exist_ok=True)
    (root / "scripts" / "hero.gd").write_text(
        "class_name Hero\n"
        "extends Node3D\n"
        "## Valid doc comment.\n\n"
        "var note: String = \"\"\"\n"
        "multi-line assigned string is allowed\n"
        "\"\"\"\n\n"
        "func ping() -> int:\n"
        "\treturn 1\n",
        encoding="utf-8",
    )
    (root / "scripts" / "hero.gd.uid").write_text("uid://hero123456\n", encoding="utf-8")
    (root / "main.tscn").write_text(
        '[gd_scene format=3 uid="uid://main123456"]\n\n'
        '[ext_resource type="Script" uid="uid://hero123456" path="res://scripts/hero.gd" id="1_a"]\n\n'
        '[node name="Main" type="Node3D" unique_id=1001]\n'
        'script = ExtResource("1_a")\n',
        encoding="utf-8",
    )


def test_clean_project_passes(tmp_path: Path) -> None:
    _write_clean_project(tmp_path)
    rep = check_godot_project(tmp_path, require_uids=True)
    assert rep["ok"] is True
    assert rep["error_count"] == 0
    assert rep["fingerprint"]["godot_minor"] == [4, 7]
    assert rep["fingerprint"]["physics_3d"] == "Jolt Physics"


def test_catches_broken_uid_missing_res_load_steps_and_dup_id(tmp_path: Path) -> None:
    _write_clean_project(tmp_path)
    (tmp_path / "bad.tscn").write_text(
        '[gd_scene load_steps=2 format=3 uid="uid://badscene01"]\n\n'
        '[ext_resource type="Script" uid="uid://doesnotexist" path="res://missing.gd" id="1_x"]\n\n'
        '[node name="Root" type="Node3D" unique_id=42]\n'
        '[node name="Child" type="Node3D" parent="." unique_id=42]\n'
        'material = SubResource("missing_sub")\n',
        encoding="utf-8",
    )
    rep = check_godot_project(tmp_path)
    codes = {i["code"] for i in rep["issues"] if i["severity"] == "error"}
    assert rep["ok"] is False
    assert "LEGACY_LOAD_STEPS" in codes
    assert "MISSING_RES_PATH" in codes
    assert "BROKEN_UID" in codes
    assert "DUP_UNIQUE_ID" in codes
    assert "DANGLING_SUB_REF" in codes


def test_catches_godot_48_string_comments_and_self_inner_inherit(tmp_path: Path) -> None:
    _write_clean_project(tmp_path)
    (tmp_path / "scripts" / "bad48.gd").write_text(
        "extends Inner\n"
        '"standalone comment forbidden in 4.8"\n'
        "class Inner extends Node:\n"
        "\t\"\"\"triple standalone comment\"\"\"\n"
        "\tfunc f() -> void:\n"
        "\t\tpass\n",
        encoding="utf-8",
    )
    rep = check_godot_project(tmp_path)
    codes = {i["code"] for i in rep["issues"] if i["severity"] == "error"}
    assert "GD48_STANDALONE_STRING" in codes
    assert "GD48_SELF_INNER_INHERIT" in codes


def test_csharp_tfm_version_gate_47_vs_48_and_web_block(tmp_path: Path) -> None:
    p47 = tmp_path / "p47"
    _write_clean_project(p47, minor="4.7")
    (p47 / "Game.csproj").write_text(
        "<Project><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>\n",
        encoding="utf-8",
    )
    assert check_godot_project(p47)["ok"] is True

    # Adding a Web export preset hard-blocks C#!
    (p47 / "export_presets.cfg").write_text(
        '[preset.0]\nname="Web"\nplatform="Web"\n\n'
        "[preset.0.options]\nvariant/thread_support=true\n"
        'custom/api_key="leaked_secret_value"\n',
        encoding="utf-8",
    )
    rep_web = check_godot_project(p47)
    codes_web = {i["code"] for i in rep_web["issues"]}
    assert "CSHARP_WEB_UNSUPPORTED" in codes_web
    assert "WEB_THREADS_COOP_COEP" in codes_web
    assert "PLAINTEXT_EXPORT_SECRET" in codes_web

    # Same net8.0 fails on Godot 4.8 (requires net10.0+)
    p48 = tmp_path / "p48"
    _write_clean_project(p48, minor="4.8")
    (p48 / "Game.csproj").write_text(
        "<Project><PropertyGroup><TargetFramework>net8.0</TargetFramework></PropertyGroup></Project>\n",
        encoding="utf-8",
    )
    codes_48 = {i["code"] for i in check_godot_project(p48)["issues"] if i["severity"] == "error"}
    assert "CSHARP_TFM_TOO_OLD" in codes_48

    (p48 / "Game.csproj").write_text(
        "<Project><PropertyGroup><TargetFramework>net10.0</TargetFramework></PropertyGroup></Project>\n",
        encoding="utf-8",
    )
    assert check_godot_project(p48)["ok"] is True


def test_info_advisories_detect_real_issues_without_blocking(tmp_path: Path) -> None:
    """Option A advisories emit `severity='info'` / `advisory_count` without touching `ok` or `warning_count`."""
    (tmp_path / "project.godot").write_text(
        "config_version=5\n\n"
        "[application]\n"
        'config/name="AdvTest"\n'
        'run/main_scene="res://main.tscn"\n'
        'config/features=PackedStringArray("4.7", "Forward Plus")\n\n'
        "[display]\n"
        "window/size/viewport_width=1280\n"
        "window/size/viewport_height=720\n",
        encoding="utf-8",
    )
    (tmp_path / "export_presets.cfg").write_text(
        '[preset.0]\nname="Web"\nplatform="Web"\n\n'
        "[preset.0.options]\nvariant/thread_support=false\n",
        encoding="utf-8",
    )
    # 3D main scene with camera & no env/light + outward-clipped HUD labels
    (tmp_path / "main.tscn").write_text(
        "[gd_scene format=3]\n\n"
        '[node name="Main" type="Node3D" unique_id=1]\n\n'
        '[node name="Cam" type="Camera3D" parent="." unique_id=2]\n\n'
        '[node name="HUD" type="CanvasLayer" parent="." unique_id=3]\n\n'
        '[node name="ClipRight" type="Label" parent="HUD" unique_id=4]\n'
        "anchor_left = 1.0\n"
        "anchor_right = 1.0\n"
        "offset_left = -100.0\n"
        "offset_right = 42.0\n\n"
        '[node name="OffscreenUnanchored" type="PanelContainer" parent="HUD" unique_id=5]\n'
        "offset_left = 1120.0\n"
        "offset_right = 1380.0\n\n"
        '[node name="CleanCorner" type="MarginContainer" parent="HUD" unique_id=6]\n'
        "anchor_left = 1.0\n"
        "anchor_right = 1.0\n"
        "offset_left = -220.0\n"
        "offset_right = -16.0\n\n"
        '[node name="InsideContainer" type="Label" parent="HUD/CleanCorner" unique_id=7]\n'
        "offset_right = 2000.0\n\n"
        '[node name="VignetteBleed" type="ColorRect" parent="HUD" unique_id=8]\n'
        "anchor_right = 1.0\n"
        "anchor_bottom = 1.0\n"
        "offset_right = 20.0\n\n"
        '[node name="Scroll" type="ScrollContainer" parent="HUD" unique_id=9]\n'
        "anchor_right = 0.5\n\n"
        '[node name="TallLabel" type="Label" parent="HUD/Scroll" unique_id=10]\n'
        "anchor_bottom = 1.0\n"
        "offset_bottom = 500.0\n",
        encoding="utf-8",
    )

    rep = check_godot_project(tmp_path)
    assert rep["ok"] is True
    assert rep["error_count"] == 0
    assert rep["warning_count"] == 0
    assert rep["advisory_count"] == 4  # 2 UI_OUTWARD_CLIP + WEB_MISSING_STRETCH_MODE + MAIN_3D_NO_LIGHT_OR_ENV
    info_issues = [i for i in rep["issues"] if i["severity"] == "info"]
    assert len(info_issues) == 4
    codes = [i["code"] for i in info_issues]
    assert codes.count("UI_OUTWARD_CLIP") == 2
    assert "WEB_MISSING_STRETCH_MODE" in codes
    assert "MAIN_3D_NO_LIGHT_OR_ENV" in codes
    clip_msgs = " ".join(i["message"] for i in info_issues if i["code"] == "UI_OUTWARD_CLIP")
    assert "ClipRight" in clip_msgs
    assert "OffscreenUnanchored" in clip_msgs
    assert "VignetteBleed" not in clip_msgs
    assert "InsideContainer" not in clip_msgs
    assert "TallLabel" not in clip_msgs


def test_main_3d_advisory_skips_procedural_light_and_subscenes(tmp_path: Path) -> None:
    """Procedural scripts referencing WorldEnvironment/Light3D or instanced subscenes stay silent."""
    # Case 1: Procedural lighting in attached script
    p1 = tmp_path / "proc"
    p1.mkdir()
    (p1 / "project.godot").write_text(
        "config_version=5\n\n[application]\n"
        'config/name="Proc"\nrun/main_scene="res://main.tscn"\n'
        'config/features=PackedStringArray("4.7", "Forward Plus")\n',
        encoding="utf-8",
    )
    (p1 / "main.gd").write_text(
        "extends Node3D\nfunc _ready() -> void:\n\tadd_child(DirectionalLight3D.new())\n",
        encoding="utf-8",
    )
    (p1 / "main.tscn").write_text(
        "[gd_scene format=3]\n\n"
        '[ext_resource type="Script" path="res://main.gd" id="1"]\n\n'
        '[node name="Main" type="Node3D" unique_id=1]\n'
        'script = ExtResource("1")\n\n'
        '[node name="Cam" type="Camera3D" parent="." unique_id=2]\n',
        encoding="utf-8",
    )
    rep1 = check_godot_project(p1)
    assert rep1["ok"] is True and rep1["advisory_count"] == 0, rep1["issues"]

    # Case 2: Main scene instances a child sub-scene (lighting may live there)
    p2 = tmp_path / "sub"
    p2.mkdir()
    (p2 / "project.godot").write_text(
        "config_version=5\n\n[application]\n"
        'config/name="Sub"\nrun/main_scene="res://main.tscn"\n'
        'config/features=PackedStringArray("4.7", "Forward Plus")\n',
        encoding="utf-8",
    )
    (p2 / "rig.tscn").write_text(
        '[gd_scene format=3]\n\n[node name="Rig" type="Node3D" unique_id=1]\n',
        encoding="utf-8",
    )
    (p2 / "main.tscn").write_text(
        "[gd_scene format=3]\n\n"
        '[ext_resource type="PackedScene" path="res://rig.tscn" id="1"]\n\n'
        '[node name="Main" type="Node3D" unique_id=1]\n\n'
        '[node name="Cam" type="Camera3D" parent="." unique_id=2]\n\n'
        '[node name="Rig" parent="." unique_id=3 instance=ExtResource("1")]\n',
        encoding="utf-8",
    )
    rep2 = check_godot_project(p2)
    assert rep2["ok"] is True and rep2["advisory_count"] == 0, rep2["issues"]
