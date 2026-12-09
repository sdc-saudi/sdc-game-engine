"""Zero-plugin headless Godot CLI fallback + built-in LSP (6005) / DAP (6006)."""

from __future__ import annotations

import os
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import Any

from sdc_engine.godot.bridge import BridgeMode, BridgeResult, GodotBridge
from sdc_engine.platform_paths import is_linux

GODOT_ERROR_LINE_RE = re.compile(r"^\s*(SCRIPT ERROR|ERROR|SHADER ERROR):", re.MULTILINE)


def extract_godot_errors(stdout: str, stderr: str) -> list[str]:
    """Return every fatal Godot log line (Godot often exits 0 on script errors!)."""
    combined = stdout + "\n" + stderr
    return [ln for ln in combined.splitlines() if GODOT_ERROR_LINE_RE.match(ln)]


def is_tcp_port_open(port: int, host: str = "127.0.0.1", timeout_s: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout_s):
            return True
    except OSError:
        return False


class HeadlessBridge(GodotBridge):
    """Mandatory zero-plugin Godot CLI fallback + LSP/DAP lifecycle helpers."""

    def __init__(
        self,
        godot_bin: Path,
        *,
        lsp_port: int = 6005,
        dap_port: int = 6006,
    ) -> None:
        self.godot_bin = godot_bin
        self.lsp_port = lsp_port
        self.dap_port = dap_port

    @property
    def mode(self) -> BridgeMode:
        return "headless"

    def _run(
        self,
        action: str,
        args: list[str],
        *,
        env_extra: dict[str, str] | None = None,
        timeout_s: int = 90,
        wrap_timeout_cmd: bool = False,
    ) -> BridgeResult:
        cmd = [str(self.godot_bin), *args]
        env = dict(os.environ)
        if env_extra:
            env.update(env_extra)
        t0 = time.perf_counter()
        # Use Python's native cross-platform subprocess timeout (never POSIX `timeout`,
        # which clashes with Windows `timeout.exe` and is missing by default on macOS).
        _ = wrap_timeout_cmd
        proc = subprocess.run(
            cmd,
            check=False,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
        )
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        err_lines = extract_godot_errors(proc.stdout, proc.stderr)
        return BridgeResult(
            mode="headless",
            action=action,
            ok=(proc.returncode == 0 and not err_lines),
            exit_code=proc.returncode,
            elapsed_ms=ms,
            stdout=proc.stdout,
            stderr=proc.stderr,
            data={"cmd": cmd, "error_lines": err_lines},
        )

    def health(self, project_dir: Path) -> BridgeResult:
        res = self._run("health", ["--version"], timeout_s=10)
        ver = (res.stdout or res.stderr).strip().splitlines()[0] if (res.stdout or res.stderr) else ""
        return BridgeResult(
            mode="headless",
            action="health",
            ok=res.exit_code == 0,
            exit_code=res.exit_code,
            elapsed_ms=res.elapsed_ms,
            stdout=res.stdout,
            stderr=res.stderr,
            data={
                "godot_bin": str(self.godot_bin),
                "version": ver,
                "lsp_port": self.lsp_port,
                "lsp_listening": is_tcp_port_open(self.lsp_port),
                "dap_port": self.dap_port,
                "dap_listening": is_tcp_port_open(self.dap_port),
                "display": os.environ.get("DISPLAY"),
                "project_exists": (project_dir / "project.godot").is_file(),
            },
        )

    def is_editor_connected(self, project_dir: Path) -> bool:
        return False

    def import_assets(self, project_dir: Path, *, timeout_s: int = 120) -> BridgeResult:
        # Note: Godot --import prints non-fatal shader warnings occasionally, check rc & error_lines.
        return self._run(
            "import_assets",
            ["--headless", "--path", str(project_dir.resolve()), "--import"],
            timeout_s=timeout_s,
        )

    def run_command(
        self,
        project_dir: Path,
        command: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: int = 60,
    ) -> BridgeResult:
        p = params or {}
        if command == "import":
            return self.import_assets(project_dir, timeout_s=timeout_s)
        if command == "run_script" and "script" in p:
            return self.run_script(
                project_dir,
                str(p["script"]),
                headless=bool(p.get("headless", True)),
                timeout_s=timeout_s,
            )
        if command == "quit_after_frames":
            frames = int(p.get("frames", 5))
            scene = p.get("scene")
            args = ["--headless", "--path", str(project_dir.resolve()), "--quit-after", str(frames)]
            if scene:
                args.append(str(scene))
            return self._run("smoke_run", args, timeout_s=timeout_s)
        return BridgeResult(
            mode="headless",
            action=command,
            ok=False,
            exit_code=2,
            elapsed_ms=0.0,
            stderr=f"HeadlessBridge does not support live editor command {command!r}; use GdCliBridge (`gd`).",
            data={"unsupported_command": command},
        )

    def run_batch(
        self,
        project_dir: Path,
        operations: list[dict[str, Any]],
        *,
        rollback_on_error: bool = True,
        timeout_s: int = 120,
    ) -> BridgeResult:
        t0 = time.perf_counter()
        results: list[dict[str, Any]] = []
        for idx, op in enumerate(operations):
            cmd = str(op.get("command", ""))
            params = op.get("params") or {}
            r = self.run_command(project_dir, cmd, params, timeout_s=timeout_s)
            results.append(r.to_dict())
            if not r.ok:
                return BridgeResult(
                    mode="headless",
                    action="run_batch",
                    ok=False,
                    exit_code=r.exit_code,
                    elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    stderr=f"Batch failed at index {idx} ({cmd!r}); note HeadlessBridge has no undo rollback.",
                    data={"completed": idx, "results": results, "rollback_supported": False},
                )
        return BridgeResult(
            mode="headless",
            action="run_batch",
            ok=True,
            exit_code=0,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            data={"completed": len(operations), "results": results, "rollback_supported": False},
        )

    def run_script(
        self,
        project_dir: Path,
        res_script: str,
        *,
        headless: bool = True,
        env_extra: dict[str, str] | None = None,
        timeout_s: int = 60,
    ) -> BridgeResult:
        args = ["--path", str(project_dir.resolve()), "--script", res_script]
        if headless:
            args.insert(0, "--headless")
        return self._run(
            f"run_script:{res_script}",
            args,
            env_extra=env_extra,
            timeout_s=timeout_s,
            wrap_timeout_cmd=not headless,
        )

    def capture_screenshot(
        self,
        project_dir: Path,
        out_png: Path,
        *,
        script_res: str | None = None,
        timeout_s: int = 40,
    ) -> BridgeResult:
        if is_linux() and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            return BridgeResult(
                mode="headless",
                action="capture_screenshot",
                ok=False,
                exit_code=1,
                elapsed_ms=0.0,
                stderr=(
                    "Cannot render screenshot without DISPLAY/WAYLAND_DISPLAY "
                    "(Godot --headless uses dummy renderer and produces empty images)."
                ),
                data={"error_code": "HEADLESS_NO_DISPLAY"},
            )
        if not script_res:
            return BridgeResult(
                mode="headless",
                action="capture_screenshot",
                ok=False,
                exit_code=2,
                elapsed_ms=0.0,
                stderr="HeadlessBridge.capture_screenshot requires `script_res` (frame_post_draw SceneTree script).",
            )
        out_png.parent.mkdir(parents=True, exist_ok=True)
        return self.run_script(
            project_dir,
            script_res,
            headless=False,
            env_extra={"SDC_CAPTURE_OUT": str(out_png.resolve()), "SDC_CAPTURE_DIR": str(out_png.parent.resolve())},
            timeout_s=timeout_s,
        )

    def lsp_dap_command(self, project_dir: Path) -> list[str]:
        """Return exact command to host Godot's official headless LSP + DAP servers."""
        return [
            str(self.godot_bin),
            "--editor",
            "--headless",
            "--lsp-port",
            str(self.lsp_port),
            "--dap-port",
            str(self.dap_port),
            "--path",
            str(project_dir.resolve()),
        ]

    def probe_lsp_startup(self, project_dir: Path, *, wait_s: float = 12.0) -> dict[str, Any]:
        """Start headless LSP/DAP briefly, confirm TCP listener binds, then cleanly terminate."""
        cmd = self.lsp_dap_command(project_dir)
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        lsp_up = False
        try:
            deadline = time.monotonic() + wait_s
            while time.monotonic() < deadline:
                if proc.poll() is not None:
                    break
                if is_tcp_port_open(self.lsp_port):
                    lsp_up = True
                    break
                time.sleep(0.2)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
        return {
            "ok": lsp_up,
            "lsp_port": self.lsp_port,
            "dap_port": self.dap_port,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "cmd": cmd,
        }
