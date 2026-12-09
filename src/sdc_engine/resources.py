"""Cross-platform access to packaged skills, lockfile, scripts, and templates.

Uses `importlib.resources` so `sdc` works identically whether installed globally
from a wheel (`uv tool install` / `pipx`), in a zipapp, or in an editable dev
repository checkout (`src/sdc_engine/` + repo-root `skills/` & `toolchain.lock.json`).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any

from sdc_engine import __version__
from sdc_engine.platform_paths import sdc_cache_dir


def _pkg_root() -> Traversable:
    return resources.files("sdc_engine")


def _dev_repo_root() -> Path | None:
    """Return enclosing dev repo root ONLY when running from a source checkout."""
    try:
        candidate = Path(__file__).resolve().parents[2]
    except (OSError, IndexError):
        return None
    if (
        (candidate / "toolchain.lock.json").is_file()
        and (candidate / "pyproject.toml").is_file()
        and (candidate / "skills").is_dir()
    ):
        return candidate
    return None


def is_editable_checkout() -> bool:
    return _dev_repo_root() is not None


def _materialize_file(node: Traversable, cache_rel: str) -> Path:
    """Return a real filesystem Path for a packaged resource file."""
    if isinstance(node, Path) and node.is_file():
        return node
    raw = node.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()[:12]
    dst = sdc_cache_dir() / f"res_{__version__}_{digest}" / cache_rel
    if not dst.is_file() or dst.read_bytes() != raw:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(raw)
    return dst


def _copy_traversable_tree(src: Traversable, dst: Path) -> int:
    """Recursively copy a Traversable directory tree to `dst`; returns file count."""
    dst.mkdir(parents=True, exist_ok=True)
    count = 0
    for entry in sorted(src.iterdir(), key=lambda x: x.name):
        if entry.name in ("__pycache__", ".DS_Store") or entry.name.endswith(".pyc"):
            continue
        target = dst / entry.name
        if entry.is_dir():
            count += _copy_traversable_tree(entry, target)
        else:
            target.write_bytes(entry.read_bytes())
            count += 1
    return count


def load_bundled_lock() -> dict[str, Any]:
    """Load `toolchain.lock.json` from the wheel (`_bundled/`) or dev checkout."""
    bundled = _pkg_root().joinpath("_bundled", "toolchain.lock.json")
    if bundled.is_file():
        return json.loads(bundled.read_text(encoding="utf-8"))
    dev = _dev_repo_root()
    if dev is not None:
        return json.loads((dev / "toolchain.lock.json").read_text(encoding="utf-8"))
    return {}


def read_bundled_text(filename: str) -> str:
    """Read a top-level bundled text file (`LICENSE`, `NOTICE`, `toolchain.lock.json`)."""
    bundled = _pkg_root().joinpath("_bundled", filename)
    if bundled.is_file():
        return bundled.read_text(encoding="utf-8")
    dev = _dev_repo_root()
    if dev is not None and (dev / filename).is_file():
        return (dev / filename).read_text(encoding="utf-8")
    raise FileNotFoundError(f"Bundled resource {filename!r} not found in package")


def godot_script_path(filename: str) -> Path:
    """Return filesystem Path to a packaged `.gd` script under `sdc_engine/godot_scripts/`."""
    node = _pkg_root().joinpath("godot_scripts", filename)
    if not node.is_file():
        raise FileNotFoundError(f"Packaged Godot script not found: {filename!r}")
    return _materialize_file(node, f"godot_scripts/{filename}")


def blender_payload_path(filename: str = "cycles_bake.py") -> Path:
    """Return filesystem Path to a packaged Blender subprocess payload script."""
    node = _pkg_root().joinpath("blender_payloads", filename)
    if not node.is_file():
        raise FileNotFoundError(f"Packaged Blender payload not found: {filename!r}")
    return _materialize_file(node, f"blender_payloads/{filename}")


def copy_bundled_skills(dst: Path) -> int:
    """Copy the 23 canonical `skills/` + Apache-2.0 upstream notices into `dst`."""
    bundled = _pkg_root().joinpath("_bundled", "skills")
    if bundled.is_dir():
        return _copy_traversable_tree(bundled, dst)
    dev = _dev_repo_root()
    if dev is not None and (dev / "skills").is_dir():
        dst.mkdir(parents=True, exist_ok=True)
        count = 0
        for item in sorted((dev / "skills").rglob("*")):
            if item.is_file() and item.name != ".DS_Store":
                rel = item.relative_to(dev / "skills")
                out = dst / rel
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, out)
                count += 1
        return count
    raise FileNotFoundError("Bundled `skills/` directory not found in package")


def copy_template_tree(subpath: str, dst: Path) -> int:
    """Copy a template directory from `sdc_engine/templates/<subpath>` into `dst`."""
    node = _pkg_root().joinpath("templates", *subpath.split("/"))
    if not node.is_dir():
        raise FileNotFoundError(f"Packaged template directory not found: {subpath!r}")
    return _copy_traversable_tree(node, dst)


def read_template_text(rel_path: str) -> str:
    """Read a UTF-8 template file from `sdc_engine/templates/<rel_path>`."""
    node = _pkg_root().joinpath("templates", *rel_path.split("/"))
    if not node.is_file():
        raise FileNotFoundError(f"Packaged template file not found: {rel_path!r}")
    return node.read_text(encoding="utf-8")
