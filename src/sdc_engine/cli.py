"""Single-entrypoint CLI for SDC Game Engine (`sdc`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sdc_engine import __version__
from sdc_engine.config import ToolchainConfig, run_doctor
from sdc_engine.mcp_server import SdcMcpServer
from sdc_engine.planner import (
    DEFAULT_GOALS,
    VALID_GOALS,
    AssetPlanner,
    BuildRequest,
    BuildStageError,
    RevisionConflictError,
)


def _cmd_doctor(args: argparse.Namespace) -> int:
    rep = run_doctor(ToolchainConfig.discover())
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        status = "PASS" if rep["ok"] else "FAIL"
        print(f"SDC Doctor: {status} (root={rep['root']})")
        print(f"  Pillow: {rep['pillow'] or 'MISSING'} | DISPLAY={rep['display'] or '<unset>'}")
        for k, v in rep["required"].items():
            mark = "OK  " if v["ok"] else "MISS"
            print(f"  [req {mark}] {k:10} {v['version'] or ''}")
        for k, v in rep["optional"].items():
            mark = "OK  " if v["present"] else "----"
            print(f"  [opt {mark}] {k:14} {v['version'] or 'not installed'}")
        tpl = rep["godot_export_templates"]
        print(f"  [opt {'OK  ' if tpl['installed'] else '----'}] export_tpls    {tpl['path']}")
    return 0 if rep["ok"] else 1


def _cmd_build(args: argparse.Namespace) -> int:
    tc = ToolchainConfig.discover()
    planner = AssetPlanner(tc, artifacts_dir=args.artifacts_dir)
    tier = "hero" if args.cycles else args.tier
    goals = tuple(g.strip() for g in args.goals.split(",") if g.strip()) if args.goals else DEFAULT_GOALS
    explode_ao = False if args.no_explode_ao else (True if args.explode_ao else None)
    req = BuildRequest(
        asset=args.asset,
        goals=goals,
        tier=tier,
        mode=args.mode,
        bake_res=args.bake_res,
        ao_mode=args.ao_mode,
        explode_ao=explode_ao,
        max_hulls=args.max_hulls,
        hero_res=args.hero_res,
        hero_downsample=args.hero_downsample,
        hero_spp=args.hero_spp,
        hero_bevel_radius=args.hero_bevel_radius,
        hero_isolate_ao=not args.no_hero_isolate_ao,
        preview_res=args.preview_res,
        preview_mode=args.preview_mode,
        preview_sheet=None if args.preview_sheet == "none" else args.preview_sheet,
        plan_only=args.plan_only,
        refresh=args.refresh,
        expected_revision=args.expected_revision,
        out_glb=args.out_glb,
    )
    try:
        rep = planner.build(req)
    except (BuildStageError, RevisionConflictError, ValueError, FileNotFoundError) as exc:
        if args.json:
            err: dict[str, object] = {"ok": False, "error": str(exc), "error_kind": type(exc).__name__}
            if isinstance(exc, BuildStageError):
                err["failed_stage"] = exc.stage
                err["failed_dir"] = str(exc.failed_dir)
                err["active_revision_preserved"] = exc.active_revision
            print(json.dumps(err, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(rep, indent=2))
    elif rep.get("plan_only"):
        print(
            f"Plan for {rep['asset']} (tier={rep['tier']}, mode={rep['mode']}, "
            f"active=r{rep['active_revision']}):"
        )
        for st in rep["stages"]:
            print(f"  - {st['stage']:10} {st['action']:10} key={st['cache_key']}")
    else:
        tag = "REUSED" if rep.get("reused_revision") else "COMMITTED"
        print(
            f"SDC Build {tag}: {rep['asset']} r{rep['revision']} "
            f"(tier={rep['tier']}, mode={rep['mode']}, {rep['wall_elapsed_ms']} ms)"
        )
        print(f"  ran={rep['ran_stages']}  cached={rep['cached_stages']}")
        for k, v in rep.get("outputs", {}).items():
            print(f"  {k:14} -> {v}")
        if "deployed_glb" in rep:
            print(f"  deployed_glb   -> {rep['deployed_glb']}")
    return 0


def _cmd_inspect(args: argparse.Namespace) -> int:
    planner = AssetPlanner(ToolchainConfig.discover(), artifacts_dir=args.artifacts_dir)
    rep = planner.inspect(args.asset, revision=args.revision, include_history=args.history)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(
            f"Asset {rep['asset']}: current=r{rep['current_revision']} "
            f"revisions={rep['available_revisions']} failed={rep['failed_count']}"
        )
        rec = rep.get("receipt")
        if rec:
            print(f"  tier={rec.get('tier')} mode={rec.get('mode')} at {rec.get('timestamp_utc')}")
            for k, v in rec.get("outputs", {}).items():
                print(f"  {k:14} -> {v}")
    return 0


def _cmd_rollback(args: argparse.Namespace) -> int:
    planner = AssetPlanner(ToolchainConfig.discover(), artifacts_dir=args.artifacts_dir)
    rep = planner.rollback(args.asset, to_revision=args.to)
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(
            f"Rolled back {rep['asset']}: r{rep['from_revision']} -> r{rep['current_revision']} "
            f"({rep['revision_dir']})"
        )
    return 0


def _cmd_clean(args: argparse.Namespace) -> int:
    planner = AssetPlanner(ToolchainConfig.discover(), artifacts_dir=args.artifacts_dir)
    rep = planner.clean(
        args.asset,
        keep_revisions=args.keep_revisions,
        failed_only=args.failed_only,
        apply=args.apply,
    )
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        mode = "DRY-RUN" if rep["dry_run"] else "MOVED TO _trash"
        print(f"SDC Clean ({mode}) for {rep['asset']} (kept active r{rep['current_revision_kept']}):")
        for p in rep["candidates"]:
            print(f"  - {p}")
        if not rep["candidates"]:
            print("  (nothing to prune)")
    return 0


def _cmd_mcp(args: argparse.Namespace) -> int:
    planner = AssetPlanner(ToolchainConfig.discover(), artifacts_dir=args.artifacts_dir)
    SdcMcpServer(planner).serve_stdio()
    return 0


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="sdc",
        description="SDC Game Engine unified asset & Godot 4 pipeline CLI (MIT).",
    )
    ap.add_argument("--version", action="version", version=f"sdc {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Inspect toolchain binaries, lock pins, and Python deps.")
    p_doc.add_argument("--json", action="store_true", help="Emit raw JSON report.")
    p_doc.set_defaults(func=_cmd_doctor)

    p_bld = sub.add_parser("build", help="Build an asset bundle via the SHA-256 cached DAG planner.")
    p_bld.add_argument("asset", help="Asset bundle name (under assets/) or directory path.")
    p_bld.add_argument(
        "--goals",
        default=",".join(DEFAULT_GOALS),
        help=f"Comma-separated goals from {VALID_GOALS} (default: godot_glb,preview).",
    )
    p_bld.add_argument("--tier", choices=["fast", "hero"], default="fast")
    p_bld.add_argument("--cycles", action="store_true", help="Alias for --tier hero (Blender Cycles).")
    p_bld.add_argument("--mode", choices=["flat", "skeleton"], default=None)
    p_bld.add_argument("--bake-res", type=int, default=None)
    p_bld.add_argument("--ao-mode", choices=["sdf", "raytrace"], default=None)
    ao_grp = p_bld.add_mutually_exclusive_group()
    ao_grp.add_argument("--explode-ao", action="store_true")
    ao_grp.add_argument("--no-explode-ao", action="store_true")
    p_bld.add_argument("--max-hulls", type=int, default=None)
    p_bld.add_argument("--hero-res", type=int, default=2048)
    p_bld.add_argument("--hero-downsample", type=int, default=0)
    p_bld.add_argument("--hero-spp", type=int, default=24)
    p_bld.add_argument("--hero-bevel-radius", type=float, default=0.004)
    p_bld.add_argument("--no-hero-isolate-ao", action="store_true")
    p_bld.add_argument("--preview-res", default="640x640")
    p_bld.add_argument("--preview-mode", choices=["realtime", "fast", "pt"], default="fast")
    p_bld.add_argument("--preview-sheet", choices=["4view", "turn6", "none"], default="4view")
    p_bld.add_argument("--plan-only", action="store_true")
    p_bld.add_argument("--refresh", action="store_true")
    p_bld.add_argument("--expected-revision", type=int, default=None)
    p_bld.add_argument("--out-glb", type=Path, default=None)
    p_bld.add_argument("--artifacts-dir", type=Path, default=None)
    p_bld.add_argument("--json", action="store_true")
    p_bld.set_defaults(func=_cmd_build)

    p_ins = sub.add_parser("inspect", help="Inspect an asset's committed receipt and history.")
    p_ins.add_argument("asset")
    p_ins.add_argument("--revision", type=int, default=None)
    p_ins.add_argument("--history", action="store_true")
    p_ins.add_argument("--artifacts-dir", type=Path, default=None)
    p_ins.add_argument("--json", action="store_true")
    p_ins.set_defaults(func=_cmd_inspect)

    p_rb = sub.add_parser("rollback", help="Atomically roll back active revision pointer.")
    p_rb.add_argument("asset")
    p_rb.add_argument("--to", type=int, default=None, help="Target revision integer (default: previous).")
    p_rb.add_argument("--artifacts-dir", type=Path, default=None)
    p_rb.add_argument("--json", action="store_true")
    p_rb.set_defaults(func=_cmd_rollback)

    p_cln = sub.add_parser("clean", help="Soft-prune old revisions / failed attempts to _trash.")
    p_cln.add_argument("asset")
    p_cln.add_argument("--keep-revisions", type=int, default=3)
    p_cln.add_argument("--failed-only", action="store_true")
    p_cln.add_argument("--apply", action="store_true", help="Actually move candidates to _trash.")
    p_cln.add_argument("--artifacts-dir", type=Path, default=None)
    p_cln.add_argument("--json", action="store_true")
    p_cln.set_defaults(func=_cmd_clean)

    p_mcp = sub.add_parser("mcp", help="Run clean-room stdio JSON-RPC 2.0 MCP server.")
    p_mcp.add_argument("--artifacts-dir", type=Path, default=None)
    p_mcp.set_defaults(func=_cmd_mcp)

    args = ap.parse_args(argv)
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
