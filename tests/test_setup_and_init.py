"""Unit tests for cross-platform `sdc setup` and `sdc init` (incl. opencode.json)."""

from __future__ import annotations

import errno
import io
import json
import os
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

from sdc_engine import platform_paths
from sdc_engine.godot.check_project import check_godot_project
from sdc_engine.init_cmd import _build_mcp_json, _build_opencode_json, run_init
from sdc_engine.setup_cmd import (
    _write_wasm_sculta_shim,
    parse_sha256sums,
    run_setup,
    safe_extract_archive,
    sha256_file,
    verify_file_sha256,
)


def test_sha256_parsing_and_strict_verification(tmp_path: Path) -> None:
    f = tmp_path / "sample.bin"
    f.write_bytes(b"sdc-deterministic-payload")
    digest = sha256_file(f)

    parsed = parse_sha256sums(f"# header\n{digest}  dist/sample.bin\n{'0'*64} *other.zip\n")
    assert parsed["sample.bin"] == digest
    assert parsed["other.zip"] == "0" * 64

    ok = verify_file_sha256(f, digest, allow_unverified=False)
    assert ok == {"sha256": digest, "verified": True}

    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        verify_file_sha256(f, "f" * 64, allow_unverified=True)

    with pytest.raises(ValueError, match="No expected SHA-256"):
        verify_file_sha256(f, None, allow_unverified=False)

    unv = verify_file_sha256(f, None, allow_unverified=True)
    assert unv == {"sha256": digest, "verified": False}


def test_safe_extract_archive_blocks_zip_slip_and_tar_symlinks(tmp_path: Path) -> None:
    bad_zip = tmp_path / "evil.zip"
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.exe", b"boom")
    with pytest.raises(ValueError, match="traversal"):
        safe_extract_archive(bad_zip, tmp_path / "out_zip")

    abs_zip = tmp_path / "abs.zip"
    with zipfile.ZipFile(abs_zip, "w") as zf:
        zf.writestr("/etc/shadow", b"boom")
    with pytest.raises(ValueError, match="absolute"):
        safe_extract_archive(abs_zip, tmp_path / "out_abs")

    bad_tar = tmp_path / "sym.tar.gz"
    with tarfile.open(bad_tar, "w:gz") as tf:
        info = tarfile.TarInfo("link")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tf.addfile(info)
    with pytest.raises(ValueError, match="symlink"):
        safe_extract_archive(bad_tar, tmp_path / "out_tar")

    good_tar = tmp_path / "ok.tar.gz"
    with tarfile.open(good_tar, "w:gz") as tf:
        raw = b"hello-worker"
        ti = tarfile.TarInfo("hullyeah")
        ti.size = len(raw)
        ti.mode = 0o755
        tf.addfile(ti, io.BytesIO(raw))
    extracted = safe_extract_archive(good_tar, tmp_path / "out_ok")
    assert len(extracted) == 1 and extracted[0].read_bytes() == raw


def test_setup_dry_run_defaults_and_offline_local_bin_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SDC_RELEASE_REPO", raising=False)
    dr = run_setup(bin_dir=tmp_path / "home" / "bin", dry_run=True)
    assert dr["ok"] is True
    assert dr["release_repo"] == "sdc-saudi/sdc-game-engine"
    assert "sdc-workers-permissive-" in dr["permissive_archive_url"]
    assert "-gpl3." in dr["sculta_archive_url"]
    assert "src-gpl3.tar.gz" in dr["sculta_source_url"]
    assert any("GPL-3.0-or-later" in n for n in dr["notices"])

    monkeypatch.setenv("SDC_RELEASE_REPO", "custom-org/custom-sdc")
    dr2 = run_setup(bin_dir=tmp_path / "home" / "bin", dry_run=True, sculta_mode="skip")
    assert dr2["release_repo"] == "custom-org/custom-sdc"
    assert dr2["sculta_archive_url"] is None
    assert dr2["notices"] == []

    # Offline --local-bin-dir install + idempotent 2nd run + installed.json SHA-256 provenance
    src_bins = tmp_path / "src_bins"
    src_bins.mkdir()
    for name in ("sculta", "hullyeah", "bonedry", "jolteon"):
        p = src_bins / name
        p.write_bytes(f"stub-{name}".encode())
        p.chmod(0o755)

    target_bin = tmp_path / "sdc_home" / "bin"
    rep = run_setup(bin_dir=target_bin, local_bin_dir=src_bins)
    assert rep["ok"] is True
    assert {a["binary"] for a in rep["actions"]} == {"sculta", "hullyeah", "bonedry", "jolteon"}
    manifest = json.loads((tmp_path / "sdc_home" / "installed.json").read_text(encoding="utf-8"))
    assert manifest["items"]["sculta"]["license"] == "GPL-3.0-or-later"
    assert manifest["items"]["sculta"]["isolation"] == "subprocess_only"
    assert len(manifest["items"]["hullyeah"]["sha256"]) == 64

    # 2nd run is idempotent `up_to_date`
    rep2 = run_setup(bin_dir=target_bin, local_bin_dir=src_bins)
    assert all(a["status"] == "up_to_date" for a in rep2["actions"])

    # WASM shim generation (both POSIX and Windows `.cmd`)
    sh_posix = _write_wasm_sculta_shim(tmp_path / "w_posix", tmp_path / "node", "sculta-3d@0.4.6", windows=False)
    assert "sculta-3d@0.4.6" in sh_posix.read_text(encoding="utf-8")
    sh_win = _write_wasm_sculta_shim(tmp_path / "w_win", tmp_path / "node", "sculta-3d@0.4.6", windows=True)
    assert sh_win.name == "sculta.cmd"
    assert "npx -y sculta-3d@0.4.6" in sh_win.read_text(encoding="utf-8")


def test_init_scaffolds_valid_project_mcp_opencode_and_windows_copy_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = tmp_path / "my_space_arena"
    rep = run_init(proj, name="My Space Arena")
    assert rep["ok"] is True
    assert (proj / "project.godot").is_file()
    assert (proj / "export_presets.cfg").is_file()
    assert (proj / "scripts" / "anymachine_rig.gd").is_file()
    assert (proj / "scripts" / "post_import_anymachine.gd").is_file()
    assert (proj / "shaders" / "sdc_weathering.gdshader").is_file()
    assert (proj / "assets" / "starter_beacon" / "manifest.json").is_file()
    assert (proj / ".agents" / "skills" / "sdc-router" / "SKILL.md").is_file()
    assert (proj / ".agents" / "skills" / "sdc-visual-polish" / "SKILL.md").is_file()
    assert (proj / ".claude" / "skills" / "godot-physics" / "SKILL.md").is_file()
    assert (proj / "skills" / "LICENSE-AWESOME-GAMEDEV-APACHE-2.0").is_file()

    # Check both `.mcp.json` and `opencode.json`
    mcp = json.loads((proj / ".mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"]["sdc"]["command"] == "sdc-mcp"
    assert mcp["mcpServers"]["sdc"]["args"] == ["--artifacts-dir", "artifacts"]

    oc = json.loads((proj / "opencode.json").read_text(encoding="utf-8"))
    assert oc["$schema"] == "https://opencode.ai/config.json"
    assert oc["mcp"]["sdc"] == {
        "type": "local",
        "command": ["sdc-mcp", "--artifacts-dir", "artifacts"],
        "enabled": True,
    }

    # Static validator must pass with 0 errors, 0 warnings, and 0 info advisories!
    check = check_godot_project(proj)
    assert check["ok"] is True, check["issues"]
    assert check["error_count"] == 0
    assert check["warning_count"] == 0
    assert check["advisory_count"] == 0

    # Refuses overwrite without --force
    with pytest.raises(FileExistsError):
        run_init(proj)

    # Verify optional `gdcli` entries in both `.mcp.json` and `opencode.json`
    oc_gd = _build_opencode_json(with_gdcli=True)
    assert oc_gd["mcp"]["gdcli"] == {
        "type": "local",
        "command": ["gd", "mcp", "--tools", "core,game,test"],
        "enabled": True,
    }
    assert "mcpServers" not in oc_gd
    mcp_gd = _build_mcp_json(with_gdcli=True)
    assert mcp_gd["mcpServers"]["gdcli"] == {
        "command": "gd",
        "args": ["mcp", "--tools", "core,game,test"],
    }

    # Simulate symlink-disabled Windows -> NTFS junction on real Windows, copy on POSIX
    def deny_symlink(*_args, **_kwargs) -> None:
        raise OSError(errno.EPERM, "WinError 1314")

    monkeypatch.setattr(os, "symlink", deny_symlink)
    if sys.platform == "win32":
        proj_junc = tmp_path / "win_junction"
        rep_j = run_init(proj_junc, name="Win Junction", skills_mode="auto")
        assert rep_j["skills"]["links"] == {
            ".agents/skills": "junction",
            ".claude/skills": "junction",
        }
        assert (proj_junc / ".claude" / "skills" / "sdc-router" / "SKILL.md").is_file()

    # When both symlink and NTFS junction fail -> automatic copy fallback on all OSes
    def deny_junction(*_args, **_kwargs) -> None:
        raise OSError(errno.EPERM, "junction disabled")

    monkeypatch.setattr(platform_paths, "create_windows_junction", deny_junction)
    proj_win = tmp_path / "win_no_devmode"
    rep_w = run_init(proj_win, name="Win Test", skills_mode="auto")
    assert rep_w["skills"]["links"] == {".agents/skills": "copy", ".claude/skills": "copy"}
    assert (proj_win / ".agents" / "skills" / ".sdc_skills_origin.json").is_file()
    assert (proj_win / ".claude" / "skills" / "sdc-router" / "SKILL.md").is_file()


def test_setup_npm_failure_surfaces_stderr_detail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil  # noqa: PLC0415
    import subprocess  # noqa: PLC0415

    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/npm" if name == "npm" else None)

    def fail_npm(cmd, **_kwargs):
        return subprocess.CompletedProcess(
            cmd, 1, stdout="", stderr="npm error code E404\nnpm error not found on registry\n"
        )

    monkeypatch.setattr(subprocess, "run", fail_npm)
    with pytest.raises(RuntimeError, match="not found on registry"):
        run_setup(
            bin_dir=tmp_path / "bin",
            workers=(),
            sculta_mode="skip",
            with_gdcli=True,
        )
