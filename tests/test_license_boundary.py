"""Verify MIT license boundary, NOTICE attributions, and lockfile pin alignment."""

from __future__ import annotations

import importlib.util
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


def test_license_boundary_clean() -> None:
    mod = _load_checker()
    errors = mod.check_repo(ROOT, check_local_repos=True)
    assert errors == [], f"License boundary violations: {errors}"
