"""Cross-platform `sdc init <project_dir>` Godot 4.7.2 project scaffolder.

Generates a clean, ready-to-verify Godot 4.7.2-stable project wired for:
  - Jolt Physics 3D + dual `Forward Plus` / WebGL2 `GL Compatibility` rendering
  - Multi-OS `export_presets.cfg` (`Linux`, `Windows Desktop`, `macOS`, `Web` w/ `thread_support=false`)
  - Canonical `AnyMachineRig`, `post_import_anymachine.gd`, `sdc_weathering.gdshader`, `weathering_helper.gd`
  - Starter watertight CAD asset (`assets/starter_beacon/`)
  - 24 canonical `skills/` installed into `.agents/skills` & `.claude/skills` using a
    Windows-safe fallback chain (`symlink` -> NTFS `junction` -> clean `copy`, never WinError 1314)
  - Ready-to-use `.mcp.json` AND `opencode.json` wired to `sdc-mcp` (`--artifacts-dir artifacts`)
  - Optional `addons/gdcli` live editor bridge installation (`--with-gdcli`)
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any, Literal

from sdc_engine import __version__
from sdc_engine.config import ToolchainConfig
from sdc_engine.godot.bridge_gdcli import GdCliBridge
from sdc_engine.platform_paths import install_directory_link
from sdc_engine.resources import (
    copy_bundled_skills,
    copy_template_tree,
    godot_script_path,
    read_template_text,
)

SkillsMode = Literal["auto", "symlink", "junction", "copy", "none"]


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", name.strip().lower()).strip("_")
    return slug or "sdc_game"


def _bundle_id(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "", name.strip().lower())
    return cleaned or "sdcgame"


def _render_template(text: str, mapping: dict[str, str]) -> str:
    out = text
    for k, v in mapping.items():
        out = out.replace(f"${{{k}}}", v)
    return out


def _build_mcp_json(*, with_gdcli: bool) -> dict[str, Any]:
    servers: dict[str, Any] = {
        "sdc": {
            "command": "sdc-mcp",
            "args": ["--artifacts-dir", "artifacts"],
        }
    }
    if with_gdcli:
        servers["gdcli"] = {
            "command": "gd",
            "args": ["mcp", "--tools", "core,game,test"],
        }
    return {"mcpServers": servers}


def _build_opencode_json(*, with_gdcli: bool) -> dict[str, Any]:
    mcp: dict[str, Any] = {
        "sdc": {
            "type": "local",
            "command": ["sdc-mcp", "--artifacts-dir", "artifacts"],
            "enabled": True,
        }
    }
    if with_gdcli:
        mcp["gdcli"] = {
            "type": "local",
            "command": ["gd", "mcp", "--tools", "core,game,test"],
            "enabled": True,
        }
    return {
        "$schema": "https://opencode.ai/config.json",
        "mcp": mcp,
    }


def run_init(
    project_dir: Path,
    *,
    name: str | None = None,
    skills_mode: SkillsMode = "auto",
    with_starter_asset: bool = True,
    with_mcp_config: bool = True,
    with_gdcli: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    """Scaffold a standalone Godot 4.7.2 + SDC Game Engine project at `project_dir`."""
    dest = project_dir.expanduser().resolve()
    if (dest / "project.godot").is_file() and not force:
        raise FileExistsError(
            f"Godot project already exists at {dest / 'project.godot'}. "
            "Pass `--force` to overwrite starter files."
        )

    project_name = (name or dest.name or "SDC Game").strip()
    mapping = {
        "PROJECT_NAME": project_name.replace('"', '\\"'),
        "PROJECT_SLUG": _slugify(project_name),
        "PROJECT_BUNDLE_ID": _bundle_id(project_name),
    }

    dest.mkdir(parents=True, exist_ok=True)
    for sub in ("assets", "scenes", "scripts", "shaders", "tests"):
        (dest / sub).mkdir(parents=True, exist_ok=True)

    created_files: list[str] = []

    # 1. Templated project.godot, export_presets.cfg, and .gitignore
    pg_text = _render_template(read_template_text("starter_project/project.godot.tmpl"), mapping)
    (dest / "project.godot").write_text(pg_text, encoding="utf-8")
    created_files.append("project.godot")

    ep_text = _render_template(read_template_text("starter_project/export_presets.cfg.tmpl"), mapping)
    (dest / "export_presets.cfg").write_text(ep_text, encoding="utf-8")
    created_files.append("export_presets.cfg")

    gi_text = read_template_text("starter_project/gitignore.tmpl")
    (dest / ".gitignore").write_text(gi_text, encoding="utf-8")
    created_files.append(".gitignore")

    # 2. Static template files (main.tscn, test_smoke.gd, sdc_weathering.gdshader, weathering_helper.gd)
    for rel in (
        "scenes/main.tscn",
        "tests/test_smoke.gd",
        "shaders/sdc_weathering.gdshader",
        "scripts/weathering_helper.gd",
    ):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(read_template_text(f"starter_project/{rel}"), encoding="utf-8")
        created_files.append(rel)

    # 3. Canonical Godot runtime scripts (single source of truth in sdc_engine/godot_scripts/)
    for gd_name in ("anymachine_rig.gd", "post_import_anymachine.gd"):
        src_gd = godot_script_path(gd_name)
        shutil.copy2(src_gd, dest / "scripts" / gd_name)
        created_files.append(f"scripts/{gd_name}")

    # 4. Starter watertight CAD asset (`assets/starter_beacon/`)
    starter_asset_files = 0
    if with_starter_asset:
        starter_asset_files = copy_template_tree(
            "starter_asset/starter_beacon", dest / "assets" / "starter_beacon"
        )
        created_files.append("assets/starter_beacon/")

    # 5. Canonical 24 agent skills + Windows-safe `.agents/skills` & `.claude/skills`
    skills_info: dict[str, Any] = {"mode": skills_mode, "files_copied": 0, "links": {}}
    if skills_mode != "none":
        canonical_skills = dest / "skills"
        if canonical_skills.exists() and force:
            shutil.rmtree(canonical_skills)
        skills_info["files_copied"] = copy_bundled_skills(canonical_skills)
        created_files.append("skills/")
        for rel_link in (".agents/skills", ".claude/skills"):
            used_strategy = install_directory_link(
                dest / rel_link,
                canonical_skills,
                mode=skills_mode,
                origin_version=__version__,
            )
            skills_info["links"][rel_link] = used_strategy
            created_files.append(rel_link)

    # 6. Ready-to-use `.mcp.json` AND `opencode.json` wired to `sdc-mcp`
    mcp_files: list[str] = []
    if with_mcp_config:
        mcp_path = dest / ".mcp.json"
        mcp_path.write_text(
            json.dumps(_build_mcp_json(with_gdcli=with_gdcli), indent=2) + "\n",
            encoding="utf-8",
        )
        mcp_files.append(".mcp.json")
        created_files.append(".mcp.json")

        oc_path = dest / "opencode.json"
        oc_path.write_text(
            json.dumps(_build_opencode_json(with_gdcli=with_gdcli), indent=2) + "\n",
            encoding="utf-8",
        )
        mcp_files.append("opencode.json")
        created_files.append("opencode.json")

    # 7. Optional `addons/gdcli` install when live bridge is requested
    gdcli_status: dict[str, Any] = {"requested": with_gdcli, "installed": False}
    warnings: list[str] = []
    if with_gdcli:
        tc = ToolchainConfig.discover(dest)
        if tc.gdcli is None:
            msg = "`gd` (@spardanviro/gdcli) not found; run `sdc setup --with-gdcli` then `sdc bridge install .`."
            warnings.append(msg)
            gdcli_status["warning"] = msg
        else:
            res = GdCliBridge(tc.gdcli, tc.godot).install_addon(dest, force=force)
            gdcli_status["installed"] = res.ok
            if not res.ok:
                msg = f"gdcli addon install failed (exit={res.exit_code}): {res.stderr.strip()}"
                warnings.append(msg)
                gdcli_status["warning"] = msg

    return {
        "ok": True,
        "project_dir": str(dest),
        "project_name": project_name,
        "project_slug": mapping["PROJECT_SLUG"],
        "sdc_version": __version__,
        "created": created_files,
        "starter_asset": "assets/starter_beacon" if with_starter_asset else None,
        "starter_asset_files": starter_asset_files,
        "skills": skills_info,
        "mcp_configs": mcp_files,
        "gdcli": gdcli_status,
        "warnings": warnings,
    }
