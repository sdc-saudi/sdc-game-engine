"""Clean-room MIT stdio JSON-RPC 2.0 MCP server (`sdc mcp` / `sdc-mcp`).

Exposes 3 low-token tools over newline-delimited JSON-RPC 2.0 stdio:
  1. `achieve`  — backward-chaining SHA-256 cached DAG builder (with dry-run,
                  optimistic revision lock, safe staged overrides, and Tier-2
                  opt-in Blender Cycles isolated-AO baking).
  2. `inspect`  — read committed revision receipt, history, failed attempts, or
                  pipeline schema catalog.
  3. `rollback` — atomically revert an asset's active revision pointer.

Zero third-party MCP SDK dependencies; diagnostic messages go strictly to stderr.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TextIO

from sdc_engine import __version__
from sdc_engine.config import ToolchainConfig, run_doctor
from sdc_engine.planner import (
    DEFAULT_GOALS,
    VALID_GOALS,
    VALID_TIERS,
    AssetPlanner,
    BuildRequest,
    BuildStageError,
    RevisionConflictError,
)
from sdc_engine.schema import SCHEMA_VERSION

PROTOCOL_VERSION = "2024-11-05"

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "achieve",
        "description": (
            "Build or revise an SDC 3D asset through the SHA-256 cached DAG pipeline "
            "(sculta -> hullyeah -> [blender_cycles] -> bonedry -> sdc_splice -> jolteon). "
            "Automatically enforces bonedry --strict, locked sibling joints, unquantized "
            "intermediate GLBs, PNG texture guard, isolated per-part self-AO, and Godot #115869 "
            "node-only collision suffixes. Failed builds keep the previous revision intact."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["asset"],
            "properties": {
                "asset": {
                    "type": "string",
                    "description": "Asset bundle name under assets/ or absolute directory path.",
                },
                "goals": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(VALID_GOALS)},
                    "description": f"Target DAG goals (default: {list(DEFAULT_GOALS)}).",
                },
                "tier": {
                    "type": "string",
                    "enum": list(VALID_TIERS),
                    "default": "fast",
                    "description": "'fast' (sub-second pure-Rust) or 'hero' (opt-in Cycles isolated-AO).",
                },
                "mode": {
                    "type": "string",
                    "enum": ["flat", "skeleton"],
                    "description": "Override manifest splice_mode (Mode A flat vs Mode B Skeleton3D).",
                },
                "bake_res": {"type": "integer", "minimum": 64, "maximum": 4096},
                "ao_mode": {"type": "string", "enum": ["sdf", "raytrace"]},
                "explode_ao": {"type": "boolean"},
                "max_hulls": {"type": "integer", "minimum": 1, "maximum": 64},
                "hero_res": {"type": "integer", "minimum": 128, "maximum": 4096, "default": 2048},
                "hero_downsample": {"type": "integer", "minimum": 0, "maximum": 4096, "default": 0},
                "hero_spp": {"type": "integer", "minimum": 1, "maximum": 512, "default": 24},
                "hero_isolate_ao": {"type": "boolean", "default": True},
                "preview_res": {"type": "string", "default": "640x640"},
                "preview_sheet": {"type": "string", "enum": ["4view", "turn6", "none"]},
                "plan_only": {"type": "boolean", "default": False},
                "refresh": {"type": "boolean", "default": False},
                "expected_revision": {"type": "integer", "minimum": 0},
                "out_glb": {"type": "string", "description": "Optional deploy path for final GLB."},
                "overrides": {
                    "type": "object",
                    "additionalProperties": False,
                    "description": "Staged in-memory overrides (never mutates tracked source files).",
                    "properties": {
                        "geometry_code": {"type": "string"},
                        "detail_hi_code": {"type": "string"},
                        "manifest_patch": {"type": "object"},
                    },
                },
            },
        },
    },
    {
        "name": "inspect",
        "description": (
            "Inspect an asset's committed receipt, revision history, failed staging logs, "
            "or query `catalog: true` / `doctor: true` for pipeline metadata and toolchain health."
        ),
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "asset": {"type": "string"},
                "revision": {"type": "integer", "minimum": 1},
                "history": {"type": "boolean", "default": False},
                "catalog": {"type": "boolean", "default": False},
                "doctor": {"type": "boolean", "default": False},
            },
        },
    },
    {
        "name": "rollback",
        "description": "Atomically revert an asset's active revision pointer to a prior verified r<N>.",
        "inputSchema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["asset"],
            "properties": {
                "asset": {"type": "string"},
                "to_revision": {"type": "integer", "minimum": 1},
            },
        },
    },
]


def _catalog_payload() -> dict[str, Any]:
    return {
        "engine": "sdc-game-engine",
        "version": __version__,
        "license": "MIT",
        "manifest_schema": SCHEMA_VERSION,
        "goals": list(VALID_GOALS),
        "default_goals": list(DEFAULT_GOALS),
        "tiers": list(VALID_TIERS),
        "splice_modes": ["flat", "skeleton"],
        "hardening_invariants": [
            "sculta_and_blender_subprocess_only",
            "bonedry_strict_always_forced",
            "unactuated_joints_auto_locked",
            "khr_mesh_quantization_forbidden_mid_pipeline",
            "auto_jpeg_webp_to_png_before_hullyeah",
            "isolated_per_part_ao_tier1_and_tier2",
            "godot_115869_node_only_collision_suffix",
            "param_bones_array_plus_legacy_bone",
        ],
    }


def _tool_result(payload: dict[str, Any], *, is_error: bool = False) -> dict[str, Any]:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, indent=2)}],
        "isError": is_error,
    }


class SdcMcpServer:
    """Stateless JSON-RPC 2.0 dispatcher backed by `AssetPlanner`."""

    def __init__(self, planner: AssetPlanner | None = None) -> None:
        self.planner = planner or AssetPlanner()

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        msg_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        # Notifications carry no `id` and expect no reply.
        if msg_id is None:
            return None

        if method == "initialize":
            client_ver = str(params.get("protocolVersion", PROTOCOL_VERSION))
            return _ok(
                msg_id,
                {
                    "protocolVersion": client_ver or PROTOCOL_VERSION,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "sdc-game-engine", "version": __version__},
                },
            )
        if method == "ping":
            return _ok(msg_id, {})
        if method == "tools/list":
            return _ok(msg_id, {"tools": TOOLS_SPEC})
        if method == "tools/call":
            name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            return _ok(msg_id, self._call_tool(name, args))

        return _err(msg_id, -32601, f"Method not found: {method!r}")

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "achieve":
                if "asset" not in args:
                    return _tool_result({"ok": False, "error": "Missing required argument 'asset'"}, is_error=True)
                ov = args.get("overrides") or {}
                goals = tuple(args["goals"]) if args.get("goals") else DEFAULT_GOALS
                req = BuildRequest(
                    asset=args["asset"],
                    goals=goals,
                    tier=args.get("tier", "fast"),
                    mode=args.get("mode"),
                    bake_res=args.get("bake_res"),
                    ao_mode=args.get("ao_mode"),
                    explode_ao=args.get("explode_ao"),
                    max_hulls=args.get("max_hulls"),
                    hero_res=int(args.get("hero_res", 2048)),
                    hero_downsample=int(args.get("hero_downsample", 0)),
                    hero_spp=int(args.get("hero_spp", 24)),
                    hero_isolate_ao=bool(args.get("hero_isolate_ao", True)),
                    preview_res=str(args.get("preview_res", "640x640")),
                    preview_sheet=args.get("preview_sheet", "4view"),
                    plan_only=bool(args.get("plan_only", False)),
                    refresh=bool(args.get("refresh", False)),
                    expected_revision=args.get("expected_revision"),
                    out_glb=Path(args["out_glb"]) if args.get("out_glb") else None,
                    geometry_override=ov.get("geometry_code"),
                    detail_hi_override=ov.get("detail_hi_code"),
                    manifest_patch=ov.get("manifest_patch") or {},
                )
                return _tool_result(self.planner.build(req))

            if name == "inspect":
                if args.get("catalog"):
                    return _tool_result(_catalog_payload())
                if args.get("doctor"):
                    return _tool_result(run_doctor(self.planner.cfg))
                if not args.get("asset"):
                    return _tool_result(
                        {"ok": False, "error": "Supply 'asset', 'catalog: true', or 'doctor: true'"},
                        is_error=True,
                    )
                return _tool_result(
                    self.planner.inspect(
                        str(args["asset"]),
                        revision=args.get("revision"),
                        include_history=bool(args.get("history", False)),
                    )
                )

            if name == "rollback":
                if not args.get("asset"):
                    return _tool_result({"ok": False, "error": "Missing required argument 'asset'"}, is_error=True)
                return _tool_result(
                    self.planner.rollback(str(args["asset"]), to_revision=args.get("to_revision"))
                )

            return _tool_result({"ok": False, "error": f"Unknown tool: {name!r}"}, is_error=True)

        except BuildStageError as exc:
            return _tool_result(
                {
                    "ok": False,
                    "error_kind": "BuildStageError",
                    "failed_stage": exc.stage,
                    "active_revision_preserved": exc.active_revision,
                    "failed_dir": str(exc.failed_dir),
                    "error": str(exc),
                },
                is_error=True,
            )
        except RevisionConflictError as exc:
            return _tool_result(
                {"ok": False, "error_kind": "RevisionConflictError", "error": str(exc)},
                is_error=True,
            )
        except Exception as exc:
            return _tool_result(
                {"ok": False, "error_kind": type(exc).__name__, "error": str(exc)},
                is_error=True,
            )

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        if stdin is None and hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        if stdout is None and hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        inp = stdin or sys.stdin
        out = stdout or sys.stdout
        for raw_line in inp:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as exc:
                reply = _err(None, -32700, f"Parse error: {exc}")
                out.write(json.dumps(reply, separators=(",", ":")) + "\n")
                out.flush()
                continue
            if not isinstance(msg, dict):
                reply = _err(None, -32600, "Invalid Request: expected JSON object")
                out.write(json.dumps(reply, separators=(",", ":")) + "\n")
                out.flush()
                continue
            reply = self.handle_message(msg)
            if reply is not None:
                out.write(json.dumps(reply, separators=(",", ":")) + "\n")
                out.flush()


def _ok(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _err(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="sdc-mcp", description="SDC Game Engine stdio MCP server.")
    ap.add_argument("--artifacts-dir", type=Path, default=None)
    args = ap.parse_args(argv)
    planner = AssetPlanner(ToolchainConfig.discover(), artifacts_dir=args.artifacts_dir)
    SdcMcpServer(planner).serve_stdio()


if __name__ == "__main__":
    main()
