"""End-to-end AI agent verification & repair loop over UVIL's native MCP stdio server.

Zero-network runnable demo (`python examples/mcp_agent_demo.py`):
1. Spawns `python -m uvil.cli.main mcp --state <tmp>` over stdio JSON-RPC 2.0.
2. Checks a buggy Boogie procedure via `uvil_check` and receives a structured I6
   counterexample valuation.
3. Repairs the procedure and re-verifies with `--proofs` and Lean 4 kernel
   escalation (if `elan`/`lean` is installed on this host).
4. Re-checks to demonstrate zero-solver-cost `oblid:` incremental cache reuse.
5. Verifies the hash-chained guarantee ledger via `uvil_ledger_verify`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

BUGGY_PROG = """
procedure bounded_inc(x: int)
  requires x >= 0
{
  var y: int;
  y := x + 1;
  assert y >= 2;
}
"""

REPAIRED_PROG = """
procedure bounded_inc(x: int)
  requires x >= 1
{
  var y: int;
  y := x + 1;
  assert y >= 2;
}
"""


class McpClient:
    """Minimal JSON-RPC 2.0 stdio client for `uvil mcp`."""

    def __init__(self, state_dir: Path) -> None:
        self._next_id = 1
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvil.cli.main", "mcp", "--state", str(state_dir)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        req_id = self._next_id
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise RuntimeError(f"MCP server closed unexpectedly: {stderr}")
        return json.loads(line)

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(msg) + "\n")
        self.proc.stdin.flush()

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        resp = self.request("tools/call", {"name": name, "arguments": arguments})
        if "error" in resp:
            raise RuntimeError(f"JSON-RPC error: {resp['error']}")
        result = resp["result"]
        if result.get("isError"):
            raise RuntimeError(f"Tool error: {result['content']}")
        return dict(result["structuredContent"])

    def close(self) -> None:
        if self.proc.stdin:
            self.proc.stdin.close()
        self.proc.wait(timeout=10)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="uvil-mcp-demo-") as tmp:
        state_dir = Path(tmp) / ".uvil"
        client = McpClient(state_dir)
        try:
            init = client.request(
                "initialize",
                {"protocolVersion": "2024-11-05", "clientInfo": {"name": "demo", "version": "1.0"}},
            )
            client.notify("notifications/initialized")
            print(f"[mcp] connected: {init['result']['serverInfo']}")

            caps = client.call_tool("uvil_capabilities", {})
            lean_avail = caps["tools"]["lean4"]["status"] == "available"
            print(
                f"[mcp] z3={caps['tools']['z3']['status']} lean4={caps['tools']['lean4']['status']}"
            )

            first = client.call_tool(
                "uvil_check",
                {"source": BUGGY_PROG, "language": "bpl", "proofs": True},
            )
            print(
                f"[step 1: buggy] ok={first['ok']} status={first['verdicts'][0]['status']} "
                f"cex={first['counterexamples'][0]['valuation']}"
            )
            assert not first["ok"]

            second = client.call_tool(
                "uvil_check",
                {
                    "source": REPAIRED_PROG,
                    "language": "bpl",
                    "proofs": True,
                    "escalate_lean": lean_avail,
                },
            )
            print(
                f"[step 2: repaired] ok={second['ok']} status={second['verdicts'][0]['status']} "
                f"proofs={len(second['proofs'])} lean_escalation={second.get('lean_escalation')}"
            )
            assert second["ok"]

            third = client.call_tool(
                "uvil_check",
                {"source": REPAIRED_PROG, "language": "bpl"},
            )
            print(
                f"[step 3: incremental] reused={third['incremental']['reused']} "
                f"recomputed={third['incremental']['recomputed']}"
            )
            assert third["incremental"]["reused"] == 1

            ledger = client.call_tool("uvil_ledger_verify", {})
            print(
                f"[step 4: ledger] ok={ledger['ok']} "
                f"entries={ledger['entries']} head={ledger['head'][:16]}"
            )
            assert ledger["ok"]
        finally:
            client.close()


if __name__ == "__main__":
    main()
