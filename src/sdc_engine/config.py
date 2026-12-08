"""Toolchain discovery, lockfile loading, and environment diagnostics."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def find_project_root(start: Path | None = None) -> Path:
    cur = (start or Path.cwd()).resolve()
    for candidate in (cur, *cur.parents):
        if (candidate / "toolchain.lock.json").is_file():
            return candidate
    # Fallback relative to this source file (`src/sdc_engine/config.py`).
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
    lock_path: Path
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
    lock: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def discover(cls, root: Path | None = None) -> ToolchainConfig:
        base = find_project_root(root)
        bin_dir = base / "tools" / "bin"
        lock_path = base / "toolchain.lock.json"
        lock = json.loads(lock_path.read_text("utf-8")) if lock_path.is_file() else {}

        def resolve(name: str, env_key: str | None = None) -> Path | None:
            if env_key and os.environ.get(env_key):
                p = Path(os.environ[env_key]).expanduser()
                if p.is_file() and os.access(p, os.X_OK):
                    return p
            local = bin_dir / name
            if local.is_file() and os.access(local, os.X_OK):
                return local
            found = shutil.which(name)
            return Path(found) if found else None

        return cls(
            root=base,
            bin_dir=bin_dir,
            repos_dir=base / "repos",
            artifacts_dir=base / "artifacts",
            lock_path=lock_path,
            sculta=resolve("sculta", "SCULTA_BIN"),
            hullyeah=resolve("hullyeah", "HULLYEAH_BIN"),
            bonedry=resolve("bonedry", "BONEDRY_BIN"),
            jolteon=resolve("jolteon", "JOLTEON_BIN"),
            godot=resolve("godot", "GODOT_BIN"),
            blender=resolve("blender", "BLENDER_BIN"),
            gdcli=resolve("gd", "GDCLI_BIN"),
            gdlint=resolve("gdlint"),
            ruff=resolve("ruff"),
            dotnet=resolve("dotnet"),
            lock=lock,
        )

    def require(self, tool_name: str) -> Path:
        path = getattr(self, tool_name, None)
        if not isinstance(path, Path):
            raise FileNotFoundError(
                f"Required tool {tool_name!r} not found in {self.bin_dir} or PATH. "
                "Run `scripts/setup_toolchain.sh` to install pinned Rust binaries."
            )
        return path


def _probe_version(exe: Path | None, args: list[str]) -> str | None:
    if exe is None:
        return None
    proc = subprocess.run(
        [str(exe), *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=10,
    )
    text = (proc.stdout or proc.stderr).strip()
    return text.splitlines()[0] if text else f"exit={proc.returncode}"


def run_doctor(cfg: ToolchainConfig | None = None) -> dict[str, Any]:
    tc = cfg or ToolchainConfig.discover()
    required_tools = {
        "sculta": (tc.sculta, ["--version"]),
        "hullyeah": (tc.hullyeah, ["--version"]),
        "bonedry": (tc.bonedry, ["--version"]),
        "jolteon": (tc.jolteon, ["--help"]),
        "godot": (tc.godot, ["--version"]),
    }
    optional_tools = {
        "blender_tier2": (tc.blender, ["--version"]),
        "gdcli_m4": (tc.gdcli, ["--version"]),
        "gdlint": (tc.gdlint, ["--version"]),
        "ruff": (tc.ruff, ["--version"]),
        "dotnet_gated": (tc.dotnet, ["--version"]),
    }

    report_req: dict[str, Any] = {}
    all_req_ok = True
    for name, (exe, flags) in required_tools.items():
        ok = exe is not None
        if not ok:
            all_req_ok = False
        report_req[name] = {
            "ok": ok,
            "path": str(exe) if exe else None,
            "version": _probe_version(exe, flags),
        }

    report_opt: dict[str, Any] = {}
    for name, (exe, flags) in optional_tools.items():
        report_opt[name] = {
            "present": exe is not None,
            "path": str(exe) if exe else None,
            "version": _probe_version(exe, flags),
        }

    pillow_ver: str | None = None
    try:
        import PIL  # noqa: PLC0415

        pillow_ver = getattr(PIL, "__version__", "installed")
    except ImportError:
        all_req_ok = False

    tpl_dir = Path.home() / ".local/share/godot/export_templates" / (
        tc.lock.get("godot", {}).get("export_templates", {}).get("version_dir", "4.7.2.stable")
    )
    templates_installed = tpl_dir.is_dir() and any(tpl_dir.iterdir())

    repo_pins: dict[str, Any] = {}
    for key, meta in tc.lock.get("repos", {}).items():
        rdir = tc.repos_dir / str(meta.get("dir", key))
        if (rdir / ".git").exists():
            proc = subprocess.run(
                ["git", "-C", str(rdir), "rev-parse", "HEAD"],
                check=False,
                capture_output=True,
                text=True,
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

    return {
        "ok": all_req_ok and pillow_ver is not None,
        "root": str(tc.root),
        "display": os.environ.get("DISPLAY"),
        "pillow": pillow_ver,
        "godot_export_templates": {
            "installed": templates_installed,
            "path": str(tpl_dir),
        },
        "required": report_req,
        "optional": report_opt,
        "repo_pins": repo_pins,
    }
