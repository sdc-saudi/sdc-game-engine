"""Cross-platform directory layout, binary discovery, and Windows-safe linking.

Standardizes user-local toolchain storage under `~/.sdc/` (`%USERPROFILE%\\.sdc`
on Windows, overridable via `SDC_HOME`) and handles:
  - OS-specific Godot 4 export template locations (Linux / Windows 11 / macOS).
  - Windows executable suffix precedence (`.exe`, `.cmd`, `.bat`).
  - Safe directory linking (`symlink` -> Windows NTFS `junction` -> clean `copy`
    with `.sdc_skills_origin.json`), preventing `WinError 1314` crashes when
    Windows Developer Mode is disabled.
  - Safe zip-slip / tar-slip archive member path checks.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Literal

LinkStrategy = Literal["symlink", "junction", "copy"]
WIN_EXE_SUFFIXES: tuple[str, ...] = (".exe", ".cmd", ".bat")


def is_windows() -> bool:
    return sys.platform == "win32"


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def sdc_home_dir() -> Path:
    """Return user-local SDC toolchain home (default `~/.sdc`, override `SDC_HOME`)."""
    raw = os.environ.get("SDC_HOME", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".sdc").resolve()


def sdc_bin_dir() -> Path:
    return sdc_home_dir() / "bin"


def sdc_node_dir() -> Path:
    return sdc_home_dir() / "node"


def sdc_cache_dir() -> Path:
    return sdc_home_dir() / "cache"


def godot_export_templates_dir(version_dir: str = "4.7.2.stable") -> Path:
    """Return the official OS-specific Godot 4 export templates directory."""
    if is_windows():
        appdata = os.environ.get("APPDATA", "").strip()
        base = Path(appdata) if appdata else (Path.home() / "AppData" / "Roaming")
        return base / "Godot" / "export_templates" / version_dir
    if is_macos():
        return Path.home() / "Library" / "Application Support" / "Godot" / "export_templates" / version_dir
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "share")
    return base / "godot" / "export_templates" / version_dir


def target_triple(*, system: str | None = None, machine: str | None = None) -> str:
    """Return canonical Rust target triple for the host platform."""
    sys_name = (system or platform.system()).lower()
    arch = (machine or platform.machine()).lower()
    if arch in ("amd64", "x86_64", "x64"):
        cpu = "x86_64"
    elif arch in ("arm64", "aarch64"):
        cpu = "aarch64"
    else:
        cpu = arch

    if sys_name.startswith("win"):
        return f"{cpu}-pc-windows-msvc"
    if sys_name == "darwin":
        return f"{cpu}-apple-darwin"
    return f"{cpu}-unknown-linux-musl"


def exe_name(stem: str, *, windows: bool | None = None) -> str:
    use_win = is_windows() if windows is None else windows
    if use_win and not stem.lower().endswith(WIN_EXE_SUFFIXES):
        return f"{stem}.exe"
    return stem


def _is_runnable_file(path: Path, *, windows: bool) -> bool:
    if not path.is_file():
        return False
    if windows:
        return True
    return os.access(path, os.X_OK)


def find_executable(
    name: str,
    search_dirs: list[tuple[str, Path]] | tuple[tuple[str, Path], ...],
    env_key: str | None = None,
    *,
    windows: bool | None = None,
) -> tuple[Path | None, str | None]:
    """Locate a binary across env override, ordered directories, and PATH.

    Returns `(path, source_label)` where `source_label` is `"env"`, a key from
    `search_dirs` (e.g. `"project"`, `"user"`), `"path"`, or `None`.
    """
    use_win = is_windows() if windows is None else windows
    candidates_names = (
        [name, *(f"{name}{s}" for s in WIN_EXE_SUFFIXES)]
        if use_win and not name.lower().endswith(WIN_EXE_SUFFIXES)
        else [name]
    )
    if use_win and not name.lower().endswith(WIN_EXE_SUFFIXES):
        # Prefer explicit .exe / .cmd / .bat over extensionless POSIX shell shims on Windows.
        candidates_names = [*(f"{name}{s}" for s in WIN_EXE_SUFFIXES), name]

    if env_key:
        raw_env = os.environ.get(env_key, "").strip()
        if raw_env:
            p = Path(raw_env).expanduser()
            if _is_runnable_file(p, windows=use_win):
                return p, "env"
            if use_win:
                for suf in WIN_EXE_SUFFIXES:
                    ps = p.with_suffix(suf)
                    if _is_runnable_file(ps, windows=True):
                        return ps, "env"

    for label, directory in search_dirs:
        if not directory.is_dir():
            continue
        for cname in candidates_names:
            local = directory / cname
            if _is_runnable_file(local, windows=use_win):
                return local, label

    for cname in candidates_names:
        found = shutil.which(cname)
        if found:
            return Path(found), "path"
    return None, None


def wrap_node_or_cmd(exe: Path, args: list[str]) -> list[str]:
    """Build an argv list that executes `.js` scripts cleanly on Windows & POSIX."""
    if exe.suffix.lower() in (".js", ".mjs", ".cjs"):
        node = shutil.which("node")
        if node:
            return [node, str(exe), *args]
    return [str(exe), *args]


def is_junction_path(path: Path) -> bool:
    """Cross-version safe NTFS junction check (Python 3.12+ exposes `os.path.isjunction`)."""
    fn = getattr(os.path, "isjunction", None)
    if callable(fn):
        try:
            return bool(fn(path))
        except OSError:
            return False
    return False


def remove_link_or_dir(path: Path) -> None:
    """Safely remove a symlink, NTFS junction, file, or copied directory."""
    if path.is_symlink():
        path.unlink()
    elif is_junction_path(path):
        # rmdir removes the junction reparse point WITHOUT deleting target contents!
        os.rmdir(path)
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def create_windows_junction(link_path: Path, target_dir: Path) -> None:
    """Create an NTFS directory junction (requires no admin/Developer Mode on Windows 11)."""
    target_abs = target_dir.resolve()
    try:
        import _winapi  # type: ignore[import-not-found]  # noqa: PLC0415

        _winapi.CreateJunction(str(target_abs), str(link_path))
        return
    except (ImportError, AttributeError):
        pass
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link_path), str(target_abs)],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    if proc.returncode != 0:
        raise OSError(f"mklink /J failed (exit={proc.returncode}): {proc.stderr.strip()}")


def install_directory_link(
    link_path: Path,
    target_dir: Path,
    *,
    mode: Literal["auto", "symlink", "junction", "copy"] = "auto",
    origin_version: str = "",
) -> LinkStrategy:
    """Expose `target_dir` at `link_path` using a Windows-safe fallback chain.

    Order in `"auto"` mode:
      1. Relative symlink (`os.symlink(..., target_is_directory=True)`).
      2. On Windows, NTFS directory junction (no Developer Mode required).
      3. Clean recursive copy + `.sdc_skills_origin.json` metadata marker.
    """
    link_path.parent.mkdir(parents=True, exist_ok=True)
    if link_path.is_symlink() or is_junction_path(link_path) or link_path.exists():
        remove_link_or_dir(link_path)

    rel_target = os.path.relpath(target_dir.resolve(), start=link_path.parent.resolve())

    if mode in ("auto", "symlink"):
        try:
            os.symlink(rel_target, link_path, target_is_directory=True)
            return "symlink"
        except (OSError, NotImplementedError):
            if mode == "symlink":
                raise

    if mode in ("auto", "junction") and (is_windows() or mode == "junction"):
        try:
            create_windows_junction(link_path, target_dir)
            return "junction"
        except (OSError, NotImplementedError, FileNotFoundError):
            if mode == "junction":
                raise

    shutil.copytree(target_dir.resolve(), link_path, dirs_exist_ok=False)
    marker = {
        "mode": "copy",
        "source": str(rel_target).replace("\\", "/"),
        "sdc_version": origin_version,
    }
    (link_path / ".sdc_skills_origin.json").write_text(
        json.dumps(marker, indent=2) + "\n", encoding="utf-8"
    )
    return "copy"


def safe_replace_dir(src: Path, dst: Path, *, retries: int = 5, base_delay_s: float = 0.05) -> None:
    """Rename `src` -> `dst` with brief retries for transient Windows indexer locks."""
    last_err: OSError | None = None
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError as exc:
            last_err = exc
            if not is_windows() or attempt == retries - 1:
                raise
            time.sleep(base_delay_s * (attempt + 1))
    if last_err is not None:
        raise last_err


def assert_safe_extract_path(dest_root: Path, member_name: str) -> Path:
    """Reject zip-slip / tar-slip path traversal and absolute archive members."""
    cleaned = member_name.replace("\\", "/")
    if cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise ValueError(f"Unsafe absolute archive path rejected: {member_name!r}")
    root_resolved = dest_root.resolve()
    target = (root_resolved / cleaned).resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ValueError(f"Unsafe archive traversal path rejected: {member_name!r}")
    return target
