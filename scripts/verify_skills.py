#!/usr/bin/env python3
"""Validate canonical `skills/` directory against the `agentskills.io` spec & SDC rules.

Checks:
  1. `.agents/skills` and `.claude/skills` symlinks resolve cleanly to `skills/`.
  2. Every `skills/<dir>/SKILL.md` starts at byte 0 with `---` YAML frontmatter.
  3. `name` matches `^[a-z0-9]+(?:-[a-z0-9]+)*$` (1..64 chars) and equals directory name.
  4. `description` is non-empty (1..1024 chars).
  5. All 8 SDC-native skills (`sdc-router` + 7 sub-skills) and all 16 vendored
     `godot-*` Apache-2.0 skills are present alongside Apache-2.0 LICENSE & NOTICE.
  6. SDC-native skills stay lean (<= 160 lines), align with the actual 3 MCP tools
     (`achieve`, `inspect`, `rollback`), and contain no stale active `bake_uv_subviewport` refs.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
EXPECTED_SDC_SKILLS = {
    "sdc-router",
    "sdc-cad-sculta",
    "sdc-condition-hullyeah",
    "sdc-rig-bonedry",
    "sdc-lookdev-jolteon",
    "sdc-anymachine-bridge",
    "sdc-godot-bridge",
    "sdc-visual-polish",
}
EXPECTED_GODOT_MIN = 16
MAX_SDC_SKILL_LINES = 160
STALE_ACTIVE_PATTERNS = (
    (re.compile(r"\bbake_uv_subviewport\.gd\b"), "Stale reference to deferred Phase-2 bake_uv_subviewport.gd"),
    (re.compile(r"`execute`\s+MCP\s+tool", re.IGNORECASE), "Stale reference to non-existent `execute` MCP tool"),
)


def _parse_frontmatter(raw_bytes: bytes) -> tuple[dict[str, str], str]:
    if not raw_bytes.startswith(b"---\n") and not raw_bytes.startswith(b"---\r\n"):
        raise ValueError("SKILL.md must begin at byte 0 with YAML frontmatter `---`")
    text = raw_bytes.decode("utf-8")
    lines = text.splitlines()
    end_idx = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end_idx = i
            break
    if end_idx is None:
        raise ValueError("Unclosed YAML frontmatter (missing closing `---`)")

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    data: dict[str, str] = {}
    i = 0
    while i < len(fm_lines):
        ln = fm_lines[i]
        if not ln.strip() or ln.strip().startswith("#"):
            i += 1
            continue
        if ":" in ln and not ln.startswith((" ", "\t")):
            key, val = ln.split(":", 1)
            k = key.strip()
            v = val.strip()
            if v in (">", "|", ">-", "|-"):
                block: list[str] = []
                i += 1
                while i < len(fm_lines) and (fm_lines[i].startswith((" ", "\t")) or not fm_lines[i].strip()):
                    block.append(fm_lines[i].strip())
                    i += 1
                data[k] = " ".join(tok for tok in block if tok).strip()
                continue
            if v == "":
                # Skip nested mapping lines (e.g. `metadata:`)
                i += 1
                while i < len(fm_lines) and (fm_lines[i].startswith((" ", "\t")) or not fm_lines[i].strip()):
                    i += 1
                data[k] = "<mapping>"
                continue
            if len(v) >= 2 and v[0] in ('"', "'") and v[-1] == v[0]:
                v = v[1:-1]
            data[k] = v
        i += 1
    return data, body


def verify_skills(root: Path = ROOT) -> dict[str, object]:
    errors: list[str] = []
    skills_dir = root / "skills"
    if not skills_dir.is_dir():
        return {"ok": False, "errors": ["Missing canonical skills/ directory"], "count": 0}

    # 1. Symlinks (on Windows with git core.symlinks=false, also accept junction or `../skills` stub)
    import os  # noqa: PLC0415

    is_junction = getattr(os.path, "isjunction", None)
    for rel in (".agents/skills", ".claude/skills"):
        link = root / rel
        if link.is_symlink():
            if link.resolve() != skills_dir.resolve():
                errors.append(f"{rel} resolves to {link.resolve()}, expected {skills_dir.resolve()}")
        elif sys.platform == "win32" and callable(is_junction) and is_junction(link):
            if link.resolve() != skills_dir.resolve():
                errors.append(f"{rel} junction resolves to {link.resolve()}, expected {skills_dir.resolve()}")
        elif sys.platform == "win32" and link.is_file():
            stub = link.read_text("utf-8", errors="replace").strip()
            if stub != "../skills":
                errors.append(f"{rel} Windows git symlink stub is {stub!r}, expected '../skills'")
        else:
            errors.append(f"{rel} must be a symlink to ../skills")

    # 2. Upstream Apache-2.0 LICENSE / NOTICE alongside vendored godot-* skills
    for req_file in ("LICENSE-AWESOME-GAMEDEV-APACHE-2.0", "NOTICE-AWESOME-GAMEDEV"):
        if not (skills_dir / req_file).is_file():
            errors.append(f"Missing vendored upstream attribution file skills/{req_file}")

    found_sdc: set[str] = set()
    found_godot: set[str] = set()
    checked: list[str] = []

    for sub in sorted(p for p in skills_dir.iterdir() if p.is_dir()):
        sm = sub / "SKILL.md"
        if not sm.is_file():
            errors.append(f"Missing SKILL.md inside skills/{sub.name}/")
            continue
        try:
            fm, body = _parse_frontmatter(sm.read_bytes())
        except (ValueError, UnicodeDecodeError) as exc:
            errors.append(f"skills/{sub.name}/SKILL.md: {exc}")
            continue

        name = fm.get("name", "")
        desc = fm.get("description", "")
        if not name or not (1 <= len(name) <= 64) or not NAME_RE.fullmatch(name):
            errors.append(f"skills/{sub.name}/SKILL.md: invalid frontmatter name {name!r}")
        elif name != sub.name:
            errors.append(f"skills/{sub.name}/SKILL.md: name {name!r} != directory name {sub.name!r}")
        if not desc or len(desc) > 1024:
            errors.append(
                f"skills/{sub.name}/SKILL.md: description length {len(desc)} must be 1..1024"
            )

        checked.append(sub.name)
        if sub.name.startswith("sdc-"):
            found_sdc.add(sub.name)
            if fm.get("license") != "MIT":
                errors.append(f"skills/{sub.name}/SKILL.md: expected license: MIT, got {fm.get('license')!r}")
            if "Do NOT use" not in desc:
                errors.append(f"skills/{sub.name}/SKILL.md: description should state negative trigger (`Do NOT use...`)")
            line_count = len(sm.read_text("utf-8").splitlines())
            if line_count > MAX_SDC_SKILL_LINES:
                errors.append(
                    f"skills/{sub.name}/SKILL.md: {line_count} lines exceeds lean budget of {MAX_SDC_SKILL_LINES}"
                )
            full_txt = desc + "\n" + body
            for pat, msg in STALE_ACTIVE_PATTERNS:
                if pat.search(full_txt):
                    errors.append(f"skills/{sub.name}/SKILL.md: {msg}")
        elif sub.name.startswith("godot-"):
            found_godot.add(sub.name)

    missing_sdc = sorted(EXPECTED_SDC_SKILLS - found_sdc)
    if missing_sdc:
        errors.append(f"Missing expected SDC skill(s): {missing_sdc}")
    if len(found_godot) < EXPECTED_GODOT_MIN:
        errors.append(f"Expected >= {EXPECTED_GODOT_MIN} vendored godot-* skills, found {len(found_godot)}")

    return {
        "ok": not errors,
        "total_skills": len(checked),
        "sdc_skills": sorted(found_sdc),
        "godot_skills_count": len(found_godot),
        "errors": errors,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    rep = verify_skills(ROOT)
    if args.json:
        print(json.dumps(rep, indent=2))
    elif rep["ok"]:
        print(
            f"OK: {rep['total_skills']} skills validated "
            f"({len(rep['sdc_skills'])} SDC MIT + {rep['godot_skills_count']} vendored Godot Apache-2.0)."
        )
    else:
        for err in rep["errors"]:
            print(f"FAIL: {err}", file=sys.stderr)
    raise SystemExit(0 if rep["ok"] else 1)


if __name__ == "__main__":
    main()
