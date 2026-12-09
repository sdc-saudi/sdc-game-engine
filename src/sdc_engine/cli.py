"""Single-entrypoint CLI for SDC Game Engine (`sdc`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from sdc_engine import __version__
from sdc_engine.config import ToolchainConfig, run_doctor
from sdc_engine.godot import (
    BridgeUnavailableError,
    GdCliBridge,
    HeadlessBridge,
    check_godot_project,
    export_godot_project,
    select_bridge,
    verify_godot_project,
)
from sdc_engine.init_cmd import run_init
from sdc_engine.mcp_server import SdcMcpServer
from sdc_engine.planner import (
    DEFAULT_GOALS,
    VALID_GOALS,
    AssetPlanner,
    BuildRequest,
    BuildStageError,
    RevisionConflictError,
)
from sdc_engine.setup_cmd import PERMISSIVE_WORKERS, run_setup


def _cmd_doctor(args: argparse.Namespace) -> int:
    rep = run_doctor(ToolchainConfig.discover())
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        status = "PASS" if rep["ok"] else "FAIL"
        print(
            f"SDC Doctor: {status} (mode={rep['install_mode']}, "
            f"target={rep['target_triple']}, root={rep['root']})"
        )
        print(
            f"  Pillow: {rep['pillow'] or 'MISSING'} | DISPLAY={rep['display'] or '<unset>'} "
            f"| user_bin={rep['user_bin_dir']}"
        )
        for k, v in rep["required"].items():
            mark = "OK  " if v["ok"] else ("FAIL" if v.get("path") else "MISS")
            src = f"[{v['source']}] " if v.get("source") else ""
            print(f"  [req {mark}] {k:10} {src}{v['version'] or ''}")
        for k, v in rep["optional"].items():
            mark = "OK  " if v.get("ok") else ("FAIL" if v["present"] else "----")
            src = f"[{v['source']}] " if v.get("source") else ""
            print(f"  [opt {mark}] {k:14} {src}{v['version'] or 'not installed'}")
        tpl = rep["godot_export_templates"]
        print(f"  [opt {'OK  ' if tpl['installed'] else '----'}] export_tpls    {tpl['path']}")
    return 0 if rep["ok"] else 1


def _cmd_setup(args: argparse.Namespace) -> int:
    workers = (
        tuple(w.strip() for w in args.workers.split(",") if w.strip())
        if args.workers is not None
        else PERMISSIVE_WORKERS
    )
    try:
        rep = run_setup(
            bin_dir=args.bin_dir,
            workers=workers,
            sculta_mode=args.sculta_mode,
            from_source=args.from_source,
            local_bin_dir=args.local_bin_dir,
            release_repo=args.release_repo,
            release_tag=args.release_tag,
            with_gdcli=args.with_gdcli,
            with_godot_templates=args.with_godot_templates,
            skip_npm_install=args.skip_npm_install,
            allow_unverified=args.allow_unverified,
            jobs=args.jobs,
            force=args.force,
            dry_run=args.dry_run,
        )
    except Exception as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc), "error_kind": type(exc).__name__}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(rep, indent=2))
    elif rep.get("dry_run"):
        print(f"SDC Setup (DRY-RUN, target={rep['target_triple']}, bin_dir={rep['bin_dir']}):")
        print(f"  release:   {rep['release_repo']} @ {rep['release_tag']}")
        print(f"  workers:   {rep['permissive_workers']}")
        print(f"  sculta:    mode={rep['sculta_mode']}")
        print(f"  gdcli:     {rep['with_gdcli']} | templates: {rep['with_godot_templates']}")
        for note in rep.get("notices", ()):
            print(f"  {note}")
    else:
        print(f"SDC Setup: OK (target={rep['target_triple']}, bin_dir={rep['bin_dir']})")
        for act in rep.get("actions", ()):
            sha = f" sha256={act['sha256'][:12]}" if act.get("sha256") else ""
            print(f"  [{act['status']:10}] {act['binary']:22} -> {act['path']}{sha}")
        for note in rep.get("notices", ()):
            print(f"\n{note}")
        if rep.get("path_hint"):
            print(f"\nOptional PATH export (sdc discovers {rep['bin_dir']} automatically):")
            print(f"  {rep['path_hint']}")
    return 0


def _cmd_init(args: argparse.Namespace) -> int:
    try:
        rep = run_init(
            args.project_dir,
            name=args.name,
            skills_mode=args.skills_mode,
            with_starter_asset=not args.no_starter_asset,
            with_mcp_config=not args.no_mcp_config,
            with_gdcli=args.with_gdcli,
            force=args.force,
        )
    except (FileExistsError, FileNotFoundError, OSError, ValueError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc), "error_kind": type(exc).__name__}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(f"SDC Init: OK -> {rep['project_dir']} ({rep['project_name']})")
        sk = rep["skills"]
        if sk["links"]:
            print(f"  skills: {sk['files_copied']} files | links={sk['links']}")
        if rep["mcp_configs"]:
            print(f"  mcp:    {', '.join(rep['mcp_configs'])}")
        if rep["starter_asset"]:
            print(f"  asset:  {rep['starter_asset']}/")
        for w in rep.get("warnings", ()):
            print(f"  WARN:   {w}", file=sys.stderr)
    return 0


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


def _cmd_verify(args: argparse.Namespace) -> int:
    tc = ToolchainConfig.discover()
    if args.static_only:
        rep = check_godot_project(
            args.project_dir,
            strict_format=not args.no_strict_format,
            enforce_48_gates=not args.no_48_gates,
            require_uids=args.require_uids,
        )
    else:
        rep = verify_godot_project(
            args.project_dir,
            cfg=tc,
            skip_import=args.skip_import,
            skip_gdlint=args.skip_gdlint,
            run_tests=not args.no_tests,
            smoke_scene=args.smoke_scene,
            capture_script=args.capture_script,
            capture_out=args.capture_out,
            strict_format=not args.no_strict_format,
            enforce_48_gates=not args.no_48_gates,
            require_uids=args.require_uids,
            log_dir=args.log_dir,
        )
    if args.json:
        print(json.dumps(rep, indent=2))
    elif args.static_only:
        print(
            f"SDC Verify (static): {'PASS' if rep['ok'] else 'FAIL'} "
            f"| errors={rep['error_count']} warnings={rep['warning_count']} "
            f"advisories={rep.get('advisory_count', 0)}"
        )
        for it in rep["issues"]:
            loc = f"{it['file']}:{it['line']}" if it["line"] else it["file"]
            print(f"  [{it['severity'].upper():7}] {it['code']} {loc} — {it['message']}")
    else:
        print(
            f"SDC Verify: {'PASS' if rep['ok'] else 'FAIL'} "
            f"({rep['project_dir']}, {rep['elapsed_ms']} ms)"
        )
        for st in rep["stages"]:
            ms = f"{st['elapsed_ms']} ms" if "elapsed_ms" in st else ""
            print(f"  [{st['status'].upper():7}] {st['stage']:18} {ms}")
            if st["stage"] == "static_check" and st.get("advisory_count", 0) > 0:
                for it in st.get("issues", []):
                    if it.get("severity") == "info":
                        loc = f"{it['file']}:{it['line']}" if it.get("line") else it["file"]
                        print(f"    [INFO   ] {it['code']} {loc} — {it['message']}")
    return 0 if rep["ok"] else 1


def _cmd_export(args: argparse.Namespace) -> int:
    tc = ToolchainConfig.discover()
    try:
        rep = export_godot_project(
            args.project_dir,
            args.preset,
            args.out,
            mode=args.mode,
            cfg=tc,
            smoke_main_pack=args.smoke_pack,
            max_web_wasm_mb=args.max_wasm_mb,
            strict_web_threads=args.strict_web_threads,
        )
    except (ValueError, FileNotFoundError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(
            f"SDC Export: {'PASS' if rep['ok'] else 'FAIL'} preset={rep['preset']} "
            f"mode={rep['mode']} bytes={rep['bytes']} ({rep['elapsed_ms']} ms)"
        )
        if rep.get("web_wasm"):
            w = rep["web_wasm"]
            print(
                f"  wasm: {w.get('uncompressed_mb')} MB uncompressed / "
                f"{w.get('gzipped_mb')} MB gzipped (limit <= {w.get('max_uncompressed_mb')} MB)"
            )
    return 0 if rep["ok"] else 1


def _cmd_bridge(args: argparse.Namespace) -> int:
    tc = ToolchainConfig.discover()
    pdir = args.project_dir.resolve()
    try:
        if args.bridge_action == "status":
            selected = select_bridge(tc, pdir, prefer=args.prefer)
            gd_info = GdCliBridge(tc.gdcli, tc.godot).health(pdir).to_dict() if tc.gdcli else None
            hl_info = HeadlessBridge(tc.godot).health(pdir).to_dict() if tc.godot else None
            rep = {
                "ok": True,
                "project_dir": str(pdir),
                "selected_mode": selected.mode,
                "gdcli": gd_info,
                "headless": hl_info,
            }
        elif args.bridge_action == "install":
            if tc.gdcli is None:
                raise BridgeUnavailableError("`gd` not installed; run `sdc setup --with-gdcli`.")
            res = GdCliBridge(tc.gdcli, tc.godot).install_addon(pdir, force=args.force, dry_run=args.dry_run)
            rep = res.to_dict()
        elif args.bridge_action == "probe-lsp":
            hl = HeadlessBridge(tc.require("godot"), lsp_port=args.lsp_port, dap_port=args.dap_port)
            rep = hl.probe_lsp_startup(pdir, wait_s=args.wait)
        else:
            return 2
    except (BridgeUnavailableError, FileNotFoundError) as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(rep, indent=2))
    else:
        print(json.dumps(rep, indent=2))
    return 0 if rep.get("ok") else 1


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

    p_set = sub.add_parser(
        "setup",
        help="Install pinned cross-platform worker binaries, sculta (GPLv3 isolated), gdcli, and Godot templates.",
    )
    p_set.add_argument("--bin-dir", type=Path, default=None, help="Target bin directory (default: ~/.sdc/bin).")
    p_set.add_argument(
        "--workers",
        default=None,
        help="Comma-separated permissive workers (default: hullyeah,bonedry,jolteon; pass '' to skip).",
    )
    p_set.add_argument(
        "--sculta-mode",
        choices=["native", "wasm", "source", "skip"],
        default="native",
        help="How to install GPL-3.0-or-later sculta out-of-process (default: native).",
    )
    p_set.add_argument("--from-source", action="store_true", help="Build permissive workers via cargo.")
    p_set.add_argument("--local-bin-dir", type=Path, default=None, help="Install offline from local binary dir.")
    p_set.add_argument("--release-repo", default=None, help="GitHub OWNER/REPO (default: sdc-saudi/sdc-game-engine).")
    p_set.add_argument("--release-tag", default=None, help="GitHub release tag (default: v0.1.1).")
    p_set.add_argument("--with-gdcli", action="store_true", help="Install @spardanviro/gdcli (Apache-2.0).")
    p_set.add_argument("--with-godot-templates", action="store_true", help="Install Godot 4.7.2 export templates.")
    p_set.add_argument("--skip-npm-install", action="store_true", help="Write WASM shim without running npm.")
    p_set.add_argument("--allow-unverified", action="store_true", help="Allow archive install without SHA256SUMS.")
    p_set.add_argument("--jobs", type=int, default=4, help="Cargo parallel jobs for --from-source.")
    p_set.add_argument("--force", action="store_true", help="Overwrite existing installed binaries/templates.")
    p_set.add_argument("--dry-run", action="store_true", help="Print resolved URLs & paths without downloading.")
    p_set.add_argument("--json", action="store_true")
    p_set.set_defaults(func=_cmd_setup)

    p_ini = sub.add_parser(
        "init",
        help="Scaffold a standalone Godot 4.7.2 project with skills, .mcp.json, and opencode.json.",
    )
    p_ini.add_argument("project_dir", type=Path, help="Destination project directory.")
    p_ini.add_argument("--name", default=None, help="Godot project display name (default: folder name).")
    p_ini.add_argument(
        "--skills-mode",
        choices=["auto", "symlink", "junction", "copy", "none"],
        default="auto",
        help="Windows-safe skills install strategy (default: auto).",
    )
    p_ini.add_argument("--no-starter-asset", action="store_true", help="Skip assets/starter_beacon/.")
    p_ini.add_argument("--no-mcp-config", action="store_true", help="Skip .mcp.json and opencode.json.")
    p_ini.add_argument("--with-gdcli", action="store_true", help="Configure gdcli MCP & install addons/gdcli.")
    p_ini.add_argument("--force", action="store_true", help="Overwrite existing starter files.")
    p_ini.add_argument("--json", action="store_true")
    p_ini.set_defaults(func=_cmd_init)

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

    p_ver = sub.add_parser("verify", help="Run deterministic Godot 4 multi-stage verification gates.")
    p_ver.add_argument("project_dir", type=Path)
    p_ver.add_argument("--static-only", action="store_true")
    p_ver.add_argument("--skip-import", action="store_true")
    p_ver.add_argument("--skip-gdlint", action="store_true")
    p_ver.add_argument("--no-tests", action="store_true")
    p_ver.add_argument("--smoke-scene", default=None)
    p_ver.add_argument("--capture-script", default=None)
    p_ver.add_argument("--capture-out", type=Path, default=None)
    p_ver.add_argument("--no-strict-format", action="store_true")
    p_ver.add_argument("--no-48-gates", action="store_true")
    p_ver.add_argument("--require-uids", action="store_true")
    p_ver.add_argument("--log-dir", type=Path, default=None)
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=_cmd_verify)

    p_exp = sub.add_parser("export", help="Export a Godot 4 preset with WebGL2 & C# guards.")
    p_exp.add_argument("project_dir", type=Path)
    p_exp.add_argument("preset", help="Preset name inside export_presets.cfg.")
    p_exp.add_argument("out", type=Path, help="Output path (binary, index.html, or .pck).")
    p_exp.add_argument("--mode", choices=["release", "debug", "pack"], default="release")
    p_exp.add_argument("--smoke-pack", action="store_true")
    p_exp.add_argument("--max-wasm-mb", type=float, default=None)
    p_exp.add_argument("--strict-web-threads", action="store_true")
    p_exp.add_argument("--json", action="store_true")
    p_exp.set_defaults(func=_cmd_export)

    p_br = sub.add_parser("bridge", help="Inspect or manage dual-mode GodotBridge (gdcli / headless).")
    p_br.add_argument("bridge_action", choices=["status", "install", "probe-lsp"])
    p_br.add_argument("project_dir", type=Path, nargs="?", default=Path("."))
    p_br.add_argument("--prefer", choices=["auto", "gdcli", "headless"], default="auto")
    p_br.add_argument("--force", action="store_true")
    p_br.add_argument("--dry-run", action="store_true")
    p_br.add_argument("--lsp-port", type=int, default=6005)
    p_br.add_argument("--dap-port", type=int, default=6006)
    p_br.add_argument("--wait", type=float, default=12.0)
    p_br.add_argument("--json", action="store_true")
    p_br.set_defaults(func=_cmd_bridge)

    args = ap.parse_args(argv)
    raise SystemExit(args.func(args))


if __name__ == "__main__":
    main()
