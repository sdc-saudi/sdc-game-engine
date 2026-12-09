"""Out-of-process CLI worker wrappers for pure-Rust 3D engines & opt-in Tier-2 baker."""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class WorkerResult:
    tool: str
    cmd: tuple[str, ...]
    exit_code: int
    elapsed_ms: float
    stdout: str
    stderr: str
    outputs: dict[str, str]
    metrics: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.tool,
            "cmd": list(self.cmd),
            "exit_code": self.exit_code,
            "elapsed_ms": self.elapsed_ms,
            "outputs": self.outputs,
            "metrics": self.metrics,
        }


def exec_subprocess(
    tool: str,
    cmd: list[str],
    *,
    cwd: Path | None = None,
    stdin_text: str | None = None,
    timeout_s: int = 120,
    allowed_exits: tuple[int, ...] = (0,),
) -> tuple[int, float, str, str]:
    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        input=stdin_text,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_s,
    )
    ms = round((time.perf_counter() - t0) * 1000.0, 2)
    if proc.returncode not in allowed_exits:
        tail_out = proc.stdout[-1200:].strip()
        tail_err = proc.stderr[-1200:].strip()
        raise RuntimeError(
            f"{tool} failed (exit={proc.returncode}, {ms} ms)\n"
            f"CMD: {' '.join(cmd)}\n"
            f"STDOUT: {tail_out}\nSTDERR: {tail_err}"
        )
    return proc.returncode, ms, proc.stdout, proc.stderr
