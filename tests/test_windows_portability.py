"""Windows 11 & cross-OS portability tests (incl. symlink-disabled simulations)."""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from sdc_engine import platform_paths as pp
from sdc_engine.config import ToolchainConfig
from sdc_engine.godot.bridge_headless import HeadlessBridge
from sdc_engine.planner import AssetPlanner
from sdc_engine.workers import exec_subprocess


def test_godot_export_templates_dir_across_oses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    assert pp.godot_export_templates_dir("4.7.2.stable") == (
        tmp_path / "Roaming" / "Godot" / "export_templates" / "4.7.2.stable"
    )

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "mac_home"))
    assert pp.godot_export_templates_dir("4.7.2.stable") == (
        tmp_path / "mac_home" / "Library" / "Application Support" / "Godot" / "export_templates" / "4.7.2.stable"
    )

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert pp.godot_export_templates_dir("4.7.2.stable") == (
        tmp_path / "xdg" / "godot" / "export_templates" / "4.7.2.stable"
    )
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    assert pp.godot_export_templates_dir("4.7.2.stable") == (
        tmp_path / "mac_home" / ".local" / "share" / "godot" / "export_templates" / "4.7.2.stable"
    )


def test_target_triple_and_windows_exe_precedence(tmp_path: Path) -> None:
    assert pp.target_triple(system="Linux", machine="x86_64") == "x86_64-unknown-linux-musl"
    assert pp.target_triple(system="Windows", machine="AMD64") == "x86_64-pc-windows-msvc"
    assert pp.target_triple(system="Darwin", machine="arm64") == "aarch64-apple-darwin"

    bdir = tmp_path / "bin"
    bdir.mkdir()
    (bdir / "sculta").write_text("#!/bin/sh\n", encoding="utf-8")
    (bdir / "sculta.exe").write_bytes(b"MZstub")
    (bdir / "gd.cmd").write_text("@echo off\r\n", encoding="utf-8")

    found_sc, src_sc = pp.find_executable("sculta", [("user", bdir)], windows=True)
    assert found_sc == bdir / "sculta.exe"
    assert src_sc == "user"

    found_gd, src_gd = pp.find_executable("gd", [("user", bdir)], windows=True)
    assert found_gd == bdir / "gd.cmd"
    assert src_gd == "user"


def test_sdc_home_defaults_to_dot_sdc_and_honors_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SDC_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    assert pp.sdc_home_dir() == (tmp_path / "home" / ".sdc").resolve()

    custom = tmp_path / "custom_sdc"
    monkeypatch.setenv("SDC_HOME", str(custom))
    assert pp.sdc_home_dir() == custom.resolve()
    assert pp.sdc_bin_dir() == (custom / "bin").resolve()


def test_planner_current_pointer_without_symlinks_winerror_1314(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Simulate Windows 11 without Developer Mode where `os.symlink` raises EPERM/WinError 1314."""

    def deny_symlink(*_args, **_kwargs) -> None:
        raise OSError(errno.EPERM, "A required privilege is not held by the client (WinError 1314)")

    monkeypatch.setattr(os, "symlink", deny_symlink)

    planner = AssetPlanner(ToolchainConfig.discover(tmp_path), artifacts_dir=tmp_path / "art")
    ws = planner.workspace_dir("demo_asset")
    for rev in (1, 2):
        rdir = ws / f"r{rev}"
        rdir.mkdir(parents=True)
        (rdir / "receipt.json").write_text(json.dumps({"revision": rev, "ok": True}), encoding="utf-8")
    (ws / "state.json").write_text(
        json.dumps(
            {
                "asset": "demo_asset",
                "current_revision": 2,
                "last_allocated_revision": 2,
                "revisions": [1, 2],
                "history": [],
                "failed": [],
            }
        ),
        encoding="utf-8",
    )

    mode = planner._update_current_pointer("demo_asset", 2)
    assert mode == "json_only"
    assert not (ws / "current").exists()
    cjson = json.loads((ws / "current.json").read_text(encoding="utf-8"))
    assert cjson["schema"] == "sdc.current/v1"
    assert cjson["revision"] == 2
    assert cjson["dir"] == "r2"
    assert cjson["pointer_mode"] == "json_only"
    assert planner.resolve_current_dir("demo_asset") == (ws / "r2").resolve()

    # Rollback to r1 must also succeed cleanly without symlinks.
    rb = planner.rollback("demo_asset", to_revision=1)
    assert rb["ok"] is True
    assert rb["current_revision"] == 1
    assert rb["pointer_mode"] == "json_only"
    assert planner.resolve_current_dir("demo_asset") == (ws / "r1").resolve()


def test_install_directory_link_fallback_chain(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "skills"
    (src / "sdc-router").mkdir(parents=True)
    (src / "sdc-router" / "SKILL.md").write_text("---\nname: sdc-router\n---\n", encoding="utf-8")

    def deny_symlink(*_args, **_kwargs) -> None:
        raise OSError(errno.EPERM, "WinError 1314")

    def deny_junction(*_args, **_kwargs) -> None:
        raise OSError("junction denied")

    monkeypatch.setattr(os, "symlink", deny_symlink)
    monkeypatch.setattr(pp, "create_windows_junction", deny_junction)
    monkeypatch.setattr(sys, "platform", "win32")

    link = tmp_path / ".agents" / "skills"
    strat = pp.install_directory_link(link, src, mode="auto", origin_version="0.1.0")
    assert strat == "copy"
    assert (link / "sdc-router" / "SKILL.md").is_file()
    marker = json.loads((link / ".sdc_skills_origin.json").read_text(encoding="utf-8"))
    assert marker["mode"] == "copy"
    assert marker["sdc_version"] == "0.1.0"

    # When junction succeeds on Windows, prefer junction over copy.
    called_junc: list[tuple[Path, Path]] = []

    def fake_junction(lp: Path, td: Path) -> None:
        called_junc.append((lp, td))
        lp.mkdir(parents=True)

    monkeypatch.setattr(pp, "create_windows_junction", fake_junction)
    link2 = tmp_path / ".claude" / "skills"
    strat2 = pp.install_directory_link(link2, src, mode="auto")
    assert strat2 == "junction"
    assert len(called_junc) == 1


def test_exec_subprocess_utf8_em_dash_and_headless_bridge_non_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rc, _ms, out, _err = exec_subprocess(
        "python",
        [sys.executable, "-c", "import sys; sys.stdout.buffer.write('BoneDry 0.2.0 — OK\\n'.encode('utf-8'))"],
    )
    assert rc == 0
    assert "—" in out

    # HeadlessBridge must NOT prepend POSIX `timeout` and must allow capture without DISPLAY on Windows.
    captured_cmd: list[str] = []

    def fake_run(cmd, **kwargs):
        captured_cmd.extend(cmd)
        assert kwargs.get("encoding") == "utf-8"
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    hb = HeadlessBridge(Path("C:/Godot/godot.exe"))
    res = hb.capture_screenshot(tmp_path, tmp_path / "shot.png", script_res="res://cap.gd")
    assert res.ok is True
    assert captured_cmd[0].endswith("godot.exe")
    assert "timeout" not in captured_cmd


def test_doctor_fails_on_broken_binary_exit_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An ABI-mismatched binary (e.g. missing GLIBC symbol, exit=1) must fail `run_doctor()`."""
    from sdc_engine.config import ToolchainConfig, run_doctor  # noqa: PLC0415

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    names = ("sculta", "hullyeah", "bonedry", "jolteon", "godot")
    paths = {}
    for n in names:
        p = fake_bin / n
        p.write_text("", encoding="utf-8")
        paths[n] = p

    def fake_run(cmd, **_kwargs):
        exe_stem = Path(cmd[0]).name
        arg = cmd[1] if len(cmd) > 1 else ""
        if exe_stem == "jolteon":
            return subprocess.CompletedProcess(
                cmd,
                1,
                stdout="",
                stderr="/lib/x86_64-linux-gnu/libm.so.6: version `GLIBC_2.43' not found\n",
            )
        if exe_stem == "bonedry":
            if arg == "addons":
                return subprocess.CompletedProcess(cmd, 0, stdout='[{"id":"bonedry-core"}]\n', stderr="")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="BoneDry 0.2.0 — Engine\n")
        return subprocess.CompletedProcess(cmd, 0, stdout=f"{exe_stem} 1.0.0\n", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)
    cfg = ToolchainConfig(
        root=tmp_path,
        repos_dir=tmp_path / "repos",
        bin_dir=fake_bin,
        user_bin_dir=fake_bin,
        artifacts_dir=tmp_path / "artifacts",
        lock_path=None,
        install_mode="installed_package",
        sculta=paths["sculta"],
        hullyeah=paths["hullyeah"],
        bonedry=paths["bonedry"],
        jolteon=paths["jolteon"],
        godot=paths["godot"],
        blender=None,
        gdcli=None,
        gdlint=None,
        ruff=None,
        dotnet=None,
        tool_sources={n: "user" for n in names},
        lock={"godot": {"export_templates": {"version_dir": "4.7.2.stable"}}},
    )
    rep = run_doctor(cfg)
    assert rep["ok"] is False
    assert rep["required"]["bonedry"]["ok"] is True
    assert "BoneDry 0.2.0" in (rep["required"]["bonedry"]["version"] or "")
    assert rep["required"]["jolteon"]["ok"] is False
    assert rep["required"]["jolteon"]["exit_code"] == 1
    assert "GLIBC_2.43" in (rep["required"]["jolteon"]["error"] or "")
