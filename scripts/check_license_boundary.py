#!/usr/bin/env python3
"""Automated license boundary & clean-room isolation checker for SDC Game Engine.

Enforces:
  1. Root LICENSE file is MIT.
  2. NOTICE documents all permissive attributions and GPLv3 subprocess boundaries.
  3. Zero GPLv3 source headers inside tracked first-party directories.
  4. Zero Cargo dependencies linking `sculta-*` crates.
  5. Zero direct `bpy` imports inside `src/sdc_engine/` runtime modules
     (Tier-2 Blender scripts must stay isolated string payloads/templates run
     strictly via external `blender --background` subprocesses).
  6. Optional verification that local gitignored `repos/` match `toolchain.lock.json`.
"""

from __future__ import annotations

import argparse
import ast
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIRST_PARTY_DIRS = ("src", "scripts", "tests", "games", "assets")
REQUIRED_NOTICE_TOKENS = (
    "apekshik/anymachine",
    "wrong-nebula/sculta",
    "wrong-nebula/bonedry",
    "wrong-nebula/hullyeah",
    "wrong-nebula/jolteon",
    "spardanviro/GodotCli",
    "gamedev-skills/awesome-gamedev-agent-skills",
    "GPL-3.0-or-later",
    "subprocess",
)
FORBIDDEN_GPL_MARKERS = (
    "GNU GENERAL PUBLIC LICENSE",
    "SPDX-License-Identifier: GPL",
    "SPDX-License-Identifier: AGPL",
)
FORBIDDEN_IMPORTS = {"bpy", "bmesh", "mathutils", "sculta_core", "sculta_lang"}


def check_repo(root: Path = ROOT, check_local_repos: bool = False) -> list[str]:
    errors: list[str] = []

    lic = root / "LICENSE"
    if not lic.exists():
        errors.append("Missing root LICENSE file")
    else:
        txt = lic.read_text("utf-8")
        if "MIT License" not in txt or "Permission is hereby granted, free of charge" not in txt:
            errors.append("Root LICENSE is not standard MIT License text")

    notice = root / "NOTICE"
    if not notice.exists():
        errors.append("Missing root NOTICE file")
    else:
        ntxt = notice.read_text("utf-8")
        for tok in REQUIRED_NOTICE_TOKENS:
            if tok not in ntxt:
                errors.append(f"NOTICE missing required attribution/boundary token: {tok!r}")

    for rel in FIRST_PARTY_DIRS:
        base = root / rel
        if not base.exists():
            continue
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if any(part in (".godot", "__pycache__", "addons", "build") for part in path.parts):
                continue
            if path.suffix in (".py", ".gd", ".gdshader", ".rs", ".toml", ".sh"):
                try:
                    content = path.read_text("utf-8")
                except UnicodeDecodeError:
                    continue
                if path.name != "check_license_boundary.py":
                    for marker in FORBIDDEN_GPL_MARKERS:
                        if marker in content:
                            errors.append(f"Forbidden GPL marker {marker!r} in {path.relative_to(root)}")
                if path.name == "Cargo.toml" and "sculta-" in content:
                    errors.append(f"Forbidden sculta-* Cargo link in {path.relative_to(root)}")
                if path.suffix == ".py" and "blender_payloads" not in path.parts:
                    try:
                        tree = ast.parse(content, filename=str(path))
                    except SyntaxError as exc:
                        errors.append(f"Python syntax error in {path.relative_to(root)}: {exc}")
                        continue
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            for alias in node.names:
                                top = alias.name.split(".")[0]
                                if top in FORBIDDEN_IMPORTS:
                                    errors.append(
                                        f"Forbidden direct import {top!r} in {path.relative_to(root)}:{node.lineno}"
                                    )
                        elif isinstance(node, ast.ImportFrom) and node.module:
                            top = node.module.split(".")[0]
                            if top in FORBIDDEN_IMPORTS:
                                errors.append(
                                    f"Forbidden direct import from {top!r} in {path.relative_to(root)}:{node.lineno}"
                                )

    lock_path = root / "toolchain.lock.json"
    if not lock_path.exists():
        errors.append("Missing toolchain.lock.json")
    else:
        lock = json.loads(lock_path.read_text("utf-8"))
        sc_iso = lock.get("repos", {}).get("sculta", {}).get("isolation")
        if sc_iso != "subprocess_only":
            errors.append(f"toolchain.lock.json sculta isolation must be 'subprocess_only', got {sc_iso!r}")
        if check_local_repos:
            repos_dir = root / "repos"
            for name, meta in lock.get("repos", {}).items():
                rdir = repos_dir / str(meta.get("dir", name))
                if not (rdir / ".git").exists():
                    continue
                proc = subprocess.run(
                    ["git", "-C", str(rdir), "rev-parse", "HEAD"],
                    check=False,
                    capture_output=True,
                    text=True,
                )
                actual = proc.stdout.strip()
                expected = meta["commit"]
                if actual != expected:
                    errors.append(f"repos/{name} HEAD {actual} != locked {expected}")

    return errors


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check-local-repos", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    errors = check_repo(ROOT, check_local_repos=args.check_local_repos)
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors}, indent=2))
    elif errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
    else:
        print("OK: license boundary & clean-room isolation verified.")
    raise SystemExit(0 if not errors else 1)


if __name__ == "__main__":
    main()
