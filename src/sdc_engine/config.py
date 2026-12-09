"""Toolchain discovery, bundled lockfile loading, and cross-platform diagnostics."""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sdc_engine.platform_paths import (
    find_executable,
    godot_export_templates_dir,
    is_linux,
    sdc_bin_dir,
    target_triple,
    wrap_node_or_cmd,
)
from sdc_engine.resources import is_editable_checkout, load_bundled_lock


def find_project_root(start: Path | None = None) -> Path:
    """Locate the nearest workspace root (`toolchain.lock.json`, else `project.godot`, else `cwd`).

    In an installed wheel/package outside the dev repo, this NEVER points into
    `site-packages`; it resolves to the user's active project directory.
    """
    cur = (start or Path.cwd()).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / "toolchain.lock.json").is_file():
            return candidate
    for candidate in (cur, *cur.parents):
        if (candidate / "project.godot").is_file():
            return candidate
    # Editable source checkout fallback (e.g. pytest invoked from an outside temp cwd).
    if is_editable_checkout():
        pkg_root = Path(__file__).resolve().parents[2]
        if (pkg_root / "toolchain.lock.json").is_file():
            return pkg_root
    return cur


@dataclass(frozen=True)
class ToolchainConfig:
    root: Path
    bin_dir: Path
    repos_dir: Path
    artifacts_dir: Path
    lock_path: Path | None
    user_bin_dir: Path = field(default_factory=sdc_bin_dir)
    install_mode: str = "installed_package"
    sculta: Path | None = None
    hullyeah: Path | None = None
    bonedry: Path | None = None
    jolteon: Path | None = None
    godot: Path | None = None
    blender: Path | None = None
    gdcli: Path | None = None
    gdlint: Path | None = None
    ruff: Path | None = None
    dotnet: Path | None = None
    tool_sources: dict[str, str | None] = field(default_factory=dict)
    lock: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def discover(cls, root: Path | None = None) -> ToolchainConfig:
        base = find_project_root(root)
        project_bin = base / "tools" / "bin"
        user_bin = sdc_bin_dir()
        disk_lock = base / "toolchain.lock.json"
        if disk_lock.is_file():
            lock_path: Path | None = disk_lock
            lock = json.loads(disk_lock.read_text(encoding="utf-8"))
        else:
            lock_path = None
            lock = load_bundled_lock()

        install_mode = "editable_repo" if (is_editable_checkout() and disk_lock.is_file()) else "installed_package"
        search_dirs: list[tuple[str, Path]] = []
        if project_bin.resolve() != user_bin.resolve():
            search_dirs.append(("project", project_bin))
        search_dirs.append(("user", user_bin))

        sources: dict[str, str | None] = {}

        def resolve(key: str, exe_stem: str, env_key: str | None = None) -> Path | None:
            found, src = find_executable(exe_stem, search_dirs, env_key=env_key)
            sources[key] = src
            return found

        return cls(
            root=base,
            bin_dir=project_bin if project_bin.is_dir() else user_bin,
            user_bin_dir=user_bin,
            repos_dir=base / "repos",
            artifacts_dir=base / "artifacts",
            lock_path=lock_path,
            install_mode=install_mode,
            sculta=resolve("sculta", "sculta", "SCULTA_BIN"),
            hullyeah=resolve("hullyeah", "hullyeah", "HULLYEAH_BIN"),
            bonedry=resolve("bonedry", "bonedry", "BONEDRY_BIN"),
            jolteon=resolve("jolteon", "jolteon", "JOLTEON_BIN"),
            godot=resolve("godot", "godot", "GODOT_BIN"),
            blender=resolve("blender", "blender", "BLENDER_BIN"),
            gdcli=resolve("gdcli", "gd", "GDCLI_BIN"),
            gdlint=resolve("gdlint", "gdlint"),
            ruff=resolve("ruff", "ruff"),
            dotnet=resolve("dotnet", "dotnet"),
            tool_sources=sources,
            lock=lock,
        )

    def require(self, tool_name: str) -> Path:
        path = getattr(self, tool_name, None)
        if not isinstance(path, Path):
            raise FileNotFoundError(
                f"Required tool {tool_name!r} not found in {self.bin_dir}, {self.user_bin_dir}, or PATH. "
                "Run `sdc setup` to install pinned prebuilt worker binaries."
            )
        return path


def _probe_version(exe: Path | None, args: list[str]) -> str | None:
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            wrap_node_or_cmd(exe, args),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return f"error: {exc}"
    text = (proc.stdout or proc.stderr).strip()
    return text.splitlines()[0] if text else f"exit={proc.returncode}"


def run_doctor(cfg: ToolchainConfig | None = None) -> dict[str, Any]:
    tc = cfg or ToolchainConfig.discover()
    required_tools = {
        "sculta": (tc.sculta, ["--version"], "sculta"),
        "hullyeah": (tc.hullyeah, ["--version"], "hullyeah"),
        "bonedry": (tc.bonedry, ["--version"], "bonedry"),
        "jolteon": (tc.jolteon, ["--help"], "jolteon"),
        "godot": (tc.godot, ["--version"], "godot"),
    }
    optional_tools = {
        "blender_tier2": (tc.blender, ["--version"], "blender"),
        "gdcli_m4": (tc.gdcli, ["--version"], "gdcli"),
        "gdlint": (tc.gdlint, ["--version"], "gdlint"),
        "ruff": (tc.ruff, ["--version"], "ruff"),
        "dotnet_gated": (tc.dotnet, ["--version"], "dotnet"),
    }

    report_req: dict[str, Any] = {}
    all_req_ok = True
    for name, (exe, flags, src_key) in required_tools.items():
        ok = exe is not None
        if not ok:
            all_req_ok = False
        report_req[name] = {
            "ok": ok,
            "path": str(exe) if exe else None,
            "source": tc.tool_sources.get(src_key),
            "version": _probe_version(exe, flags),
        }

    report_opt: dict[str, Any] = {}
    for name, (exe, flags, src_key) in optional_tools.items():
        report_opt[name] = {
            "present": exe is not None,
            "path": str(exe) if exe else None,
            "source": tc.tool_sources.get(src_key),
            "version": _probe_version(exe, flags),
        }

    pillow_ver: str | None = None
    try:
        import PIL  # noqa: PLC0415

        pillow_ver = getattr(PIL, "__version__", "installed")
    except ImportError:
        all_req_ok = False

    ver_dir = str(
        tc.lock.get("godot", {}).get("export_templates", {}).get("version_dir", "4.7.2.stable")
    )
    tpl_dir = godot_export_templates_dir(ver_dir)
    templates_installed = tpl_dir.is_dir() and any(tpl_dir.iterdir())

    repo_pins: dict[str, Any] = {}
    if tc.install_mode == "editable_repo" or tc.repos_dir.is_dir():
        for key, meta in tc.lock.get("repos", {}).items():
            rdir = tc.repos_dir / str(meta.get("dir", key))
            if (rdir / ".git").exists():
                proc = subprocess.run(
                    ["git", "-C", str(rdir), "rev-parse", "HEAD"],
                    check=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                )
                head = proc.stdout.strip()
                repo_pins[key] = {
                    "cloned": True,
                    "pinned_ok": head == meta["commit"],
                    "head": head[:12],
                    "expected": meta["commit"][:12],
                    "isolation": meta.get("isolation"),
                }
            else:
                repo_pins[key] = {
                    "cloned": False,
                    "expected": meta["commit"][:12],
                    "milestone": meta.get("milestone", "M1"),
                }

    display_val = (
        os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        if is_linux()
        else "native"
    )
    return {
        "ok": all_req_ok and pillow_ver is not None,
        "install_mode": tc.install_mode,
        "target_triple": target_triple(),
        "root": str(tc.root),
        "user_bin_dir": str(tc.user_bin_dir),
        "display": display_val,
        "pillow": pillow_ver,
        "godot_export_templates": {
            "installed": templates_installed,
            "path": str(tpl_dir),
        },
        "required": report_req,
        "optional": report_opt,
        "repo_pins": repo_pins,
    }
