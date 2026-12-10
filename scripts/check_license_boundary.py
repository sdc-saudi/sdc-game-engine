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
import tarfile
import zipfile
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


FORBIDDEN_DIST_PREFIXES = (
    "repos/",
    "tools/",
    "artifacts/",
    "exports/",
    "prototype/",
    "games/",
    "assets/",
    "docs/showcase/",
    ".godot/",
    ".venv/",
    ".agents/",
    ".claude/",
)
FORBIDDEN_DIST_BINARIES = (
    "sculta",
    "sculta.exe",
    "sculta-mcp",
    "sculta-mcp.exe",
    "hullyeah",
    "hullyeah.exe",
    "bonedry",
    "bonedry.exe",
    "jolteon",
    "jolteon.exe",
    "blender",
    "blender.exe",
)
REQUIRED_WHEEL_SUFFIXES = (
    "sdc_engine/_bundled/LICENSE",
    "sdc_engine/_bundled/NOTICE",
    "sdc_engine/_bundled/toolchain.lock.json",
    "sdc_engine/_bundled/skills/LICENSE-AWESOME-GAMEDEV-APACHE-2.0",
    "sdc_engine/_bundled/skills/NOTICE-AWESOME-GAMEDEV",
    "sdc_engine/_bundled/skills/sdc-router/SKILL.md",
    "sdc_engine/_bundled/skills/sdc-visual-polish/SKILL.md",
    "sdc_engine/godot_scripts/anymachine_rig.gd",
    "sdc_engine/godot_scripts/post_import_anymachine.gd",
    "sdc_engine/blender_payloads/cycles_bake.py",
    "sdc_engine/templates/starter_project/project.godot.tmpl",
    "sdc_engine/templates/starter_project/shaders/sdc_weathering.gdshader",
    "sdc_engine/templates/starter_asset/starter_beacon/manifest.json",
)
REQUIRED_SDIST_SUFFIXES = (
    "LICENSE",
    "NOTICE",
    "pyproject.toml",
    "toolchain.lock.json",
    "skills/LICENSE-AWESOME-GAMEDEV-APACHE-2.0",
    "skills/NOTICE-AWESOME-GAMEDEV",
    "skills/sdc-router/SKILL.md",
    "skills/sdc-visual-polish/SKILL.md",
    "src/sdc_engine/godot_scripts/anymachine_rig.gd",
)


def _check_archive_entries(
    archive_name: str,
    entries: list[tuple[str, bytes | None]],
    *,
    is_wheel: bool,
    strip_top_dir: bool,
) -> list[str]:
    errs: list[str] = []
    norm_paths: list[str] = []
    for raw_name, payload in entries:
        p = raw_name.replace("\\", "/").lstrip("./")
        if strip_top_dir and "/" in p:
            p = p.split("/", 1)[1]
        norm_paths.append(p)
        for bad_pref in FORBIDDEN_DIST_PREFIXES:
            if p.startswith(bad_pref):
                errs.append(f"{archive_name}: forbidden excluded path {p!r}")
            elif f"/{bad_pref}" in p:
                # Vendored Agent Skills legitimately use `skills/<name>/assets/`.
                if bad_pref == "assets/" and (
                    p.startswith("skills/") or p.startswith("sdc_engine/_bundled/skills/")
                ):
                    continue
                errs.append(f"{archive_name}: forbidden excluded path {p!r}")
        base = p.rsplit("/", 1)[-1].lower()
        if base in FORBIDDEN_DIST_BINARIES:
            errs.append(f"{archive_name}: forbidden native binary {p!r} inside MIT distribution")
        if payload is not None:
            # Reject ELF / PE / Mach-O executable binaries accidentally bundled in Python wheel.
            if payload[:4] in (b"\x7fELF", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                errs.append(f"{archive_name}: compiled binary payload detected at {p!r}")
            if p.lower().endswith((".exe", ".dll", ".so", ".dylib")):
                errs.append(f"{archive_name}: compiled library/executable {p!r} not allowed")
            if base not in ("check_license_boundary.py",) and p.lower().endswith(
                (".py", ".gd", ".gdshader", ".md", ".txt", ".json", ".toml", "license", "notice")
            ):
                txt = payload.decode("utf-8", errors="ignore")
                for marker in FORBIDDEN_GPL_MARKERS:
                    if marker in txt:
                        errs.append(f"{archive_name}: forbidden GPL marker {marker!r} in {p!r}")

    path_set = set(norm_paths)
    required = REQUIRED_WHEEL_SUFFIXES if is_wheel else REQUIRED_SDIST_SUFFIXES
    for req in required:
        if req not in path_set:
            errs.append(f"{archive_name}: missing required bundled file {req!r}")
    return errs


def check_dist(dist_dir: Path) -> list[str]:
    """Audit built `.whl` and `.tar.gz` artifacts for MIT purity & GPL exclusion."""
    errors: list[str] = []
    if not dist_dir.is_dir():
        return [f"Dist directory not found: {dist_dir}"]
    wheels = sorted(dist_dir.glob("*.whl"))
    sdists = sorted(dist_dir.glob("*.tar.gz"))
    if not wheels and not sdists:
        return [f"No .whl or .tar.gz archives found in {dist_dir}"]

    for whl in wheels:
        entries: list[tuple[str, bytes | None]] = []
        with zipfile.ZipFile(whl, "r") as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                data = zf.read(info.filename)
                entries.append((info.filename, data))
        errors.extend(_check_archive_entries(whl.name, entries, is_wheel=True, strip_top_dir=False))

    for sd in sdists:
        entries = []
        with tarfile.open(sd, "r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                fh = tf.extractfile(member)
                data = fh.read() if fh else None
                entries.append((member.name, data))
        errors.extend(_check_archive_entries(sd.name, entries, is_wheel=False, strip_top_dir=True))

    return errors


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check-local-repos", action="store_true")
    ap.add_argument("--check-dist", type=Path, default=None, help="Audit built .whl/.tar.gz files in DIR.")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    errors = check_repo(ROOT, check_local_repos=args.check_local_repos)
    if args.check_dist is not None:
        errors.extend(check_dist(args.check_dist))
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors}, indent=2))
    elif errors:
        for err in errors:
            print(f"FAIL: {err}", file=sys.stderr)
    else:
        suffix = f" (+ dist {args.check_dist})" if args.check_dist is not None else ""
        print(f"OK: license boundary & clean-room isolation verified{suffix}.")
    raise SystemExit(0 if not errors else 1)


if __name__ == "__main__":
    main()
