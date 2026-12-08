"""Single-entrypoint CLI for SDC Game Engine (`sdc`)."""

from __future__ import annotations

import argparse
import json
import sys

from sdc_engine import __version__
from sdc_engine.config import ToolchainConfig, run_doctor


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        prog="sdc",
        description="SDC Game Engine unified asset & Godot 4 pipeline CLI (MIT).",
    )
    ap.add_argument("--version", action="version", version=f"sdc {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Inspect toolchain binaries, lock pins, and Python deps.")
    p_doc.add_argument("--json", action="store_true", help="Emit raw JSON report.")

    args = ap.parse_args(argv)
    if args.command == "doctor":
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
        raise SystemExit(0 if rep["ok"] else 1)

    sys.exit(2)


if __name__ == "__main__":
    main()
