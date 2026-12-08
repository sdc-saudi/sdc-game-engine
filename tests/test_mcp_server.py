"""Protocol & stdio subprocess integration tests for clean-room `sdc-mcp` server."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from sdc_engine.config import ToolchainConfig
from sdc_engine.mcp_server import SdcMcpServer
from sdc_engine.planner import AssetPlanner


def test_mcp_protocol_in_memory(tmp_path: Path) -> None:
    srv = SdcMcpServer(AssetPlanner(artifacts_dir=tmp_path / "art"))
    stream_in = io.StringIO(
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
                json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
                json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "inspect", "arguments": {"catalog": True}}}),
                json.dumps({"jsonrpc": "2.0", "id": 5, "method": "no/such"}),
                "{broken json",
            ]
        )
        + "\n"
    )
    stream_out = io.StringIO()
    srv.serve_stdio(stdin=stream_in, stdout=stream_out)
    replies = [json.loads(ln) for ln in stream_out.getvalue().strip().splitlines()]
    assert len(replies) == 6  # notification produces no response
    assert replies[0]["result"]["serverInfo"]["name"] == "sdc-game-engine"
    assert replies[1]["result"] == {}
    assert [t["name"] for t in replies[2]["result"]["tools"]] == ["achieve", "inspect", "rollback"]
    cat = json.loads(replies[3]["result"]["content"][0]["text"])
    assert cat["license"] == "MIT"
    assert "isolated_per_part_ao_tier1_and_tier2" in cat["hardening_invariants"]
    assert replies[4]["error"]["code"] == -32601
    assert replies[5]["error"]["code"] == -32700


def test_mcp_stdio_subprocess_achieve_and_rollback(tmp_path: Path) -> None:
    tc = ToolchainConfig.discover()
    if not tc.sculta:
        pytest.skip("sculta binary not built")

    art = tmp_path / "mcp_art"
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "achieve", "arguments": {"asset": "hero_turret", "goals": ["cad"]}},
        },
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "achieve", "arguments": {"asset": "hero_turret", "goals": ["cad"]}},
        },
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "achieve",
                "arguments": {
                    "asset": "hero_turret",
                    "goals": ["cad"],
                    "overrides": {"geometry_code": "bad = @@@"},
                },
            },
        },
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "tools/call",
            "params": {"name": "inspect", "arguments": {"asset": "hero_turret", "history": True}},
        },
    ]
    proc = subprocess.run(
        [sys.executable, "-m", "sdc_engine.mcp_server", "--artifacts-dir", str(art)],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    replies = [json.loads(ln) for ln in proc.stdout.strip().splitlines()]
    b1 = json.loads(replies[1]["result"]["content"][0]["text"])
    b2 = json.loads(replies[2]["result"]["content"][0]["text"])
    b_err_wrap = replies[3]["result"]
    b_err = json.loads(b_err_wrap["content"][0]["text"])
    insp = json.loads(replies[4]["result"]["content"][0]["text"])

    assert b1["revision"] == 1 and b1["ran_stages"] == ["cad"]
    assert b2["revision"] == 1 and b2["reused_revision"] is True and b2["ran_stages"] == []
    assert b_err_wrap["isError"] is True and b_err["failed_stage"] == "cad"
    assert b_err["active_revision_preserved"] == 1
    assert insp["current_revision"] == 1 and insp["failed_count"] == 1
