"""Validate canonical `skills/` directory, symlinks, and exact 3 MCP tool alignment."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_verifier():
    spec = importlib.util.spec_from_file_location("verify_skills", ROOT / "scripts" / "verify_skills.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_all_skills_spec_compliant() -> None:
    mod = _load_verifier()
    rep = mod.verify_skills(ROOT)
    assert rep["ok"] is True, f"Skill validation failed: {rep['errors']}"
    assert rep["total_skills"] == 24  # 8 MIT SDC + 16 vendored Apache-2.0 Godot
    assert rep["godot_skills_count"] == 16
    assert len(rep["sdc_skills"]) == 8
    assert "sdc-visual-polish" in rep["sdc_skills"]
