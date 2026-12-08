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
