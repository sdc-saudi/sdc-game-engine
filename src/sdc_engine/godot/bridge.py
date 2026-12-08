"""Abstract dual-mode `GodotBridge` control-plane interface (MIT).

Supports:
  - `GdCliBridge` (`@spardanviro/gdcli`, Apache-2.0): primary live-editor bridge
    providing native Ctrl+Z undo, transactional batch rollback, file-guard hooks
    blocking raw disk writes behind an open editor, `@tool` Allow gate, and live
    runtime steering/debugging (`game_input`, `game_breakpoint`, `game_locals`,
    `game_screenshot`).
  - `HeadlessBridge`: mandatory zero-plugin headless CLI fallback + Godot's
    built-in LSP (port 6005) and DAP (port 6006).
  - `NpMcpBridge`: reserved adapter slot for `NPGameDev/godot-mcp-server` when
    scaling to multi-worktree parallel agent swarms.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

BridgeMode = Literal["gdcli", "headless", "np_mcp"]

EDITOR_PROTECTED_SUFFIXES = (".tscn", ".tres", ".godot", ".cfg")


class BridgeUnavailableError(RuntimeError):
    """Raised when a requested Godot bridge backend is not installed or unreachable."""


class FileGuardError(RuntimeError):
    """Raised when attempting a raw disk write to a Godot file while an editor is open."""


@dataclass(frozen=True)
class BridgeResult:
    mode: BridgeMode
    action: str
    ok: bool
    exit_code: int
    elapsed_ms: float
    stdout: str = ""
    stderr: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "action": self.action,
            "ok": self.ok,
            "exit_code": self.exit_code,
            "elapsed_ms": self.elapsed_ms,
            "data": self.data,
            "stderr_tail": self.stderr[-600:] if self.stderr else "",
        }


class GodotBridge(ABC):
    """Abstract control-plane contract shared across live and headless Godot backends."""

    @property
    @abstractmethod
    def mode(self) -> BridgeMode:
        """Return bridge identifier (`gdcli`, `headless`, or `np_mcp`)."""

    @abstractmethod
    def health(self, project_dir: Path) -> BridgeResult:
        """Probe binary availability and (for live bridges) active editor connection."""

    @abstractmethod
    def is_editor_connected(self, project_dir: Path) -> bool:
        """Return True if a live Godot editor session is actively serving `project_dir`."""

    @abstractmethod
    def import_assets(self, project_dir: Path, *, timeout_s: int = 120) -> BridgeResult:
        """Trigger Godot asset re-import (`--headless --import` or live filesystem scan)."""

    @abstractmethod
    def run_command(
        self,
        project_dir: Path,
        command: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: int = 60,
    ) -> BridgeResult:
        """Execute a single structured bridge operation (e.g. `node_create`, `game_input`)."""

    @abstractmethod
    def run_batch(
        self,
        project_dir: Path,
        operations: list[dict[str, Any]],
        *,
        rollback_on_error: bool = True,
        timeout_s: int = 120,
    ) -> BridgeResult:
        """Execute an ordered list of operations; live bridges roll back atomically on failure."""

    @abstractmethod
    def run_script(
        self,
        project_dir: Path,
        res_script: str,
        *,
        headless: bool = True,
        env_extra: dict[str, str] | None = None,
        timeout_s: int = 60,
    ) -> BridgeResult:
        """Execute a Godot `SceneTree` script (`res://...gd`)."""

    @abstractmethod
    def capture_screenshot(
        self,
        project_dir: Path,
        out_png: Path,
        *,
        script_res: str | None = None,
        timeout_s: int = 40,
    ) -> BridgeResult:
        """Capture a rendered proof screenshot (via live `game_screenshot` or `frame_post_draw`)."""

    def assert_safe_for_disk_write(self, project_dir: Path, target_path: Path) -> None:
        """Block raw disk mutations to scene/resource/project files while editor is live."""
        if target_path.suffix.lower() not in EDITOR_PROTECTED_SUFFIXES:
            return
        if self.is_editor_connected(project_dir):
            raise FileGuardError(
                f"File-guard blocked raw disk write to {target_path.name!r} while a live Godot "
                f"editor is connected via {self.mode!r}. Route mutations through `bridge.run_command` "
                "or `bridge.run_batch` to preserve Ctrl+Z undo & transactional rollback."
            )


class NpMcpBridge(GodotBridge):
    """Reserved future adapter slot for `NPGameDev/godot-mcp-server` (multi-worktree swarms)."""

    @property
    def mode(self) -> BridgeMode:
        return "np_mcp"

    def _not_implemented(self) -> BridgeResult:
        raise BridgeUnavailableError(
            "NpMcpBridge (`@npgamedev/godot-mcp-server`) is a reserved adapter slot for future "
            "multi-worktree agent swarms. Use `gdcli` (primary live bridge) or `headless` fallback."
        )

    def health(self, project_dir: Path) -> BridgeResult:
        return BridgeResult(
            mode="np_mcp",
            action="health",
            ok=False,
            exit_code=1,
            elapsed_ms=0.0,
            data={"status": "reserved_slot", "package": "@npgamedev/godot-mcp-server"},
        )

    def is_editor_connected(self, project_dir: Path) -> bool:
        return False

    def import_assets(self, project_dir: Path, *, timeout_s: int = 120) -> BridgeResult:
        return self._not_implemented()

    def run_command(
        self, project_dir: Path, command: str, params: dict[str, Any] | None = None, *, timeout_s: int = 60
    ) -> BridgeResult:
        return self._not_implemented()

    def run_batch(
        self,
        project_dir: Path,
        operations: list[dict[str, Any]],
        *,
        rollback_on_error: bool = True,
        timeout_s: int = 120,
    ) -> BridgeResult:
        return self._not_implemented()

    def run_script(
        self,
        project_dir: Path,
        res_script: str,
        *,
        headless: bool = True,
        env_extra: dict[str, str] | None = None,
        timeout_s: int = 60,
    ) -> BridgeResult:
        return self._not_implemented()

    def capture_screenshot(
        self, project_dir: Path, out_png: Path, *, script_res: str | None = None, timeout_s: int = 40
    ) -> BridgeResult:
        return self._not_implemented()
