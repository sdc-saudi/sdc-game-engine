"""Tests for MIT wheel/sdist purity auditing (`check_license_boundary.check_dist`)."""

from __future__ import annotations

import importlib.util
import io
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_checker():
    spec = importlib.util.spec_from_file_location(
        "check_license_boundary", ROOT / "scripts" / "check_license_boundary.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_valid_wheel(path: Path, extra: dict[str, bytes] | None = None) -> None:
    mod = _load_checker()
    with zipfile.ZipFile(path, "w") as zf:
        for req in mod.REQUIRED_WHEEL_SUFFIXES:
            zf.writestr(req, b"MIT clean content\n")
        for k, v in (extra or {}).items():
            zf.writestr(k, v)


def _make_valid_sdist(path: Path, extra: dict[str, bytes] | None = None) -> None:
    mod = _load_checker()
    with tarfile.open(path, "w:gz") as tf:
        for req in mod.REQUIRED_SDIST_SUFFIXES:
            data = b"MIT clean content\n"
            ti = tarfile.TarInfo(f"sdc_game_engine-0.1.2/{req}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        for k, v in (extra or {}).items():
            ti = tarfile.TarInfo(f"sdc_game_engine-0.1.2/{k}")
            ti.size = len(v)
            tf.addfile(ti, io.BytesIO(v))


def test_check_dist_accepts_clean_mit_archives(tmp_path: Path) -> None:
    mod = _load_checker()
    _make_valid_wheel(
        tmp_path / "sdc_game_engine-0.1.2-py3-none-any.whl",
        extra={
            "sdc_engine/_bundled/skills/godot-2d-movement/assets/sample.gd": b"# apache-2.0\n",
        },
    )
    _make_valid_sdist(
        tmp_path / "sdc_game_engine-0.1.2.tar.gz",
        extra={
            "skills/godot-2d-movement/assets/sample.gd": b"# apache-2.0\n",
        },
    )
    assert mod.check_dist(tmp_path) == []


def test_check_dist_rejects_gpl_binaries_and_excluded_dirs(tmp_path: Path) -> None:
    mod = _load_checker()
    gpl_banner = "GNU " + "GENERAL PUBLIC LICENSE"
    _make_valid_wheel(
        tmp_path / "bad.whl",
        extra={
            "sdc_engine/bin/sculta.exe": b"MZ",
            "sdc_engine/native/mod": b"\x7fELF\x02\x01",
            "sdc_engine/bad.py": f"# {gpl_banner} v3\n".encode(),
            "repos/sculta/README.md": b"nope",
            "prototype/run_pipeline.py": b"nope",
            "assets/hero_turret/geometry.sculta": b"nope",
            "docs/showcase/8x8_hero.jpg": b"\xff\xd8\xff\xe0fakejpeg",
        },
    )
    errs = mod.check_dist(tmp_path)
    joined = "\n".join(errs)
    assert "sculta.exe" in joined
    assert "compiled binary payload" in joined
    assert gpl_banner in joined
    assert "repos/" in joined
    assert "prototype/" in joined
    assert "assets/" in joined
    assert "docs/showcase/" in joined
