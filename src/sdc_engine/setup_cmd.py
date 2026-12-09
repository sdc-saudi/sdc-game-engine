"""Cross-platform `sdc setup` installer replacing bash-only `setup_toolchain.sh`.

Installs pinned pure-Rust worker binaries (`hullyeah`, `bonedry`, `jolteon`),
separately isolated `sculta` (`GPL-3.0-or-later`, native archive / npm WASM
shim / source build), optional `@spardanviro/gdcli` (`Apache-2.0`), and
optional Godot `4.7.2-stable` export templates into OS-native paths — using
Python stdlib only (zero Rust compiler required for end users).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Literal

from sdc_engine.platform_paths import (
    assert_safe_extract_path,
    exe_name,
    godot_export_templates_dir,
    is_windows,
    sdc_bin_dir,
    sdc_cache_dir,
    sdc_home_dir,
    sdc_node_dir,
    target_triple,
)
from sdc_engine.resources import load_bundled_lock

DEFAULT_RELEASE_REPO = "sdc-saudi/sdc-game-engine"
DEFAULT_RELEASE_TAG = "v0.1.2"
PERMISSIVE_WORKERS: tuple[str, ...] = ("hullyeah", "bonedry", "jolteon")
ScultaMode = Literal["native", "wasm", "source", "skip"]

GPL_SCULTA_NOTICE = (
    "NOTICE: `sculta` is licensed under GPL-3.0-or-later (NOT MIT). "
    "SDC Game Engine invokes `sculta` strictly out-of-process over OS CLI boundaries; "
    "no GPL code is bundled in the MIT `sdc-game-engine` package. "
    "Generated `.glb`/`.png`/`.svg` outputs remain yours."
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(131072), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse GNU coreutils `SHA256SUMS.txt` (`<hex>  <filename>`) lines."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        digest, fname = parts[0].lower(), parts[1].strip().lstrip("*")
        if len(digest) == 64 and all(c in "0123456789abcdef" for c in digest):
            out[Path(fname).name] = digest
    return out


def verify_file_sha256(path: Path, expected_hex: str | None, *, allow_unverified: bool) -> dict[str, Any]:
    actual = sha256_file(path)
    if expected_hex:
        exp = expected_hex.strip().lower()
        if actual != exp:
            raise ValueError(
                f"SHA-256 mismatch for {path.name}: expected {exp}, got {actual}. "
                "Refusing to install potentially corrupted or tampered artifact."
            )
        return {"sha256": actual, "verified": True}
    if not allow_unverified:
        raise ValueError(
            f"No expected SHA-256 checksum found for {path.name}. "
            "Publish SHA256SUMS.txt with the release or pass `--allow-unverified` explicitly."
        )
    return {"sha256": actual, "verified": False}


def _make_executable(path: Path) -> None:
    if not is_windows():
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _download_file(url: str, dst: Path, *, timeout_s: int = 300) -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "sdc-game-engine-setup/0.1"})
    tmp = dst.with_suffix(dst.suffix + f".part.{os.getpid()}")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp, tmp.open("wb") as out:
            shutil.copyfileobj(resp, out, length=262144)
        os.replace(tmp, dst)
        return dst.stat().st_size
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _fetch_text_optional(url: str, *, timeout_s: int = 30) -> str | None:
    req = urllib.request.Request(url, headers={"User-Agent": "sdc-game-engine-setup/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def safe_extract_archive(archive_path: Path, dest_dir: Path) -> list[Path]:
    """Safely extract `.zip`/`.tpz` or `.tar.gz`/`.tgz` rejecting path traversal."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    name_l = archive_path.name.lower()
    if name_l.endswith((".zip", ".tpz")):
        with zipfile.ZipFile(archive_path, "r") as zf:
            for info in zf.infolist():
                target = assert_safe_extract_path(dest_dir, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info, "r") as src, target.open("wb") as out:
                    shutil.copyfileobj(src, out, length=262144)
                # Preserve executable permission bit on POSIX archives.
                unix_mode = (info.external_attr >> 16) & 0o777
                if not is_windows() and (unix_mode & 0o111):
                    _make_executable(target)
                extracted.append(target)
    elif name_l.endswith((".tar.gz", ".tgz")):
        with tarfile.open(archive_path, "r:gz") as tf:
            for member in tf.getmembers():
                if member.issym() or member.islnk():
                    raise ValueError(f"Refusing symlink/hardlink entry in archive: {member.name!r}")
                target = assert_safe_extract_path(dest_dir, member.name)
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not member.isfile():
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                fh = tf.extractfile(member)
                if fh is None:
                    continue
                with fh, target.open("wb") as out:
                    shutil.copyfileobj(fh, out, length=262144)
                if not is_windows() and (member.mode & 0o111):
                    _make_executable(target)
                extracted.append(target)
    else:
        raise ValueError(f"Unsupported archive format: {archive_path.name!r}")
    return extracted


def _write_wasm_sculta_shim(bin_dir: Path, node_dir: Path, npm_pkg: str, *, windows: bool | None = None) -> Path:
    """Emit a tiny OS-native shim delegating `sculta` to local/npx `sculta-3d` WASM."""
    use_win = is_windows() if windows is None else windows
    bin_dir.mkdir(parents=True, exist_ok=True)
    if use_win:
        shim = bin_dir / "sculta.cmd"
        local_bin = node_dir / "node_modules" / ".bin" / "sculta-3d.cmd"
        shim.write_text(
            "@echo off\r\n"
            f'if exist "{local_bin}" (\r\n'
            f'  "{local_bin}" %*\r\n'
            ") else (\r\n"
            f"  npx -y {npm_pkg} %*\r\n"
            ")\r\n",
            encoding="utf-8",
        )
        return shim
    shim = bin_dir / "sculta"
    local_bin = node_dir / "node_modules" / ".bin" / "sculta-3d"
    shim.write_text(
        "#!/usr/bin/env sh\n"
        f'if [ -x "{local_bin}" ]; then\n'
        f'  exec "{local_bin}" "$@"\n'
        "fi\n"
        f'exec npx -y {npm_pkg} "$@"\n',
        encoding="utf-8",
    )
    _make_executable(shim)
    return shim


def _write_gdcli_shims(bin_dir: Path, main_js: Path, *, windows: bool | None = None) -> list[Path]:
    use_win = is_windows() if windows is None else windows
    bin_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for name in ("gd", "gdcli"):
        if use_win:
            shim = bin_dir / f"{name}.cmd"
            shim.write_text(
                f'@echo off\r\nnode "{main_js}" %*\r\n',
                encoding="utf-8",
            )
        else:
            shim = bin_dir / name
            shim.write_text(
                f'#!/usr/bin/env sh\nexec node "{main_js}" "$@"\n',
                encoding="utf-8",
            )
            _make_executable(shim)
        written.append(shim)
    return written


def _copy_binary_from_dir(src_dir: Path, dst_bin_dir: Path, stem: str, *, force: bool) -> dict[str, Any]:
    candidates = [exe_name(stem), stem]
    if is_windows():
        candidates.extend([f"{stem}.cmd", f"{stem}.bat"])
    src: Path | None = None
    for cand in candidates:
        p = src_dir / cand
        if p.is_file():
            src = p.resolve()
            break
    if src is None:
        raise FileNotFoundError(f"Binary {stem!r} not found inside {src_dir}")
    dst_name = src.name if src.suffix.lower() in (".exe", ".cmd", ".bat") else exe_name(stem)
    dst = dst_bin_dir / dst_name
    dst_bin_dir.mkdir(parents=True, exist_ok=True)
    if dst.exists() and not force and sha256_file(dst) == sha256_file(src):
        return {
            "binary": stem,
            "path": str(dst),
            "sha256": sha256_file(dst),
            "status": "up_to_date",
        }
    shutil.copy2(src, dst)
    _make_executable(dst)
    return {
        "binary": stem,
        "path": str(dst),
        "sha256": sha256_file(dst),
        "status": "installed",
        "source": str(src),
    }


def _archive_ext(triple: str) -> str:
    return "zip" if "windows" in triple else "tar.gz"


def _install_from_source(
    repo_key: str,
    meta: dict[str, Any],
    src_root: Path,
    dst_bin_dir: Path,
    *,
    jobs: int = 4,
) -> list[dict[str, Any]]:
    url = str(meta["url"])
    commit = str(meta["commit"])
    bins = [str(b) for b in meta.get("cargo_bins", [repo_key])]
    rdir = src_root / repo_key
    if not (rdir / ".git").exists():
        subprocess.run(
            ["git", "clone", "--depth", "1", url, str(rdir)],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    head = subprocess.run(
        ["git", "-C", str(rdir), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout.strip()
    if head != commit:
        subprocess.run(
            ["git", "-C", str(rdir), "fetch", "--depth", "1", "origin", commit],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        subprocess.run(
            ["git", "-C", str(rdir), "checkout", "--detach", commit],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    cmd = ["cargo", "build", "--manifest-path", str(rdir / "Cargo.toml"), "--release", "-j", str(jobs)]
    for b in bins:
        cmd.extend(["--bin", b])
    subprocess.run(cmd, check=True)
    installed: list[dict[str, Any]] = []
    rel_dir = rdir / "target" / "release"
    for b in bins:
        info = _copy_binary_from_dir(rel_dir, dst_bin_dir, b, force=True)
        info["license"] = meta.get("license")
        info["commit"] = commit
        info["verified"] = True
        installed.append(info)
    return installed


def _load_installed_manifest(path: Path) -> dict[str, Any]:
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            pass
    return {"schema": "sdc.installed/v1", "items": {}}


def _save_installed_manifest(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _path_contains(directory: Path) -> bool:
    target = str(directory.resolve()).rstrip("/\\").lower() if is_windows() else str(directory.resolve()).rstrip("/")
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if not entry:
            continue
        try:
            norm = str(Path(entry).expanduser().resolve()).rstrip("/\\")
        except OSError:
            norm = entry.rstrip("/\\")
        if (norm.lower() if is_windows() else norm) == target:
            return True
    return False


def run_setup(
    *,
    bin_dir: Path | None = None,
    workers: tuple[str, ...] = PERMISSIVE_WORKERS,
    sculta_mode: ScultaMode = "native",
    from_source: bool = False,
    local_bin_dir: Path | None = None,
    release_repo: str | None = None,
    release_tag: str | None = None,
    with_gdcli: bool = False,
    with_godot_templates: bool = False,
    skip_npm_install: bool = False,
    allow_unverified: bool = False,
    jobs: int = 4,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Install/update pinned SDC Game Engine workers & optional integrations."""
    lock = load_bundled_lock()
    dist_cfg = lock.get("distribution", {})
    repos_lock = lock.get("repos", {})

    repo_slug = (
        release_repo
        or os.environ.get("SDC_RELEASE_REPO", "").strip()
        or str(dist_cfg.get("default_release_repo", DEFAULT_RELEASE_REPO))
    )
    tag = (
        release_tag
        or os.environ.get("SDC_RELEASE_TAG", "").strip()
        or str(dist_cfg.get("default_release_tag", DEFAULT_RELEASE_TAG))
    )
    triple = target_triple()
    ext = _archive_ext(triple)
    target_bin = (bin_dir or sdc_bin_dir()).expanduser().resolve()
    home = target_bin.parent if bin_dir is not None else sdc_home_dir()
    node_dir = home / "node" if bin_dir is not None else sdc_node_dir()
    cache_dir = home / "cache" if bin_dir is not None else sdc_cache_dir()
    manifest_path = home / "installed.json"

    base_url = f"https://github.com/{repo_slug}/releases/download/{tag}"
    perm_archive = f"sdc-workers-permissive-{triple}.{ext}"
    sculta_ver = str(repos_lock.get("sculta", {}).get("version", "0.4.6"))
    sculta_archive = f"sculta-{sculta_ver}-{triple}-gpl3.{ext}"
    sculta_src_url = f"{base_url}/sculta-{sculta_ver}-src-gpl3.tar.gz"
    sculta_npm_pkg = str(dist_cfg.get("sculta_npm_package", f"sculta-3d@{sculta_ver}"))
    gdcli_npm_pkg = str(dist_cfg.get("gdcli_npm_package", "@spardanviro/gdcli@0.4.2"))

    notices: list[str] = []
    if sculta_mode in ("native", "wasm", "source"):
        notices.append(GPL_SCULTA_NOTICE)

    actions: list[dict[str, Any]] = []
    selected_workers = [w.strip() for w in workers if w.strip()]
    for w in selected_workers:
        if w not in PERMISSIVE_WORKERS:
            raise ValueError(f"Unknown permissive worker {w!r}; expected subset of {PERMISSIVE_WORKERS}")

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "target_triple": triple,
            "bin_dir": str(target_bin),
            "release_repo": repo_slug,
            "release_tag": tag,
            "permissive_workers": selected_workers,
            "permissive_archive_url": f"{base_url}/{perm_archive}",
            "sculta_mode": sculta_mode,
            "sculta_archive_url": f"{base_url}/{sculta_archive}" if sculta_mode == "native" else None,
            "sculta_source_url": sculta_src_url if sculta_mode == "native" else None,
            "sculta_npm_package": sculta_npm_pkg if sculta_mode == "wasm" else None,
            "with_gdcli": with_gdcli,
            "gdcli_npm_package": gdcli_npm_pkg if with_gdcli else None,
            "with_godot_templates": with_godot_templates,
            "godot_templates_dir": str(
                godot_export_templates_dir(
                    str(lock.get("godot", {}).get("export_templates", {}).get("version_dir", "4.7.2.stable"))
                )
            ),
            "local_bin_dir": str(local_bin_dir) if local_bin_dir else None,
            "from_source": from_source,
            "on_path": _path_contains(target_bin),
            "notices": notices,
        }

    installed_doc = _load_installed_manifest(manifest_path)
    items: dict[str, Any] = installed_doc.setdefault("items", {})
    now_utc = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    # Fetch release SHA256SUMS.txt once if downloading remote prebuilt archives.
    checksums: dict[str, str] = {
        str(k): str(v).lower() for k, v in dist_cfg.get("checksums", {}).items()
    }
    needs_remote_sums = (
        local_bin_dir is None
        and not from_source
        and (bool(selected_workers) or sculta_mode == "native")
    )
    if needs_remote_sums:
        sums_txt = _fetch_text_optional(f"{base_url}/SHA256SUMS.txt")
        if sums_txt:
            checksums.update(parse_sha256sums(sums_txt))

    # 1. Permissive Rust workers (`hullyeah`, `bonedry`, `jolteon` — MIT / Apache-2.0)
    if selected_workers:
        if local_bin_dir is not None:
            lbd = local_bin_dir.expanduser().resolve()
            for w in selected_workers:
                meta = repos_lock.get(w, {})
                for b in meta.get("cargo_bins", [w]):
                    if (lbd / exe_name(b)).is_file() or (lbd / b).is_file():
                        rec = _copy_binary_from_dir(lbd, target_bin, b, force=force)
                        rec.update(
                            {
                                "license": meta.get("license", "MIT OR Apache-2.0"),
                                "isolation": "subprocess",
                                "commit": meta.get("commit"),
                                "installed_utc": now_utc,
                            }
                        )
                        items[b] = rec
                        actions.append(rec)
                    elif b == w:
                        raise FileNotFoundError(f"Required worker {b!r} not found in {lbd}")
        elif from_source:
            src_root = cache_dir / "src"
            src_root.mkdir(parents=True, exist_ok=True)
            for w in selected_workers:
                recs = _install_from_source(w, repos_lock[w], src_root, target_bin, jobs=jobs)
                for r in recs:
                    r["installed_utc"] = now_utc
                    items[r["binary"]] = r
                    actions.append(r)
        else:
            with tempfile.TemporaryDirectory(prefix="sdc_perm_") as td:
                tpath = Path(td)
                arc = tpath / perm_archive
                _download_file(f"{base_url}/{perm_archive}", arc)
                vinfo = verify_file_sha256(
                    arc, checksums.get(perm_archive), allow_unverified=allow_unverified
                )
                ext_dir = tpath / "out"
                extracted = safe_extract_archive(arc, ext_dir)
                by_stem = {p.stem.lower(): p for p in extracted if p.is_file()}
                for w in selected_workers:
                    meta = repos_lock.get(w, {})
                    for b in meta.get("cargo_bins", [w]):
                        src_bin = by_stem.get(b.lower())
                        if src_bin is None:
                            if b == w:
                                raise FileNotFoundError(f"{perm_archive} missing expected binary {b!r}")
                            continue
                        rec = _copy_binary_from_dir(src_bin.parent, target_bin, b, force=True)
                        rec.update(
                            {
                                "license": meta.get("license", "MIT OR Apache-2.0"),
                                "isolation": "subprocess",
                                "archive": perm_archive,
                                "archive_sha256": vinfo["sha256"],
                                "verified": vinfo["verified"],
                                "commit": meta.get("commit"),
                                "installed_utc": now_utc,
                            }
                        )
                        items[b] = rec
                        actions.append(rec)

    # 2. Separate GPL-3.0-or-later `sculta` (strict out-of-process isolation)
    sc_meta = repos_lock.get("sculta", {})
    if sculta_mode == "native":
        if local_bin_dir is not None:
            lbd = local_bin_dir.expanduser().resolve()
            for b in sc_meta.get("cargo_bins", ["sculta"]):
                if (lbd / exe_name(b)).is_file() or (lbd / b).is_file():
                    rec = _copy_binary_from_dir(lbd, target_bin, b, force=force)
                    rec.update(
                        {
                            "license": "GPL-3.0-or-later",
                            "isolation": "subprocess_only",
                            "upstream_url": sc_meta.get("url"),
                            "commit": sc_meta.get("commit"),
                            "installed_utc": now_utc,
                        }
                    )
                    items[b] = rec
                    actions.append(rec)
                elif b == "sculta":
                    raise FileNotFoundError(f"Required binary 'sculta' not found in {lbd}")
        else:
            with tempfile.TemporaryDirectory(prefix="sdc_sculta_gpl_") as td:
                tpath = Path(td)
                arc = tpath / sculta_archive
                _download_file(f"{base_url}/{sculta_archive}", arc)
                vinfo = verify_file_sha256(
                    arc, checksums.get(sculta_archive), allow_unverified=allow_unverified
                )
                ext_dir = tpath / "out"
                extracted = safe_extract_archive(arc, ext_dir)
                by_stem = {p.stem.lower(): p for p in extracted if p.is_file()}
                for b in sc_meta.get("cargo_bins", ["sculta"]):
                    src_bin = by_stem.get(b.lower())
                    if src_bin is None:
                        if b == "sculta":
                            raise FileNotFoundError(f"{sculta_archive} missing expected binary 'sculta'")
                        continue
                    rec = _copy_binary_from_dir(src_bin.parent, target_bin, b, force=True)
                    rec.update(
                        {
                            "license": "GPL-3.0-or-later",
                            "isolation": "subprocess_only",
                            "archive": sculta_archive,
                            "archive_sha256": vinfo["sha256"],
                            "verified": vinfo["verified"],
                            "corresponding_source_url": sculta_src_url,
                            "upstream_url": sc_meta.get("url"),
                            "commit": sc_meta.get("commit"),
                            "installed_utc": now_utc,
                        }
                    )
                    items[b] = rec
                    actions.append(rec)
    elif sculta_mode == "wasm":
        if not skip_npm_install:
            npm = shutil.which("npm")
            if not npm:
                raise FileNotFoundError("`npm` not found on PATH; required for `--sculta-mode wasm`.")
            node_dir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [npm, "--prefix", str(node_dir), "install", "--ignore-scripts", "--no-audit", "--no-fund", sculta_npm_pkg],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip().splitlines()
                tail = " | ".join(detail[-3:]) if detail else f"exit={proc.returncode}"
                raise RuntimeError(f"npm install {sculta_npm_pkg} failed (exit={proc.returncode}): {tail}")
        shim = _write_wasm_sculta_shim(target_bin, node_dir, sculta_npm_pkg)
        rec = {
            "binary": "sculta",
            "mode": "wasm_shim",
            "npm_package": sculta_npm_pkg,
            "path": str(shim),
            "sha256": sha256_file(shim),
            "license": "GPL-3.0-or-later",
            "isolation": "subprocess_only",
            "upstream_url": sc_meta.get("url"),
            "status": "installed",
            "installed_utc": now_utc,
        }
        items["sculta"] = rec
        actions.append(rec)
    elif sculta_mode == "source":
        src_root = cache_dir / "src"
        src_root.mkdir(parents=True, exist_ok=True)
        recs = _install_from_source("sculta", sc_meta, src_root, target_bin, jobs=jobs)
        for r in recs:
            r["isolation"] = "subprocess_only"
            r["installed_utc"] = now_utc
            items[r["binary"]] = r
            actions.append(r)

    # 3. Optional `@spardanviro/gdcli` live editor bridge (`Apache-2.0`)
    if with_gdcli:
        local_gd = (
            local_bin_dir.expanduser().resolve() / exe_name("gd")
            if local_bin_dir is not None
            else None
        )
        if local_bin_dir is not None and (
            (local_bin_dir.expanduser().resolve() / "gd").is_file()
            or (local_gd and local_gd.is_file())
        ):
            lbd = local_bin_dir.expanduser().resolve()
            resolved_gd = (lbd / "gd").resolve() if (lbd / "gd").exists() else (lbd / exe_name("gd")).resolve()
            if resolved_gd.suffix.lower() == ".js":
                shims = _write_gdcli_shims(target_bin, resolved_gd)
                rec = {
                    "binary": "gd",
                    "path": str(shims[0]),
                    "target_js": str(resolved_gd),
                    "license": "Apache-2.0",
                    "status": "installed",
                    "installed_utc": now_utc,
                }
            else:
                rec = _copy_binary_from_dir(lbd, target_bin, "gd", force=force)
                rec["license"] = "Apache-2.0"
                rec["installed_utc"] = now_utc
            items["gd"] = rec
            actions.append(rec)
        else:
            npm = shutil.which("npm")
            if not npm:
                raise FileNotFoundError("`npm` not found on PATH; required for `--with-gdcli`.")
            node_dir.mkdir(parents=True, exist_ok=True)
            proc = subprocess.run(
                [npm, "--prefix", str(node_dir), "install", "--ignore-scripts", "--no-audit", "--no-fund", gdcli_npm_pkg],
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip().splitlines()
                tail = " | ".join(detail[-3:]) if detail else f"exit={proc.returncode}"
                raise RuntimeError(f"npm install {gdcli_npm_pkg} failed (exit={proc.returncode}): {tail}")
            main_js = node_dir / "node_modules" / "@spardanviro" / "gdcli" / "dist" / "main.js"
            if not main_js.is_file():
                raise FileNotFoundError(f"Expected gdcli entrypoint missing after npm install: {main_js}")
            shims = _write_gdcli_shims(target_bin, main_js)
            rec = {
                "binary": "gd",
                "npm_package": gdcli_npm_pkg,
                "path": str(shims[0]),
                "license": "Apache-2.0",
                "status": "installed",
                "installed_utc": now_utc,
            }
            items["gd"] = rec
            actions.append(rec)

    # 4. Optional Godot 4.7.2-stable export templates -> OS-correct path
    if with_godot_templates:
        tpl_meta = lock.get("godot", {}).get("export_templates", {})
        ver_dir = str(tpl_meta.get("version_dir", "4.7.2.stable"))
        tpl_url = str(tpl_meta["url"])
        tpl_dest = godot_export_templates_dir(ver_dir)
        if tpl_dest.is_dir() and any(tpl_dest.iterdir()) and not force:
            rec = {
                "binary": "godot_export_templates",
                "path": str(tpl_dest),
                "version_dir": ver_dir,
                "status": "up_to_date",
                "installed_utc": now_utc,
            }
        else:
            with tempfile.TemporaryDirectory(prefix="sdc_godot_tpl_") as td:
                tpath = Path(td)
                tpz = tpath / str(tpl_meta.get("filename", f"Godot_v{ver_dir}_export_templates.tpz"))
                size_b = _download_file(tpl_url, tpz, timeout_s=900)
                tpz_sha = sha256_file(tpz)
                ext_dir = tpath / "extract"
                safe_extract_archive(tpz, ext_dir)
                src_templates = ext_dir / "templates" if (ext_dir / "templates").is_dir() else ext_dir
                tpl_dest.mkdir(parents=True, exist_ok=True)
                count = 0
                for item in src_templates.iterdir():
                    dst_item = tpl_dest / item.name
                    if dst_item.is_dir():
                        shutil.rmtree(dst_item)
                    elif dst_item.exists():
                        dst_item.unlink()
                    shutil.move(str(item), str(dst_item))
                    count += 1
            rec = {
                "binary": "godot_export_templates",
                "path": str(tpl_dest),
                "version_dir": ver_dir,
                "archive_bytes": size_b,
                "archive_sha256": tpz_sha,
                "files_installed": count,
                "license": "MIT",
                "status": "installed",
                "installed_utc": now_utc,
            }
        items["godot_export_templates"] = rec
        actions.append(rec)

    installed_doc["updated_utc"] = now_utc
    installed_doc["target_triple"] = triple
    installed_doc["bin_dir"] = str(target_bin)
    _save_installed_manifest(manifest_path, installed_doc)

    on_path = _path_contains(target_bin)
    path_hint = None
    if not on_path:
        if is_windows():
            path_hint = f'setx PATH "%PATH%;{target_bin}"'
        else:
            path_hint = f'export PATH="{target_bin}:$PATH"'

    return {
        "ok": True,
        "dry_run": False,
        "target_triple": triple,
        "bin_dir": str(target_bin),
        "manifest_path": str(manifest_path),
        "actions": actions,
        "on_path": on_path,
        "path_hint": path_hint,
        "notices": notices,
    }
