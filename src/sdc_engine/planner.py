"""Clean-room MIT content-addressed SHA-256 DAG planner with atomic rollback.

Manages per-asset build workspaces under `<artifacts_dir>/<asset_id>/`:
  - `state.json`                 Active revision pointer, optimistic lock counter, history
  - `current -> r<N>`            Symlink pointing to the active verified revision
  - `cache/<stage>/<sha24>/`     Immutable content-addressed stage outputs + digests
  - `r<N>/`                      Complete, inspectable revision snapshot + `receipt.json`
  - `failed/r<N>_<ts>/`          Preserved failed staging dir + `error.json` (active unchanged!)

No code in this module is copied from GPL-licensed repositories; `sculta` and
opt-in Tier-2 `blender` execute strictly as external OS subprocesses.
"""

from __future__ import annotations

import contextlib
import copy
import datetime as dt
import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from sdc_engine.config import ToolchainConfig
from sdc_engine.glb.splice import splice_asset
from sdc_engine.glb.verify import verify_godot_glb
from sdc_engine.platform_paths import is_junction_path, is_windows, safe_replace_dir
from sdc_engine.schema import AssetManifest
from sdc_engine.workers.blender_cycles import PAYLOAD_SCRIPT as CYCLES_PAYLOAD
from sdc_engine.workers.blender_cycles import bake_tier2_cycles
from sdc_engine.workers.bonedry import build_all_clips
from sdc_engine.workers.hullyeah import condition_hullyeah
from sdc_engine.workers.jolteon import render_jolteon
from sdc_engine.workers.sculta import eval_sculta

CACHE_SCHEMA = "sdc.cache/v1"
RECEIPT_SCHEMA = "sdc.receipt/v1"
CURRENT_POINTER_SCHEMA = "sdc.current/v1"
VALID_GOALS = ("cad", "visual", "hero_bake", "motion", "godot_glb", "preview")
DEFAULT_GOALS = ("godot_glb", "preview")
VALID_TIERS = ("fast", "hero")


class RevisionConflictError(RuntimeError):
    """Raised when `expected_revision` does not match the committed asset revision."""


class BuildStageError(RuntimeError):
    """Raised when a DAG stage fails; records the preserved `failed/` directory."""

    def __init__(self, stage: str, message: str, *, failed_dir: Path, active_revision: int) -> None:
        super().__init__(f"Stage {stage!r} failed (active revision kept at r{active_revision}): {message}")
        self.stage = stage
        self.failed_dir = failed_dir
        self.active_revision = active_revision


@dataclass(frozen=True)
class BuildRequest:
    asset: str | Path
    goals: tuple[str, ...] = DEFAULT_GOALS
    tier: Literal["fast", "hero"] = "fast"
    mode: Literal["flat", "skeleton"] | None = None
    bake_res: int | None = None
    ao_mode: Literal["sdf", "raytrace"] | None = None
    explode_ao: bool | None = None
    max_hulls: int | None = None
    hero_res: int = 2048
    hero_downsample: int = 0
    hero_spp: int = 24
    hero_bevel_radius: float = 0.004
    hero_isolate_ao: bool = True
    preview_res: str = "640x640"
    preview_mode: str = "fast"
    preview_sheet: str | None = "4view"
    preview_tone: str = "agx"
    preview_env: str = "studio_3point"
    plan_only: bool = False
    refresh: bool = False
    expected_revision: int | None = None
    out_glb: Path | None = None
    geometry_override: str | None = None
    detail_hi_override: str | None = None
    manifest_patch: dict[str, Any] = field(default_factory=dict)


def _utc_now() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _utc_slug() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_json(obj: Any) -> str:
    blob = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp.{os.getpid()}")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n", "utf-8")
    os.replace(tmp, path)


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _tool_signature(exe: Path | None, lock_commit: str = "") -> str:
    if exe is None:
        return f"missing:{lock_commit}"
    try:
        st = exe.resolve().stat()
        return f"{exe.name}:{st.st_size}:{int(st.st_mtime)}:{lock_commit[:12]}"
    except OSError:
        return f"{exe.name}:{lock_commit[:12]}"


def resolve_stage_order(
    goals: tuple[str, ...],
    *,
    tier: Literal["fast", "hero"],
    kind: Literal["static", "articulated"],
) -> list[str]:
    """Backward-chain requested `goals` into a deterministic topological stage list."""
    if not goals:
        raise ValueError("At least one goal must be specified")
    for g in goals:
        if g not in VALID_GOALS:
            raise ValueError(f"Unknown goal {g!r}; valid goals are {VALID_GOALS}")
    if tier not in VALID_TIERS:
        raise ValueError(f"Unknown tier {tier!r}; valid tiers are {VALID_TIERS}")

    visual_parent = "hero_bake" if tier == "hero" else "visual"
    deps: dict[str, tuple[str, ...]] = {
        "cad": (),
        "visual": ("cad",),
        "hero_bake": ("cad", "visual"),
        "motion": ("visual",),
        "godot_glb": (visual_parent, "motion") if kind == "articulated" else (visual_parent,),
        "preview": (visual_parent,),
    }
    ordered: list[str] = []
    seen: set[str] = set()

    def visit(stage: str) -> None:
        if stage in seen:
            return
        if stage == "motion" and kind == "static":
            return
        for dep in deps[stage]:
            visit(dep)
        seen.add(stage)
        ordered.append(stage)

    for g in goals:
        visit(g)
    return ordered


class AssetPlanner:
    """Content-addressed, revisioned DAG builder for SDC asset bundles."""

    def __init__(self, config: ToolchainConfig | None = None, artifacts_dir: Path | None = None) -> None:
        self.cfg = config or ToolchainConfig.discover()
        self.artifacts_dir = (artifacts_dir or self.cfg.artifacts_dir).resolve()

    def resolve_asset_dir(self, asset: str | Path) -> Path:
        raw = Path(asset)
        if raw.is_dir() and (raw / "manifest.json").is_file():
            return raw.resolve()
        candidate = (self.cfg.root / "assets" / str(asset)).resolve()
        if candidate.is_dir() and (candidate / "manifest.json").is_file():
            return candidate
        raise FileNotFoundError(
            f"Asset bundle {asset!r} not found (expected directory containing manifest.json "
            f"at {raw} or {candidate})"
        )

    def workspace_dir(self, asset_id: str) -> Path:
        return self.artifacts_dir / asset_id

    def _state_path(self, asset_id: str) -> Path:
        return self.workspace_dir(asset_id) / "state.json"

    def load_state(self, asset_id: str) -> dict[str, Any]:
        sp = self._state_path(asset_id)
        if not sp.is_file():
            return {
                "asset": asset_id,
                "current_revision": 0,
                "last_allocated_revision": 0,
                "revisions": [],
                "history": [],
                "failed": [],
            }
        return json.loads(sp.read_text("utf-8"))

    def _update_current_pointer(self, asset_id: str, rev: int) -> str:
        """Atomically persist `current.json` and update best-effort `current` symlink.

        Works on Windows 11 without Developer Mode (never fails with WinError 1314).
        Returns `"symlink"` when `current -> r<rev>` was updated, else `"json_only"`.
        """
        ws = self.workspace_dir(asset_id)
        ws.mkdir(parents=True, exist_ok=True)
        link = ws / "current"
        tmp_link = ws / f".current.tmp.{os.getpid()}"
        target_name = f"r{rev}"
        pointer_mode = "json_only"

        try:
            if is_windows():
                # Windows `os.replace` raises WinError 5 when overwriting an existing dir symlink.
                if link.is_symlink():
                    link.unlink()
                elif is_junction_path(link):
                    os.rmdir(link)
                os.symlink(target_name, link, target_is_directory=True)
            else:
                if tmp_link.is_symlink() or tmp_link.exists():
                    tmp_link.unlink()
                os.symlink(target_name, tmp_link, target_is_directory=True)
                os.replace(tmp_link, link)
            pointer_mode = "symlink"
        except (OSError, NotImplementedError):
            if tmp_link.is_symlink():
                with contextlib.suppress(OSError):
                    tmp_link.unlink()
            pointer_mode = "json_only"

        _atomic_write_json(
            ws / "current.json",
            {
                "schema": CURRENT_POINTER_SCHEMA,
                "asset": asset_id,
                "revision": rev,
                "dir": target_name,
                "pointer_mode": pointer_mode,
                "updated_utc": _utc_now(),
            },
        )
        return pointer_mode

    def resolve_current_dir(self, asset_id: str) -> Path | None:
        """Resolve the active revision directory cross-platform (symlink-free safe)."""
        ws = self.workspace_dir(asset_id)
        cjson = ws / "current.json"
        if cjson.is_file():
            try:
                data = json.loads(cjson.read_text(encoding="utf-8"))
                dname = str(data.get("dir", ""))
                if dname:
                    cand = (ws / dname).resolve()
                    if cand.is_dir():
                        return cand
            except (json.JSONDecodeError, OSError):
                pass
        state = self.load_state(asset_id)
        cur = int(state.get("current_revision", 0))
        if cur > 0:
            cand = (ws / f"r{cur}").resolve()
            if cand.is_dir():
                return cand
        link = ws / "current"
        if link.is_symlink() or link.is_dir():
            cand = link.resolve()
            if cand.is_dir():
                return cand
        return None

    def _cache_dir(self, asset_id: str, stage: str, cache_key: str) -> Path:
        return self.workspace_dir(asset_id) / "cache" / stage / cache_key[:24]

    def _try_cache_hit(
        self, asset_id: str, stage: str, cache_key: str
    ) -> dict[str, Any] | None:
        cdir = self._cache_dir(asset_id, stage, cache_key)
        meta_path = cdir / "stage_meta.json"
        if not meta_path.is_file():
            return None
        try:
            meta = json.loads(meta_path.read_text("utf-8"))
        except json.JSONDecodeError:
            return None
        if meta.get("cache_key") != cache_key or meta.get("schema") != CACHE_SCHEMA:
            return None
        files_root = cdir / "files"
        file_digests = meta.get("file_sha256", {})
        for rel_path, expected_hex in file_digests.items():
            fpath = files_root / rel_path
            if not fpath.is_file() or sha256_file(fpath) != expected_hex:
                return None
        return meta

    def _materialize_cache(
        self, asset_id: str, stage: str, cache_key: str, meta: dict[str, Any], stage_root: Path
    ) -> dict[str, str]:
        files_root = self._cache_dir(asset_id, stage, cache_key) / "files"
        for rel_path in meta.get("file_sha256", {}):
            _link_or_copy(files_root / rel_path, stage_root / rel_path)
        return {slot: str(stage_root / rel) for slot, rel in meta.get("files", {}).items()}

    def _store_cache(
        self,
        asset_id: str,
        stage: str,
        cache_key: str,
        stage_root: Path,
        slot_rel_paths: dict[str, str],
        extra_rel_paths: list[str],
        metrics: dict[str, Any],
    ) -> dict[str, str]:
        cdir = self._cache_dir(asset_id, stage, cache_key)
        tmp_dir = cdir.parent / f".tmp_{cache_key[:24]}_{os.getpid()}"
        if tmp_dir.exists():
            shutil.move(str(tmp_dir), str(self.artifacts_dir / "_trash" / f"tmp_{_utc_slug()}_{os.getpid()}"))
        files_root = tmp_dir / "files"
        files_root.mkdir(parents=True, exist_ok=True)

        all_rels = sorted(set(slot_rel_paths.values()) | set(extra_rel_paths))
        digests: dict[str, str] = {}
        for rel in all_rels:
            src = stage_root / rel
            if not src.is_file():
                raise FileNotFoundError(f"Stage {stage!r} declared missing output {rel!r}")
            digests[rel] = sha256_file(src)
            _link_or_copy(src, files_root / rel)

        meta = {
            "schema": CACHE_SCHEMA,
            "stage": stage,
            "cache_key": cache_key,
            "created_utc": _utc_now(),
            "files": slot_rel_paths,
            "file_sha256": digests,
            "metrics": metrics,
        }
        _atomic_write_json(tmp_dir / "stage_meta.json", meta)
        cdir.parent.mkdir(parents=True, exist_ok=True)
        if cdir.exists():
            # Another run populated the exact same content-addressed key; park temp safely.
            trash = self.artifacts_dir / "_trash"
            trash.mkdir(parents=True, exist_ok=True)
            shutil.move(str(tmp_dir), str(trash / f"dup_{cache_key[:12]}_{os.getpid()}"))
        else:
            safe_replace_dir(tmp_dir, cdir)
        return digests

    def build(self, req: BuildRequest) -> dict[str, Any]:
        t_total = time.perf_counter()
        asset_dir = self.resolve_asset_dir(req.asset)
        raw_manifest = json.loads((asset_dir / "manifest.json").read_text("utf-8"))
        if req.manifest_patch:
            raw_manifest = _deep_merge(raw_manifest, req.manifest_patch)
        manifest = AssetManifest.from_dict(raw_manifest)
        asset_id = manifest.asset

        geo_path = asset_dir / "geometry.sculta"
        if not geo_path.is_file() and req.geometry_override is None:
            raise FileNotFoundError(f"Missing geometry.sculta in {asset_dir}")
        geo_text = req.geometry_override if req.geometry_override is not None else geo_path.read_text("utf-8")

        hi_path = asset_dir / "detail_hi.sculta"
        has_hi = req.detail_hi_override is not None or hi_path.is_file()
        hi_text = (
            req.detail_hi_override
            if req.detail_hi_override is not None
            else (hi_path.read_text("utf-8") if hi_path.is_file() else None)
        )

        # Effective conditioning / mode parameters
        eff_mode = req.mode or manifest.splice_mode
        eff_bake_res = req.bake_res if req.bake_res is not None else manifest.conditioning.bake_res
        eff_ao_mode = req.ao_mode or manifest.conditioning.ao_mode
        eff_explode_ao = (
            req.explode_ao if req.explode_ao is not None else manifest.conditioning.explode_ao
        )
        eff_max_hulls = req.max_hulls if req.max_hulls is not None else manifest.conditioning.max_hulls

        stage_order = resolve_stage_order(req.goals, tier=req.tier, kind=manifest.kind)
        state = self.load_state(asset_id)
        active_rev = int(state["current_revision"])

        if req.expected_revision is not None and active_rev != req.expected_revision:
            raise RevisionConflictError(
                f"Asset {asset_id!r} active revision is r{active_rev}, expected r{req.expected_revision}"
            )

        repos_lock = self.cfg.lock.get("repos", {})
        geo_hash = hashlib.sha256(geo_text.encode("utf-8")).hexdigest()
        hi_hash = hashlib.sha256(hi_text.encode("utf-8")).hexdigest() if hi_text is not None else None
        manifest_hash = sha256_json(raw_manifest)
        cycles_payload_hash = sha256_file(CYCLES_PAYLOAD) if CYCLES_PAYLOAD.is_file() else "missing"

        # Pre-compute stage parameter payloads for deterministic SHA-256 keys.
        cad_key = sha256_json(
            {
                "schema": CACHE_SCHEMA,
                "stage": "cad",
                "tool": _tool_signature(self.cfg.sculta, repos_lock.get("sculta", {}).get("commit", "")),
                "geo_sha256": geo_hash,
                "hi_sha256": hi_hash,
                "profile": "mechanical",
                "strict": True,
            }
        )
        visual_params = {
            "bake_res": eff_bake_res,
            "ao_mode": eff_ao_mode,
            "explode_ao": eff_explode_ao,
            "max_hulls": eff_max_hulls,
            "lod_ratios": list(manifest.conditioning.lod_ratios),
            "strict": True,
            "quantized": False,
        }
        hero_params = {
            "res": req.hero_res,
            "downsample": req.hero_downsample,
            "spp": req.hero_spp,
            "bevel_radius": req.hero_bevel_radius,
            "isolate_ao": req.hero_isolate_ao and manifest.kind == "articulated",
            "payload_sha256": cycles_payload_hash,
            "has_hi": has_hi,
        }
        motion_params = {
            "strict": True,
            "locked_joints": True,
            "swept_collision": True,
            "root_link": manifest.root_link,
            "density": manifest.conditioning.density_kg_m3,
            "joints": raw_manifest.get("joints", {}),
            "pistons": raw_manifest.get("pistons", []),
            "params": raw_manifest.get("params", {}),
            "cycles": raw_manifest.get("cycles", {}),
            "contact_exclude": raw_manifest.get("contact_exclude", []),
        }
        splice_params = {
            "mode": eff_mode,
            "tier": req.tier,
            "keep_ao": bool(eff_explode_ao or req.tier == "hero" or manifest.kind == "static"),
            "collision_suffix": "-convcolonly",
            "manifest_sha256": manifest_hash,
        }
        preview_params = {
            "tier": req.tier,
            "res": req.preview_res,
            "mode": req.preview_mode,
            "sheet": req.preview_sheet,
            "tone": req.preview_tone,
            "env": req.preview_env,
            "strict": True,
        }

        if req.plan_only:
            predicted: list[dict[str, Any]] = []
            prev_hit: dict[str, dict[str, Any] | None] = {}
            for st in stage_order:
                key: str | None = None
                if st == "cad":
                    key = cad_key
                elif st == "visual" and prev_hit.get("cad") is not None:
                    key = self._key_visual(prev_hit["cad"], visual_params, repos_lock)
                elif st == "hero_bake" and prev_hit.get("cad") and prev_hit.get("visual"):
                    key = self._key_hero(prev_hit["cad"], prev_hit["visual"], hero_params)
                elif st == "motion" and prev_hit.get("visual"):
                    key = self._key_motion(prev_hit["visual"], motion_params, repos_lock)
                elif st == "godot_glb":
                    v_meta = prev_hit.get("hero_bake" if req.tier == "hero" else "visual")
                    m_meta = prev_hit.get("motion") if manifest.kind == "articulated" else {"file_sha256": {}}
                    if v_meta and m_meta is not None:
                        key = self._key_splice(v_meta, m_meta, splice_params)
                elif st == "preview":
                    v_meta = prev_hit.get("hero_bake" if req.tier == "hero" else "visual")
                    if v_meta:
                        key = self._key_preview(v_meta, preview_params, repos_lock)
                hit_meta = None if (req.refresh or key is None) else self._try_cache_hit(asset_id, st, key)
                prev_hit[st] = hit_meta
                predicted.append(
                    {
                        "stage": st,
                        "action": "cache_hit" if hit_meta else "run",
                        "cache_key": key[:16] if key else "depends_on_unbuilt",
                    }
                )
            return {
                "schema": RECEIPT_SCHEMA,
                "plan_only": True,
                "asset": asset_id,
                "kind": manifest.kind,
                "tier": req.tier,
                "mode": eff_mode,
                "active_revision": active_rev,
                "goals": list(req.goals),
                "stages": predicted,
            }

        ws = self.workspace_dir(asset_id)
        ws.mkdir(parents=True, exist_ok=True)
        next_rev = max(int(state["last_allocated_revision"]), active_rev) + 1
        staging = ws / f"_staging_r{next_rev}_{os.getpid()}"
        staging.mkdir(parents=True, exist_ok=True)

        # Save exact inputs snapshot inside staging so every revision is 100% reproducible.
        inputs_dir = staging / "inputs"
        inputs_dir.mkdir(parents=True, exist_ok=True)
        staged_geo = inputs_dir / "geometry.sculta"
        staged_geo.write_text(geo_text, "utf-8")
        staged_hi: Path | None = None
        if hi_text is not None:
            staged_hi = inputs_dir / "detail_hi.sculta"
            staged_hi.write_text(hi_text, "utf-8")
        (inputs_dir / "manifest.json").write_text(json.dumps(raw_manifest, indent=2) + "\n", "utf-8")

        stage_metas: dict[str, dict[str, Any]] = {}
        stage_receipts: dict[str, Any] = {}
        ran_stages: list[str] = []
        cached_stages: list[str] = []
        current_stage = "init"

        try:
            for st in stage_order:
                current_stage = st
                if st == "cad":
                    key = cad_key
                    hit = None if req.refresh else self._try_cache_hit(asset_id, st, key)
                    if hit:
                        outs = self._materialize_cache(asset_id, st, key, hit, staging)
                        stage_metas[st] = hit
                        stage_receipts[st] = _mk_stage_receipt(st, key, True, 0.0, outs, hit["metrics"])
                        cached_stages.append(st)
                    else:
                        r_lo = eval_sculta(
                            self.cfg.require("sculta"),
                            staged_geo,
                            staging / "01_cad.glb",
                            render_png=staging / "01_sculta_quad.png",
                            draw_svg=staging / "01_blueprint.svg",
                            report_json=staging / "01_sculta_report.json",
                        )
                        slots = {
                            "glb": "01_cad.glb",
                            "quad_png": "01_sculta_quad.png",
                            "blueprint_svg": "01_blueprint.svg",
                            "report_json": "01_sculta_report.json",
                        }
                        metrics = dict(r_lo.metrics)
                        elapsed = r_lo.elapsed_ms
                        if staged_hi is not None:
                            r_hi = eval_sculta(
                                self.cfg.require("sculta"),
                                staged_hi,
                                staging / "01_cad_hi.glb",
                                critique=False,
                                report_json=staging / "01_sculta_hi_report.json",
                            )
                            slots["hi_glb"] = "01_cad_hi.glb"
                            slots["hi_report_json"] = "01_sculta_hi_report.json"
                            metrics["hi_tris"] = r_hi.metrics.get("total_tris")
                            metrics["hi_parts"] = r_hi.metrics.get("parts")
                            elapsed = round(elapsed + r_hi.elapsed_ms, 2)
                        digests = self._store_cache(asset_id, st, key, staging, slots, [], metrics)
                        stage_metas[st] = {"files": slots, "file_sha256": digests, "metrics": metrics}
                        outs = {k: str(staging / v) for k, v in slots.items()}
                        stage_receipts[st] = _mk_stage_receipt(st, key, False, elapsed, outs, metrics)
                        ran_stages.append(st)

                elif st == "visual":
                    key = self._key_visual(stage_metas["cad"], visual_params, repos_lock)
                    hit = None if req.refresh else self._try_cache_hit(asset_id, st, key)
                    if hit:
                        outs = self._materialize_cache(asset_id, st, key, hit, staging)
                        stage_metas[st] = hit
                        stage_receipts[st] = _mk_stage_receipt(st, key, True, 0.0, outs, hit["metrics"])
                        cached_stages.append(st)
                    else:
                        r_hy = condition_hullyeah(
                            self.cfg.require("hullyeah"),
                            staging / "01_cad.glb",
                            staging / "02_visual.glb",
                            bake_res=eff_bake_res,
                            ao_mode=eff_ao_mode,
                            explode_ao=eff_explode_ao,
                            max_hulls=eff_max_hulls,
                            lod_ratios=manifest.conditioning.lod_ratios,
                            render_png=staging / "02_hullyeah_studio.png",
                            report_json=staging / "02_hullyeah_report.json",
                        )
                        slots = {
                            "glb": "02_visual.glb",
                            "studio_png": "02_hullyeah_studio.png",
                            "report_json": "02_hullyeah_report.json",
                        }
                        extras: list[str] = []
                        iso_dir = staging / "_isolated_ao"
                        for dbg_name in ("assembled_rest_ao.png", "composited_isolated_ao.png"):
                            p = iso_dir / dbg_name
                            if p.is_file():
                                rel = f"_isolated_ao/{dbg_name}"
                                extras.append(rel)
                                slots[dbg_name.removesuffix(".png")] = rel
                        digests = self._store_cache(
                            asset_id, st, key, staging, slots, extras, r_hy.metrics
                        )
                        stage_metas[st] = {"files": slots, "file_sha256": digests, "metrics": r_hy.metrics}
                        outs = {k: str(staging / v) for k, v in slots.items()}
                        stage_receipts[st] = _mk_stage_receipt(
                            st, key, False, r_hy.elapsed_ms, outs, r_hy.metrics
                        )
                        ran_stages.append(st)

                elif st == "hero_bake":
                    key = self._key_hero(stage_metas["cad"], stage_metas["visual"], hero_params)
                    hit = None if req.refresh else self._try_cache_hit(asset_id, st, key)
                    if hit:
                        outs = self._materialize_cache(asset_id, st, key, hit, staging)
                        stage_metas[st] = hit
                        stage_receipts[st] = _mk_stage_receipt(st, key, True, 0.0, outs, hit["metrics"])
                        cached_stages.append(st)
                    else:
                        hi_in = staging / "01_cad_hi.glb" if (staging / "01_cad_hi.glb").is_file() else None
                        r_bl = bake_tier2_cycles(
                            self.cfg.require("blender"),
                            staging / "02_visual.glb",
                            staging / "02_visual_hero.glb",
                            staging / "cycles",
                            hi_glb=hi_in,
                            res=req.hero_res,
                            downsample=req.hero_downsample,
                            spp=req.hero_spp,
                            bevel_radius=req.hero_bevel_radius,
                            isolate_ao=bool(hero_params["isolate_ao"]),
                        )
                        slots = {
                            "glb": "02_visual_hero.glb",
                            "basecolor_png": "cycles/cycles_basecolor.png",
                            "orm_png": "cycles/cycles_orm.png",
                            "normal_png": "cycles/cycles_normal.png",
                            "ao_debug_png": "cycles/cycles_isolated_ao.png",
                            "report_json": "cycles/cycles_report.json",
                        }
                        digests = self._store_cache(
                            asset_id, st, key, staging, slots, [], r_bl.metrics
                        )
                        stage_metas[st] = {"files": slots, "file_sha256": digests, "metrics": r_bl.metrics}
                        outs = {k: str(staging / v) for k, v in slots.items()}
                        stage_receipts[st] = _mk_stage_receipt(
                            st, key, False, r_bl.elapsed_ms, outs, r_bl.metrics
                        )
                        ran_stages.append(st)

                elif st == "motion":
                    key = self._key_motion(stage_metas["visual"], motion_params, repos_lock)
                    hit = None if req.refresh else self._try_cache_hit(asset_id, st, key)
                    if hit:
                        outs = self._materialize_cache(asset_id, st, key, hit, staging)
                        stage_metas[st] = hit
                        stage_receipts[st] = _mk_stage_receipt(st, key, True, 0.0, outs, hit["metrics"])
                        cached_stages.append(st)
                    else:
                        mot_dir = staging / "motion"
                        motion_specs, bd_results = build_all_clips(
                            self.cfg.require("bonedry"),
                            staging / "02_visual.glb",
                            manifest,
                            mot_dir,
                        )
                        slots = {}
                        extras = []
                        clip_order: list[dict[str, str]] = []
                        for cname, mpath in motion_specs:
                            rel = str(mpath.relative_to(staging))
                            slots[f"clip:{cname}"] = rel
                            clip_order.append({"name": cname, "rel": rel})
                        for res in bd_results:
                            for sk in ("script", "report_json"):
                                if sk in res.outputs:
                                    extras.append(str(Path(res.outputs[sk]).relative_to(staging)))
                        total_bd_ms = round(sum(r.elapsed_ms for r in bd_results), 2)
                        metrics = {
                            "strict_forced": all(r.metrics.get("strict_forced") for r in bd_results),
                            "clip_count": len(motion_specs),
                            "clip_order": clip_order,
                            "clips": [r.metrics for r in bd_results],
                        }
                        digests = self._store_cache(
                            asset_id, st, key, staging, slots, extras, metrics
                        )
                        stage_metas[st] = {"files": slots, "file_sha256": digests, "metrics": metrics}
                        outs = {k: str(staging / v) for k, v in slots.items()}
                        stage_receipts[st] = _mk_stage_receipt(st, key, False, total_bd_ms, outs, metrics)
                        ran_stages.append(st)

                elif st == "godot_glb":
                    vis_stage = "hero_bake" if req.tier == "hero" else "visual"
                    vis_meta = stage_metas[vis_stage]
                    mot_meta = (
                        stage_metas["motion"]
                        if manifest.kind == "articulated"
                        else {"file_sha256": {}, "metrics": {"clip_order": []}}
                    )
                    key = self._key_splice(vis_meta, mot_meta, splice_params)
                    hit = None if req.refresh else self._try_cache_hit(asset_id, st, key)
                    if hit:
                        outs = self._materialize_cache(asset_id, st, key, hit, staging)
                        stage_metas[st] = hit
                        stage_receipts[st] = _mk_stage_receipt(st, key, True, 0.0, outs, hit["metrics"])
                        cached_stages.append(st)
                    else:
                        t_sp = time.perf_counter()
                        vis_path = staging / vis_meta["files"]["glb"]
                        motion_specs = [
                            (item["name"], staging / item["rel"])
                            for item in mot_meta["metrics"].get("clip_order", [])
                        ]
                        ao_res_label = (
                            vis_meta["metrics"].get("ao_mode_result")
                            or vis_meta["metrics"].get("ao_summary", {}).get("ao_mode_result")
                            or ("zeroed" if not splice_params["keep_ao"] else "native")
                        )
                        out_name = f"03_{asset_id}_godot.glb"
                        out_path = staging / out_name
                        s_rep = splice_asset(
                            vis_path,
                            manifest,
                            motion_specs,
                            out_path,
                            mode=eff_mode,
                            keep_ao=bool(splice_params["keep_ao"]),
                            ao_mode_result=str(ao_res_label),
                            tier=req.tier,
                        )
                        expect_clips = [c for c, _ in motion_specs] if motion_specs else None
                        v_rep = verify_godot_glb(
                            out_path,
                            expect_mode="flat" if manifest.kind == "static" else eff_mode,
                            expect_clips=expect_clips,
                            expect_hulls=True,
                            expect_extras=True,
                        )
                        sp_ms = round((time.perf_counter() - t_sp) * 1000.0, 2)
                        (staging / "03_splice_report.json").write_text(json.dumps(s_rep, indent=2), "utf-8")
                        (staging / "03_verify_glb_report.json").write_text(json.dumps(v_rep, indent=2), "utf-8")
                        slots = {
                            "glb": out_name,
                            "splice_report": "03_splice_report.json",
                            "verify_report": "03_verify_glb_report.json",
                        }
                        metrics = {**s_rep, "verify": v_rep}
                        digests = self._store_cache(asset_id, st, key, staging, slots, [], metrics)
                        stage_metas[st] = {"files": slots, "file_sha256": digests, "metrics": metrics}
                        outs = {k: str(staging / v) for k, v in slots.items()}
                        stage_receipts[st] = _mk_stage_receipt(st, key, False, sp_ms, outs, metrics)
                        ran_stages.append(st)

                elif st == "preview":
                    vis_stage = "hero_bake" if req.tier == "hero" else "visual"
                    vis_meta = stage_metas[vis_stage]
                    key = self._key_preview(vis_meta, preview_params, repos_lock)
                    hit = None if req.refresh else self._try_cache_hit(asset_id, st, key)
                    if hit:
                        outs = self._materialize_cache(asset_id, st, key, hit, staging)
                        stage_metas[st] = hit
                        stage_receipts[st] = _mk_stage_receipt(st, key, True, 0.0, outs, hit["metrics"])
                        cached_stages.append(st)
                    else:
                        vis_path = staging / vis_meta["files"]["glb"]
                        sheet_arg = None if req.preview_sheet in (None, "none", "") else req.preview_sheet
                        r_jl = render_jolteon(
                            self.cfg.require("jolteon"),
                            vis_path,
                            staging / "04_jolteon_preview.png",
                            mode=req.preview_mode,
                            res=req.preview_res,
                            tone=req.preview_tone,
                            env=req.preview_env,
                            sheet=sheet_arg,
                            log_path=staging / "04_jolteon.log",
                        )
                        slots = {
                            "png": "04_jolteon_preview.png",
                            "log": "04_jolteon.log",
                        }
                        digests = self._store_cache(
                            asset_id, st, key, staging, slots, [], r_jl.metrics
                        )
                        stage_metas[st] = {"files": slots, "file_sha256": digests, "metrics": r_jl.metrics}
                        outs = {k: str(staging / v) for k, v in slots.items()}
                        stage_receipts[st] = _mk_stage_receipt(
                            st, key, False, r_jl.elapsed_ms, outs, r_jl.metrics
                        )
                        ran_stages.append(st)

        except Exception as exc:
            # Atomic failure preservation: keep `active_rev` completely untouched!
            failed_root = ws / "failed"
            failed_root.mkdir(parents=True, exist_ok=True)
            failed_dir = failed_root / f"r{next_rev}_{_utc_slug()}"
            err_doc = {
                "asset": asset_id,
                "attempted_revision": next_rev,
                "active_revision_preserved": active_rev,
                "failed_stage": current_stage,
                "error_type": type(exc).__name__,
                "error": str(exc),
                "timestamp_utc": _utc_now(),
                "completed_stages": list(stage_receipts.keys()),
            }
            _atomic_write_json(staging / "error.json", err_doc)
            safe_replace_dir(staging, failed_dir)
            state["last_allocated_revision"] = next_rev
            state.setdefault("failed", []).append(
                {
                    "attempted_revision": next_rev,
                    "stage": current_stage,
                    "dir": str(failed_dir),
                    "error": str(exc),
                    "timestamp_utc": err_doc["timestamp_utc"],
                }
            )
            _atomic_write_json(self._state_path(asset_id), state)
            raise BuildStageError(
                current_stage, str(exc), failed_dir=failed_dir, active_revision=active_rev
            ) from exc

        # If every stage hit cache AND active_rev already has the exact same stage keys, reuse r<active_rev>!
        stage_keys_map = {st: stage_receipts[st]["cache_key"] for st in stage_order}
        reused_rev = False
        if not ran_stages and active_rev > 0:
            prev_receipt_path = ws / f"r{active_rev}" / "receipt.json"
            if prev_receipt_path.is_file():
                prev_rec = json.loads(prev_receipt_path.read_text("utf-8"))
                prev_keys = {k: v["cache_key"] for k, v in prev_rec.get("stages", {}).items()}
                if all(prev_keys.get(k) == v for k, v in stage_keys_map.items()):
                    reused_rev = True
                    # Move redundant staging folder out cleanly to _trash
                    trash = self.artifacts_dir / "_trash"
                    trash.mkdir(parents=True, exist_ok=True)
                    safe_replace_dir(staging, trash / f"noop_{asset_id}_r{next_rev}_{os.getpid()}")
                    final_rev = active_rev
                    final_dir = ws / f"r{active_rev}"
                    # Rewrite absolute paths relative to existing revision directory.
                    receipt = copy.deepcopy(prev_rec)
                    receipt["reused_revision"] = True
                    receipt["ran_stages"] = []
                    receipt["cached_stages"] = list(stage_order)
                    receipt["wall_elapsed_ms"] = round((time.perf_counter() - t_total) * 1000.0, 2)
                    if req.out_glb is not None and "godot_glb" in receipt.get("outputs", {}):
                        src_glb = Path(receipt["outputs"]["godot_glb"])
                        req.out_glb.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src_glb, req.out_glb)
                        receipt["deployed_glb"] = str(req.out_glb.resolve())
                    return receipt

        # Commit staged directory atomically as r<next_rev>!
        final_rev = next_rev
        final_dir = ws / f"r{final_rev}"
        # Rewrite output paths inside stage_receipts from staging -> final_dir before persisting.
        top_outputs: dict[str, str] = {}
        file_digests: dict[str, str] = {}
        for st, srec in stage_receipts.items():
            fixed_outs: dict[str, str] = {}
            for slot, old_p in srec["outputs"].items():
                rel = str(Path(old_p).relative_to(staging))
                fixed_outs[slot] = str(final_dir / rel)
                digest = stage_metas[st]["file_sha256"].get(rel)
                if digest:
                    file_digests[f"{st}:{slot}"] = digest
            srec["outputs"] = fixed_outs
            if st == "godot_glb" and "glb" in fixed_outs:
                top_outputs["godot_glb"] = fixed_outs["glb"]
            elif st == "preview" and "png" in fixed_outs:
                top_outputs["preview_png"] = fixed_outs["png"]
            elif st == "cad" and "glb" in fixed_outs:
                top_outputs["cad_glb"] = fixed_outs["glb"]
            elif st in ("visual", "hero_bake") and "glb" in fixed_outs:
                top_outputs[f"{st}_glb"] = fixed_outs["glb"]

        receipt = {
            "schema": RECEIPT_SCHEMA,
            "ok": True,
            "asset": asset_id,
            "kind": manifest.kind,
            "tier": req.tier,
            "mode": eff_mode,
            "revision": final_rev,
            "reused_revision": reused_rev,
            "revision_dir": str(final_dir),
            "timestamp_utc": _utc_now(),
            "goals": list(req.goals),
            "stage_order": stage_order,
            "ran_stages": ran_stages,
            "cached_stages": cached_stages,
            "wall_elapsed_ms": round((time.perf_counter() - t_total) * 1000.0, 2),
            "outputs": top_outputs,
            "digests": file_digests,
            "stages": stage_receipts,
        }
        _atomic_write_json(staging / "receipt.json", receipt)
        safe_replace_dir(staging, final_dir)

        state["current_revision"] = final_rev
        state["last_allocated_revision"] = final_rev
        if final_rev not in state["revisions"]:
            state["revisions"].append(final_rev)
        state["history"].append(
            {
                "action": "commit",
                "revision": final_rev,
                "tier": req.tier,
                "mode": eff_mode,
                "ran_stages": ran_stages,
                "cached_stages": cached_stages,
                "timestamp_utc": receipt["timestamp_utc"],
            }
        )
        _atomic_write_json(self._state_path(asset_id), state)
        pointer_mode = self._update_current_pointer(asset_id, final_rev)
        receipt["pointer_mode"] = pointer_mode

        if req.out_glb is not None and "godot_glb" in top_outputs:
            req.out_glb.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(top_outputs["godot_glb"]), req.out_glb)
            receipt["deployed_glb"] = str(req.out_glb.resolve())
        return receipt

    def inspect(self, asset_id: str, *, revision: int | None = None, include_history: bool = False) -> dict[str, Any]:
        state = self.load_state(asset_id)
        target_rev = revision if revision is not None else int(state["current_revision"])
        receipt = None
        if target_rev > 0:
            rpath = self.workspace_dir(asset_id) / f"r{target_rev}" / "receipt.json"
            if not rpath.is_file():
                raise FileNotFoundError(f"Revision r{target_rev} receipt not found for asset {asset_id!r}")
            receipt = json.loads(rpath.read_text("utf-8"))
        out: dict[str, Any] = {
            "asset": asset_id,
            "workspace": str(self.workspace_dir(asset_id)),
            "current_revision": state["current_revision"],
            "available_revisions": state["revisions"],
            "failed_count": len(state.get("failed", [])),
            "receipt": receipt,
        }
        if include_history:
            out["history"] = state.get("history", [])
            out["failed"] = state.get("failed", [])
        return out

    def rollback(self, asset_id: str, *, to_revision: int | None = None) -> dict[str, Any]:
        state = self.load_state(asset_id)
        cur = int(state["current_revision"])
        revs = sorted(int(r) for r in state.get("revisions", []))
        if not revs:
            raise ValueError(f"Asset {asset_id!r} has no committed revisions to roll back to")
        if to_revision is None:
            earlier = [r for r in revs if r < cur]
            if not earlier:
                raise ValueError(f"Asset {asset_id!r} is already at earliest revision r{cur}")
            target = earlier[-1]
        else:
            target = int(to_revision)
            if target not in revs:
                raise ValueError(
                    f"Revision r{target} not available for asset {asset_id!r} (have {revs})"
                )
        rdir = self.workspace_dir(asset_id) / f"r{target}"
        if not (rdir / "receipt.json").is_file():
            raise FileNotFoundError(f"Missing receipt.json in {rdir}")

        state["current_revision"] = target
        state.setdefault("history", []).append(
            {
                "action": "rollback",
                "from_revision": cur,
                "to_revision": target,
                "timestamp_utc": _utc_now(),
            }
        )
        _atomic_write_json(self._state_path(asset_id), state)
        pointer_mode = self._update_current_pointer(asset_id, target)
        return {
            "ok": True,
            "asset": asset_id,
            "from_revision": cur,
            "current_revision": target,
            "revision_dir": str(rdir),
            "pointer_mode": pointer_mode,
        }

    def clean(
        self,
        asset_id: str,
        *,
        keep_revisions: int = 3,
        failed_only: bool = False,
        apply: bool = False,
    ) -> dict[str, Any]:
        """Soft-prune older revisions/failed runs by moving them to `artifacts/_trash/`."""
        ws = self.workspace_dir(asset_id)
        state = self.load_state(asset_id)
        cur = int(state["current_revision"])
        candidates: list[Path] = []

        failed_dir = ws / "failed"
        if failed_dir.is_dir():
            candidates.extend(sorted(p for p in failed_dir.iterdir() if p.is_dir()))

        pruned_rev_nums: list[int] = []
        if not failed_only:
            revs = sorted(int(r) for r in state.get("revisions", []))
            keep_set = set(revs[-max(1, keep_revisions) :]) | ({cur} if cur > 0 else set())
            for r in revs:
                if r not in keep_set:
                    rd = ws / f"r{r}"
                    if rd.is_dir():
                        candidates.append(rd)
                        pruned_rev_nums.append(r)

        moved: list[str] = []
        if apply and candidates:
            trash = self.artifacts_dir / "_trash" / f"clean_{asset_id}_{_utc_slug()}"
            trash.mkdir(parents=True, exist_ok=True)
            for p in candidates:
                dst = trash / p.name
                shutil.move(str(p), str(dst))
                moved.append(str(p))
            if pruned_rev_nums:
                state["revisions"] = [r for r in state["revisions"] if r not in pruned_rev_nums]
            state["failed"] = [
                f for f in state.get("failed", []) if Path(f["dir"]).is_dir()
            ]
            _atomic_write_json(self._state_path(asset_id), state)

        return {
            "ok": True,
            "asset": asset_id,
            "dry_run": not apply,
            "current_revision_kept": cur,
            "candidates": [str(p) for p in candidates],
            "moved_to_trash": moved,
        }

    def _key_visual(
        self, cad_meta: dict[str, Any], params: dict[str, Any], repos_lock: dict[str, Any]
    ) -> str:
        return sha256_json(
            {
                "schema": CACHE_SCHEMA,
                "stage": "visual",
                "tool": _tool_signature(
                    self.cfg.hullyeah, repos_lock.get("hullyeah", {}).get("commit", "")
                ),
                "cad_glb_sha256": cad_meta["file_sha256"]["01_cad.glb"],
                "params": params,
            }
        )

    def _key_hero(
        self, cad_meta: dict[str, Any], vis_meta: dict[str, Any], params: dict[str, Any]
    ) -> str:
        return sha256_json(
            {
                "schema": CACHE_SCHEMA,
                "stage": "hero_bake",
                "tool": _tool_signature(self.cfg.blender, "tier2"),
                "visual_glb_sha256": vis_meta["file_sha256"]["02_visual.glb"],
                "hi_glb_sha256": cad_meta["file_sha256"].get("01_cad_hi.glb"),
                "params": params,
            }
        )

    def _key_motion(
        self, vis_meta: dict[str, Any], params: dict[str, Any], repos_lock: dict[str, Any]
    ) -> str:
        return sha256_json(
            {
                "schema": CACHE_SCHEMA,
                "stage": "motion",
                "tool": _tool_signature(
                    self.cfg.bonedry, repos_lock.get("bonedry", {}).get("commit", "")
                ),
                "visual_glb_sha256": vis_meta["file_sha256"]["02_visual.glb"],
                "params": params,
            }
        )

    def _key_splice(
        self, vis_meta: dict[str, Any], mot_meta: dict[str, Any], params: dict[str, Any]
    ) -> str:
        return sha256_json(
            {
                "schema": CACHE_SCHEMA,
                "stage": "godot_glb",
                "visual_sha256": vis_meta["file_sha256"],
                "motion_sha256": mot_meta["file_sha256"],
                "params": params,
            }
        )

    def _key_preview(
        self, vis_meta: dict[str, Any], params: dict[str, Any], repos_lock: dict[str, Any]
    ) -> str:
        vis_rel = vis_meta["files"]["glb"]
        return sha256_json(
            {
                "schema": CACHE_SCHEMA,
                "stage": "preview",
                "tool": _tool_signature(
                    self.cfg.jolteon, repos_lock.get("jolteon", {}).get("commit", "")
                ),
                "visual_glb_sha256": vis_meta["file_sha256"][vis_rel],
                "params": params,
            }
        )


def _mk_stage_receipt(
    stage: str,
    cache_key: str,
    cached: bool,
    elapsed_ms: float,
    outputs: dict[str, str],
    metrics: dict[str, Any],
) -> dict[str, Any]:
    return {
        "stage": stage,
        "cache_key": cache_key,
        "cached": cached,
        "elapsed_ms": elapsed_ms,
        "outputs": outputs,
        "metrics": metrics,
    }
