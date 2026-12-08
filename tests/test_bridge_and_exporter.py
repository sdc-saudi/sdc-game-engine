"""Unit & live tests for dual-mode GodotBridge, verify_runner, and WebGL2 exporter."""

from __future__ import annotations

from pathlib import Path

import pytest

from sdc_engine.config import ToolchainConfig
from sdc_engine.godot import (
    BridgeResult,
    BridgeUnavailableError,
    FileGuardError,
    GdCliBridge,
    HeadlessBridge,
    NpMcpBridge,
    export_godot_project,
    select_bridge,
    verify_godot_project,
)
from sdc_engine.godot.bridge_headless import extract_godot_errors
from sdc_engine.godot.exporter import inspect_web_wasm


def test_file_guard_blocks_raw_scene_writes_when_editor_connected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    br = GdCliBridge(Path("/fake/gd"), Path("/fake/godot"))
    monkeypatch.setattr(br, "is_editor_connected", lambda _p: True)

    with pytest.raises(FileGuardError, match="File-guard blocked"):
        br.assert_safe_for_disk_write(tmp_path, tmp_path / "main.tscn")
    with pytest.raises(FileGuardError):
        br.assert_safe_for_disk_write(tmp_path, tmp_path / "project.godot")
    # Non-protected media/docs remain allowed.
    br.assert_safe_for_disk_write(tmp_path, tmp_path / "preview.png")

    monkeypatch.setattr(br, "is_editor_connected", lambda _p: False)
    br.assert_safe_for_disk_write(tmp_path, tmp_path / "main.tscn")


def test_np_mcp_reserved_slot_and_gdcli_batch_args(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    np_br = NpMcpBridge()
    assert np_br.mode == "np_mcp"
    assert np_br.health(tmp_path).ok is False
    with pytest.raises(BridgeUnavailableError, match="reserved adapter slot"):
        np_br.import_assets(tmp_path)

    captured: list[list[str]] = []
    gd = GdCliBridge(Path("/fake/gd"), Path("/fake/godot"))

    def fake_run(action, project_dir, sub_args, **kwargs):
        captured.append(sub_args)
        return BridgeResult(mode="gdcli", action=action, ok=True, exit_code=0, elapsed_ms=1.0)

    monkeypatch.setattr(gd, "_run", fake_run)
    gd.run_batch(tmp_path, [{"command": "node_create", "args": {"type": "Node3D"}}], rollback_on_error=True)
    assert captured[0][0:2] == ["command", "batch"]
    assert '"atomic":true' in captured[0][3]
    gd.game_input(tmp_path, {"action": "fire", "hold": 0.1})
    assert captured[1][0:2] == ["command", "game_input"]

    # Verify protocol-1 `gd 0.4.2` JSON envelope parsing (`success` + `data.editors`).
    no_ed = BridgeResult(
        mode="gdcli",
        action="status",
        ok=False,
        exit_code=0,
        elapsed_ms=1.0,
        data={"response": {"success": False, "data": None, "errors": [{"code": "NO_EDITOR"}]}},
    )
    assert gd._status_has_editor(no_ed, tmp_path) is False
    has_ed = BridgeResult(
        mode="gdcli",
        action="status",
        ok=True,
        exit_code=0,
        elapsed_ms=1.0,
        data={"response": {"success": True, "data": {"editors": [{"project": str(tmp_path)}]}}},
    )
    assert gd._status_has_editor(has_ed, tmp_path) is True
    other_ed = BridgeResult(
        mode="gdcli",
        action="status",
        ok=True,
        exit_code=0,
        elapsed_ms=1.0,
        data={"response": {"success": True, "data": {"editors": [{"project": "/tmp/other_proj"}]}}},
    )
    assert gd._status_has_editor(other_ed, tmp_path) is False


def test_extract_godot_errors_catches_silent_zero_exit_logs() -> None:
    out = "Godot Engine v4.7.2\n  SCRIPT ERROR: Invalid get index 'foo'\nNormal line\n"
    err = "SHADER ERROR: Unknown identifier 'bar'\nERROR: Condition failed\n"
    found = extract_godot_errors(out, err)
    assert len(found) == 3


def test_exporter_blocks_csharp_web_and_checks_wasm_size(tmp_path: Path) -> None:
    (tmp_path / "project.godot").write_text('config_version=5\n', encoding="utf-8")
    (tmp_path / "export_presets.cfg").write_text(
        '[preset.0]\nname="Web"\nplatform="Web"\n\n[preset.0.options]\nvariant/thread_support=false\n',
        encoding="utf-8",
    )
    (tmp_path / "Player.cs").write_text("public class Player {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no official C# Web export|does not support official C# Web"):
        export_godot_project(tmp_path, "Web", tmp_path / "dist" / "index.html", mode="release")

    # wasm size gate (42 MB ceiling + gzipped size logged)
    wdir = tmp_path / "web_out"
    wdir.mkdir()
    (wdir / "index.wasm").write_bytes(b"\x00asm" + b"\x00" * (1024 * 1024))  # 1 MiB compressible
    ok_rep = inspect_web_wasm(wdir, max_uncompressed_mb=42.0)
    assert ok_rep["ok"] is True
    assert ok_rep["uncompressed_mb"] == pytest.approx(1.0, abs=0.01)
    assert ok_rep["gzipped_mb"] < 0.05

    fail_rep = inspect_web_wasm(wdir, max_uncompressed_mb=0.5)
    assert fail_rep["ok"] is False
    assert "exceeds" in str(fail_rep["error"])


def test_live_gdcli_health_and_headless_verify_with_shaders(tmp_path: Path) -> None:
    tc = ToolchainConfig.discover()
    if tc.gdcli is not None:
        gd = GdCliBridge(tc.gdcli, tc.godot)
        h = gd.health(tmp_path)
        assert h.ok is True
        assert "gd 0.4.2" in str(h.data.get("version"))

    if tc.godot is None:
        pytest.skip("godot binary not installed")

    assert isinstance(select_bridge(tc, tmp_path, prefer="auto"), HeadlessBridge)

    # Create a clean Godot 4.7 project with a valid script + valid shader.
    (tmp_path / "project.godot").write_text(
        "config_version=5\n\n"
        "[application]\n"
        'config/name="M4VerifyFixture"\n'
        'config/features=PackedStringArray("4.7", "Forward Plus")\n'
        'run/main_scene="res://main.tscn"\n\n'
        "[physics]\n"
        '3d/physics_engine="Jolt Physics"\n',
        encoding="utf-8",
    )
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "ping.gd").write_text(
        "extends Node3D\n\n\nfunc value() -> int:\n\treturn 42\n",
        encoding="utf-8",
    )
    (tmp_path / "shaders").mkdir()
    (tmp_path / "shaders" / "ok.gdshader").write_text(
        "shader_type spatial;\n"
        "uniform vec3 tint : source_color = vec3(1.0);\n"
        "void fragment() {\n"
        "\tALBEDO = tint;\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "main.tscn").write_text(
        '[gd_scene format=3]\n\n[node name="Main" type="Node3D" unique_id=101]\n',
        encoding="utf-8",
    )

    rep = verify_godot_project(tmp_path, cfg=tc)
    assert rep["ok"] is True, f"verify failed: {rep}"
    by_stage = {s["stage"]: s for s in rep["stages"]}
    assert by_stage["compile_scripts"]["scripts_checked"] == 1
    assert by_stage["compile_shaders"]["shaders_checked"] == 1
    assert by_stage["dotnet_build"]["status"] == "skipped"
    assert by_stage["smoke_run"]["status"] == "passed"

    # Inject a broken shader and confirm lazy headless shader check catches it!
    (tmp_path / "shaders" / "broken.gdshader").write_text(
        "shader_type spatial;\nvoid fragment() { ALBEDO = unknown_symbol_xyz; }\n",
        encoding="utf-8",
    )
    bad_rep = verify_godot_project(tmp_path, cfg=tc, skip_import=True, skip_gdlint=True)
    bad_stages = {s["stage"]: s for s in bad_rep["stages"]}
    assert bad_stages["compile_shaders"]["ok"] is False
