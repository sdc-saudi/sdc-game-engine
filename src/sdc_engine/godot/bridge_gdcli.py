"""Primary live-editor Godot bridge adapter for `spardanviro/GodotCli` (`gd`, Apache-2.0).

Features exposed through the `GodotBridge` protocol:
  - Native Godot Ctrl+Z undo stack integrity on all 72 structured editor ops.
  - Transactional batch rollback (`batch` command) when any step fails.
  - Live editor status & file-guard detection (`is_editor_connected()`).
  - Live runtime steering & debugging helpers (`game_input`, `game_breakpoint`,
    `game_locals`, `game_screenshot`).
  - Bridge addon installation (`gd bridge install`) & headless host lifecycle
    (`gd host start` / `gd host stop`).
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Literal

from sdc_engine.config import ToolchainConfig
from sdc_engine.godot.bridge import (
    BridgeMode,
    BridgeResult,
    BridgeUnavailableError,
    GodotBridge,
)
from sdc_engine.godot.bridge_headless import HeadlessBridge, extract_godot_errors
from sdc_engine.platform_paths import wrap_node_or_cmd


def _parse_json_maybe(text: str) -> dict[str, Any]:
    s = text.strip()
    if not s:
        return {}
    try:
        parsed = json.loads(s)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except json.JSONDecodeError:
        return {"raw": s}


class GdCliBridge(GodotBridge):
    """Subprocess wrapper around pinned `@spardanviro/gdcli` (`gd 0.4.x`)."""

    def __init__(self, gd_bin: Path, godot_bin: Path | None = None) -> None:
        self.gd_bin = gd_bin
        self.godot_bin = godot_bin

    @property
    def mode(self) -> BridgeMode:
        return "gdcli"

    def _base_cmd(self, project_dir: Path | None, *, timeout_s: int | None = None) -> list[str]:
        cmd = wrap_node_or_cmd(self.gd_bin, ["--json"])
        if project_dir is not None:
            cmd.extend(["--project", str(project_dir.resolve())])
        if self.godot_bin is not None:
            cmd.extend(["--godot", str(self.godot_bin)])
        if timeout_s is not None:
            cmd.extend(["--timeout", str(timeout_s)])
        return cmd

    def _run(
        self,
        action: str,
        project_dir: Path | None,
        sub_args: list[str],
        *,
        env_extra: dict[str, str] | None = None,
        timeout_s: int = 60,
        pass_gd_timeout: bool = True,
    ) -> BridgeResult:
        cmd = [
            *self._base_cmd(project_dir, timeout_s=timeout_s if pass_gd_timeout else None),
            *sub_args,
        ]
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        t0 = time.perf_counter()
        proc = subprocess.run(
            cmd,
            check=False,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s + 15,
        )
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        parsed = _parse_json_maybe(proc.stdout)
        err_lines = extract_godot_errors(proc.stdout, proc.stderr)
        envelope_ok = parsed.get("success", parsed.get("ok", True)) is not False
        ok_flag = proc.returncode == 0 and envelope_ok and not err_lines
        return BridgeResult(
            mode="gdcli",
            action=action,
            ok=ok_flag,
            exit_code=proc.returncode,
            elapsed_ms=ms,
            stdout=proc.stdout,
            stderr=proc.stderr,
            data={"cmd": cmd, "response": parsed, "error_lines": err_lines},
        )

    def version(self) -> str:
        proc = subprocess.run(
            wrap_node_or_cmd(self.gd_bin, ["--version"]),
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        return (proc.stdout or proc.stderr).strip().splitlines()[0] if (proc.stdout or proc.stderr) else ""

    def health(self, project_dir: Path) -> BridgeResult:
        ver = self.version()
        st = self._run("status", project_dir, ["status"], timeout_s=10)
        connected = self._status_has_editor(st, project_dir)
        addon_dir = project_dir / "addons" / "gdcli"
        return BridgeResult(
            mode="gdcli",
            action="health",
            ok=bool(ver),
            exit_code=0 if ver else 1,
            elapsed_ms=st.elapsed_ms,
            stdout=st.stdout,
            stderr=st.stderr,
            data={
                "gd_bin": str(self.gd_bin),
                "version": ver,
                "addon_installed": addon_dir.is_dir(),
                "editor_connected": connected,
                "status_payload": st.data.get("response", {}),
                "mcp_cmd": [str(self.gd_bin), "mcp", "--tools", "core,game,test"],
            },
        )

    def _status_has_editor(self, res: BridgeResult, project_dir: Path) -> bool:
        if res.exit_code != 0:
            return False
        payload = res.data.get("response", {})
        if payload.get("success") is False:
            return False
        inner = payload.get("data") if isinstance(payload.get("data"), dict) else payload
        editors = inner.get("editors") or inner.get("instances") or []
        if isinstance(editors, list) and editors:
            resolved = str(project_dir.resolve())
            for ed in editors:
                if not isinstance(ed, dict):
                    return True
                epath = str(ed.get("project") or ed.get("projectPath") or "")
                if not epath or str(Path(epath).resolve()) == resolved:
                    return True
        return bool(inner.get("connected") is True)

    def is_editor_connected(self, project_dir: Path) -> bool:
        try:
            st = self._run("status", project_dir, ["status"], timeout_s=5)
            return self._status_has_editor(st, project_dir)
        except (OSError, subprocess.SubprocessError):
            return False

    def install_addon(self, project_dir: Path, *, force: bool = False, dry_run: bool = False) -> BridgeResult:
        args = ["bridge", "install"]
        if force:
            args.append("--force")
        if dry_run:
            args.append("--dry-run")
        else:
            args.append("--yes")
        return self._run("bridge_install", project_dir, args, timeout_s=30, pass_gd_timeout=False)

    def host_start(self, project_dir: Path, *, timeout_s: int = 30) -> BridgeResult:
        return self._run("host_start", project_dir, ["host", "start"], timeout_s=timeout_s)

    def host_stop(self, project_dir: Path, *, timeout_s: int = 15) -> BridgeResult:
        return self._run("host_stop", project_dir, ["host", "stop"], timeout_s=timeout_s)

    def import_assets(self, project_dir: Path, *, timeout_s: int = 120) -> BridgeResult:
        return self._run("import_assets", project_dir, ["import"], timeout_s=timeout_s)

    def run_command(
        self,
        project_dir: Path,
        command: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: int = 60,
    ) -> BridgeResult:
        args = ["command", command]
        if params:
            args.extend(["--args", json.dumps(params, separators=(",", ":"))])
        return self._run(f"command:{command}", project_dir, args, timeout_s=timeout_s)

    def run_batch(
        self,
        project_dir: Path,
        operations: list[dict[str, Any]],
        *,
        rollback_on_error: bool = True,
        timeout_s: int = 120,
    ) -> BridgeResult:
        """Send an atomic transactional batch to the live Godot editor (rolls back on error)."""
        payload = {
            "steps": operations,
            "atomic": rollback_on_error,
        }
        return self.run_command(project_dir, "batch", payload, timeout_s=timeout_s)

    def run_script(
        self,
        project_dir: Path,
        res_script: str,
        *,
        headless: bool = True,
        env_extra: dict[str, str] | None = None,
        timeout_s: int = 60,
    ) -> BridgeResult:
        if headless:
            return self._run(
                f"exec:{res_script}",
                project_dir,
                ["exec", res_script],
                env_extra=env_extra,
                timeout_s=timeout_s,
            )
        if self.godot_bin is None:
            raise BridgeUnavailableError("Windowed script execution requires `godot_bin`")
        return HeadlessBridge(self.godot_bin).run_script(
            project_dir, res_script, headless=False, env_extra=env_extra, timeout_s=timeout_s
        )

    # Convenience wrappers for live runtime steering & debugging
    def game_input(self, project_dir: Path, params: dict[str, Any]) -> BridgeResult:
        return self.run_command(project_dir, "game_input", params)

    def game_breakpoint(self, project_dir: Path, script_res: str, line: int) -> BridgeResult:
        return self.run_command(project_dir, "game_breakpoint", {"script": script_res, "line": line})

    def game_locals(self, project_dir: Path) -> BridgeResult:
        return self.run_command(project_dir, "game_locals")

    def capture_screenshot(
        self,
        project_dir: Path,
        out_png: Path,
        *,
        script_res: str | None = None,
        timeout_s: int = 40,
    ) -> BridgeResult:
        out_png.parent.mkdir(parents=True, exist_ok=True)
        if self.is_editor_connected(project_dir):
            return self.run_command(
                project_dir,
                "game_screenshot",
                {"path": str(out_png.resolve())},
                timeout_s=timeout_s,
            )
        if self.godot_bin is not None:
            return HeadlessBridge(self.godot_bin).capture_screenshot(
                project_dir, out_png, script_res=script_res, timeout_s=timeout_s
            )
        return BridgeResult(
            mode="gdcli",
            action="capture_screenshot",
            ok=False,
            exit_code=1,
            elapsed_ms=0.0,
            stderr="No live editor connected and no godot_bin configured for fallback capture.",
        )


def select_bridge(
    cfg: ToolchainConfig | None = None,
    project_dir: Path | None = None,
    *,
    prefer: Literal["auto", "gdcli", "headless"] = "auto",
) -> GodotBridge:
    """Select active `GodotBridge` backend (`gdcli` live primary, `headless` mandatory fallback)."""
    tc = cfg or ToolchainConfig.discover()
    if prefer == "gdcli":
        if tc.gdcli is None:
            raise BridgeUnavailableError(
                "`gd` (@spardanviro/gdcli) not found. Run `sdc setup --with-gdcli`."
            )
        return GdCliBridge(tc.gdcli, tc.godot)
    if prefer == "headless":
        return HeadlessBridge(tc.require("godot"))

    # Auto mode: prefer GdCliBridge when installed AND an editor is actively connected;
    # otherwise fall back cleanly to zero-plugin HeadlessBridge for deterministic CI.
    if tc.gdcli is not None and project_dir is not None:
        candidate = GdCliBridge(tc.gdcli, tc.godot)
        if candidate.is_editor_connected(project_dir):
            return candidate
    return HeadlessBridge(tc.require("godot"))
