"""End-to-end tests for UvilService, MCP stdio server, local HTTP JSON API, and CLI --json."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

from typer.testing import CliRunner

from uvil.cli import app
from uvil.http_server import create_http_server
from uvil.mcp_server import UvilMcpServer
from uvil.service import UvilService

runner = CliRunner()

BUGGY_BOOGIE = """
procedure clamp_pos(x: int)
  requires x >= -1
{
  assert x >= 0;
}
"""

FIXED_BOOGIE = """
procedure clamp_pos(x: int)
  requires x >= 0
{
  assert x >= 0;
}
"""


def test_uvil_service_agent_repair_loop_and_inspection(tmp_path: Path) -> None:
    svc = UvilService(state=tmp_path / ".uvil")
    svc.init()
    caps = svc.capabilities()
    assert caps["tools"]["z3"]["status"] == "available"

    buggy = svc.check(source=BUGGY_BOOGIE, language="bpl", proofs=True)
    assert buggy["ok"] is False
    assert buggy["verdicts"][0]["status"] == "refuted"
    assert len(buggy["counterexamples"]) == 1
    assert buggy["counterexamples"][0]["valuation"]["x"]["args"] == [-1]

    fixed = svc.check(source=FIXED_BOOGIE, language="bpl", proofs=True)
    assert fixed["ok"] is True
    assert fixed["verdicts"][0]["status"] == "discharged"
    assert len(fixed["proofs"]) == 1

    # Inspect the stored I4 obligation & I5 proof from CAS
    obl_ref = fixed["verdicts"][0]["obligation_ref"]
    inspected = svc.inspect_artifact(obl_ref)
    assert inspected["uvil_type"] == "obligation"

    # Incremental cache reuse on second run
    cached = svc.check(source=FIXED_BOOGIE, language="bpl")
    assert cached["incremental"]["reused"] == 1

    assert svc.ledger_verify()["ok"] is True
    g = svc.guarantees()
    assert g["counts"]["G1"] >= 1


def test_mcp_server_in_process_and_live_stdio_subprocess(tmp_path: Path) -> None:
    state = tmp_path / ".uvil"
    srv = UvilMcpServer(state=state)

    init_resp = srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        }
    )
    assert init_resp is not None
    assert init_resp["result"]["protocolVersion"] == "2024-11-05"
    assert srv.handle_message({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None

    tools_resp = srv.handle_message({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert tools_resp is not None
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert {
        "uvil_capabilities",
        "uvil_check",
        "uvil_check_lean",
        "uvil_import_vc",
        "uvil_verify_project",
        "uvil_inspect",
        "uvil_guarantees",
        "uvil_attest",
        "uvil_ledger_verify",
    } <= tool_names

    call_resp = srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "uvil_check",
                "arguments": {"source": BUGGY_BOOGIE, "language": "boogie"},
            },
        }
    )
    assert call_resp is not None
    assert call_resp["result"]["isError"] is False
    assert call_resp["result"]["structuredContent"]["verdicts"][0]["status"] == "refuted"

    # Unknown tool returns an MCP tool error payload cleanly without crashing
    err_resp = srv.handle_message(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "no_such_tool", "arguments": {}},
        }
    )
    assert err_resp is not None
    assert err_resp["result"]["isError"] is True

    # Real stdio subprocess test
    reqs = (
        "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "uvil_check",
                            "arguments": {"source": FIXED_BOOGIE, "language": "bpl"},
                        },
                    }
                ),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "resources/read",
                        "params": {"uri": "uvil://ledger/summary"},
                    }
                ),
            ]
        )
        + "\n"
    )
    proc = subprocess.run(
        [sys.executable, "-m", "uvil.cli.main", "mcp", "--state", str(state)],
        input=reqs,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    lines = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 3
    assert lines[1]["result"]["structuredContent"]["ok"] is True
    ledger_json = json.loads(lines[2]["result"]["contents"][0]["text"])
    assert ledger_json["ok"] is True


def test_http_json_server_endpoints(tmp_path: Path) -> None:
    server = create_http_server("127.0.0.1", 0, state=tmp_path / ".uvil")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(f"{base}/v1/health", timeout=5) as resp:
            assert resp.status == 200
            assert json.loads(resp.read().decode("utf-8"))["status"] == "ok"

        req = urllib.request.Request(
            f"{base}/v1/check",
            data=json.dumps({"source": FIXED_BOOGIE, "language": "bpl"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
            assert payload["ok"] is True
            obl_ref = payload["verdicts"][0]["obligation_ref"]

        encoded_ref = urllib.parse.quote(obl_ref, safe="")
        with urllib.request.urlopen(f"{base}/v1/artifacts/{encoded_ref}", timeout=5) as resp:
            art = json.loads(resp.read().decode("utf-8"))
            assert art["uvil_type"] == "obligation"

        with urllib.request.urlopen(f"{base}/v1/ledger/verify", timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8"))["ok"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_cli_doctor_and_mcp_print_config_and_check_json(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(app, ["init"]).exit_code == 0

    doc = runner.invoke(app, ["doctor", "--json"])
    assert doc.exit_code == 0, doc.output
    assert json.loads(doc.output)["tools"]["z3"]["status"] == "available"

    cfg = runner.invoke(app, ["mcp", "--print-config"])
    assert cfg.exit_code == 0, cfg.output
    assert "uvil" in json.loads(cfg.output)["mcpServers"]

    uvx_cfg = runner.invoke(app, ["mcp", "--print-config", "--mode", "uvx"])
    assert uvx_cfg.exit_code == 0, uvx_cfg.output
    uvx_json = json.loads(uvx_cfg.output)["mcpServers"]["uvil"]
    assert uvx_json["command"] == "uvx"
    assert "uvil[smt]" in uvx_json["args"]

    bad_cfg = runner.invoke(app, ["mcp", "--print-config", "--mode", "invalid"])
    assert bad_cfg.exit_code != 0

    bpl = tmp_path / "p.bpl"
    bpl.write_text(FIXED_BOOGIE, encoding="utf-8")
    chk = runner.invoke(app, ["check", str(bpl), "--proofs", "--json"])
    assert chk.exit_code == 0, chk.output
    data = json.loads(chk.output)
    assert data["ok"] is True
    assert len(data["proofs"]) == 1
