"""Zero-dependency Model Context Protocol (MCP) JSON-RPC 2.0 server over stdio.

Exposes UVIL's verification, incremental caching, VC-import, counterexample/
diagnostic inspection, Lean/Isabelle kernel escalation, guarantee ledger, and
project verification capabilities to AI coding & verification agents.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, TextIO

from .service import UvilService

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")

_TOOLS: tuple[dict[str, Any], ...] = (
    {
        "name": "uvil_capabilities",
        "description": (
            "Report installed and pinned verification backends (Z3, cvc5, Carcara, "
            "Lean 4, Isabelle, Dafny, ESBMC, Verus) and workspace state."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "uvil_check",
        "description": (
            "Verify source code (inline source+language OR file paths / CAS IDs) via SMT "
            "with incremental oblid: caching, structured I6 counterexamples, I7 diagnostics, "
            "optional solver proof extraction, and optional Lean 4 kernel escalation."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "targets": {"type": "array", "items": {"type": "string"}},
                "source": {"type": "string"},
                "language": {
                    "type": "string",
                    "enum": [
                        "bpl",
                        "boogie",
                        "dfy",
                        "dafny",
                        "st",
                        "strata",
                        "rs",
                        "verus",
                        "c",
                        "smt2",
                    ],
                },
                "filename": {"type": "string"},
                "backend": {"type": "string", "enum": ["z3", "cvc5"], "default": "z3"},
                "incremental": {"type": "boolean", "default": True},
                "discipline": {"type": "string", "enum": ["none", "roundtrip"], "default": "none"},
                "timeout_s": {"type": "number"},
                "proofs": {"type": "boolean", "default": False},
                "escalate_lean": {"type": "boolean", "default": False},
                "dafny_mode": {
                    "type": "string",
                    "enum": ["auto", "subset", "prover-log"],
                    "default": "auto",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_check_lean",
        "description": "Attest obligations with the pinned Lean 4 kernel (optionally with --beq).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "targets": {"type": "array", "items": {"type": "string"}},
                "source": {"type": "string"},
                "language": {"type": "string"},
                "filename": {"type": "string"},
                "beq": {"type": "boolean", "default": False},
                "warm": {"type": "boolean", "default": False},
                "timeout_s": {"type": "number"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_check_isabelle",
        "description": "Attest obligations with the pinned Isabelle/HOL kernel.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "targets": {"type": "array", "items": {"type": "string"}},
                "source": {"type": "string"},
                "language": {"type": "string"},
                "filename": {"type": "string"},
                "timeout_s": {"type": "number"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_import_vc",
        "description": (
            "Ingest multi-query SMT-LIB2 sessions or extract VCs from external verifiers "
            "(Dafny /proverLog, Verus --log smt, ESBMC --smt-formula-only, Boogie) into CAS."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "source": {"type": "string"},
                "filename": {"type": "string", "default": "input.smt2"},
                "source_format": {
                    "type": "string",
                    "enum": ["auto", "smt2", "dafny", "boogie", "verus", "esbmc"],
                    "default": "auto",
                },
                "allow_raw": {"type": "boolean", "default": True},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_verify_project",
        "description": (
            "Discover and incrementally verify all matching files in a repository (using "
            "uvil.toml, Cargo.toml, compile_commands.json, and optional git diff filtering)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "root": {"type": "string", "default": "."},
                "paths": {"type": "array", "items": {"type": "string"}},
                "changed": {"type": "boolean", "default": False},
                "git_ref": {"type": "string"},
                "backend": {"type": "string", "enum": ["z3", "cvc5"]},
                "incremental": {"type": "boolean"},
                "discipline": {"type": "string", "enum": ["none", "roundtrip"]},
                "timeout_s": {"type": "number"},
                "proofs": {"type": "boolean"},
                "escalate_lean": {"type": "boolean"},
                "dafny_mode": {"type": "string", "enum": ["auto", "subset", "prover-log"]},
                "compile_commands": {"type": "string"},
                "sarif_out": {"type": "string"},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_inspect",
        "description": "Retrieve any content-addressed artifact (I1-I9) from the UVIL CAS by ID.",
        "inputSchema": {
            "type": "object",
            "properties": {"artifact_id": {"type": "string"}},
            "required": ["artifact_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_guarantees",
        "description": (
            "Classify the workspace guarantee ledger (G0-G4), optionally emitting "
            "or certifying via Lean 4."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "emit": {"type": "boolean", "default": False},
                "certify": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_attest",
        "description": (
            "Replay an offline kernel attestation (Lean 4, Isabelle/HOL, or Carcara/Alethe)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "expect_hash": {"type": "string"},
                "problem_path": {"type": "string"},
            },
            "required": ["target"],
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_ledger_verify",
        "description": "Verify the hash chain of the UVIL guarantee ledger (tamper detection).",
        "inputSchema": {
            "type": "object",
            "properties": {"expect_head": {"type": "string"}},
            "additionalProperties": False,
        },
    },
    {
        "name": "uvil_shadows",
        "description": (
            "Evaluate specification vacuity probes (R4 shadow set) on an I2 specification."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "spec_target": {"type": "string"},
                "backend": {"type": "string", "enum": ["z3", "cvc5"], "default": "z3"},
                "timeout_s": {"type": "number"},
            },
            "required": ["spec_target"],
            "additionalProperties": False,
        },
    },
)


def _jsonrpc_result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class UvilMcpServer:
    """In-memory and stdio-capable MCP server backed by `UvilService`."""

    def __init__(self, state: Path = Path(".uvil")) -> None:
        self.service = UvilService(state=state)

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC 2.0 request or notification."""
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}
        if not isinstance(method, str):
            return _jsonrpc_error(req_id, -32600, "Invalid Request: missing string method")
        if not isinstance(params, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params: expected JSON object")

        if method == "notifications/initialized":
            return None
        if method.startswith("notifications/") and req_id is None:
            return None

        if method == "initialize":
            requested = str(params.get("protocolVersion", SUPPORTED_PROTOCOL_VERSIONS[0]))
            chosen = (
                requested
                if requested in SUPPORTED_PROTOCOL_VERSIONS
                else SUPPORTED_PROTOCOL_VERSIONS[0]
            )
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": chosen,
                    "capabilities": {"tools": {"listChanged": False}, "resources": {}},
                    "serverInfo": {"name": "uvil", "version": "0.2.0"},
                },
            )

        if method == "ping":
            return _jsonrpc_result(req_id, {})

        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": list(_TOOLS)})

        if method == "tools/call":
            name = params.get("name")
            arguments = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(arguments, dict):
                return _jsonrpc_error(
                    req_id, -32602, "tools/call requires string name and object arguments"
                )
            return _jsonrpc_result(req_id, self._call_tool(name, arguments))

        if method == "resources/list":
            return _jsonrpc_result(
                req_id,
                {
                    "resources": [
                        {
                            "uri": "uvil://capabilities",
                            "name": "Backend Capabilities",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "uvil://ledger/summary",
                            "name": "Guarantee Ledger Summary",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "uvil://store/roots",
                            "name": "CAS Merkle Root",
                            "mimeType": "application/json",
                        },
                    ]
                },
            )

        if method == "resources/templates/list":
            return _jsonrpc_result(
                req_id,
                {
                    "resourceTemplates": [
                        {
                            "uriTemplate": "uvil://artifact/{id}",
                            "name": "UVIL CAS Artifact",
                            "mimeType": "application/json",
                        }
                    ]
                },
            )

        if method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str):
                return _jsonrpc_error(req_id, -32602, "resources/read requires string uri")
            try:
                payload = self._read_resource(uri)
            except Exception as e:
                return _jsonrpc_error(req_id, -32602, str(e))
            return _jsonrpc_result(
                req_id,
                {
                    "contents": [
                        {
                            "uri": uri,
                            "mimeType": "application/json",
                            "text": json.dumps(payload, sort_keys=True, indent=2),
                        }
                    ]
                },
            )

        return _jsonrpc_error(req_id, -32601, f"Method not found: {method}")

    def _read_resource(self, uri: str) -> dict[str, Any]:
        if uri == "uvil://capabilities":
            return self.service.capabilities()
        if uri == "uvil://ledger/summary":
            return self.service.ledger_verify()
        if uri == "uvil://store/roots":
            return self.service.store_roots()
        if uri.startswith("uvil://artifact/"):
            aid = uri.removeprefix("uvil://artifact/")
            return self.service.inspect_artifact(aid)
        raise ValueError(f"unknown UVIL resource URI: {uri!r}")

    def _call_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            result = self._dispatch_tool(name, args)
        except Exception as e:
            return {
                "content": [{"type": "text", "text": json.dumps({"error": str(e)})}],
                "isError": True,
            }
        return {
            "content": [{"type": "text", "text": json.dumps(result, sort_keys=True, indent=2)}],
            "structuredContent": result,
            "isError": False,
        }

    def _dispatch_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "uvil_capabilities":
            return self.service.capabilities()
        if name == "uvil_check":
            return self.service.check(
                targets=args.get("targets"),
                source=args.get("source"),
                language=args.get("language"),
                filename=args.get("filename"),
                backend=str(args.get("backend", "z3")),
                incremental=bool(args.get("incremental", True)),
                discipline=str(args.get("discipline", "none")),
                timeout_s=args.get("timeout_s"),
                proofs=bool(args.get("proofs", False)),
                escalate_lean=bool(args.get("escalate_lean", False)),
                dafny_mode=str(args.get("dafny_mode", "auto")),
            )
        if name == "uvil_check_lean":
            return self.service.check_lean(
                targets=args.get("targets"),
                source=args.get("source"),
                language=args.get("language"),
                filename=args.get("filename"),
                beq=bool(args.get("beq", False)),
                warm=bool(args.get("warm", False)),
                timeout_s=args.get("timeout_s"),
            )
        if name == "uvil_check_isabelle":
            return self.service.check_isabelle(
                targets=args.get("targets"),
                source=args.get("source"),
                language=args.get("language"),
                filename=args.get("filename"),
                timeout_s=args.get("timeout_s"),
            )
        if name == "uvil_import_vc":
            path_arg = args.get("path")
            return self.service.import_vc(
                path=Path(str(path_arg)) if path_arg is not None else None,
                source=args.get("source"),
                filename=str(args.get("filename", "input.smt2")),
                source_format=str(args.get("source_format", "auto")),
                allow_raw=bool(args.get("allow_raw", True)),
            )
        if name == "uvil_verify_project":
            paths_arg = args.get("paths")
            cc_arg = args.get("compile_commands")
            sarif_arg = args.get("sarif_out")
            return self.service.verify_project(
                root=Path(str(args.get("root", "."))),
                paths=[Path(str(p)) for p in paths_arg] if paths_arg is not None else None,
                changed=bool(args.get("changed", False)),
                git_ref=args.get("git_ref"),
                backend=args.get("backend"),
                incremental=args.get("incremental"),
                discipline=args.get("discipline"),
                timeout_s=args.get("timeout_s"),
                proofs=args.get("proofs"),
                escalate_lean=args.get("escalate_lean"),
                dafny_mode=args.get("dafny_mode"),
                compile_commands=Path(str(cc_arg)) if cc_arg is not None else None,
                sarif_out=Path(str(sarif_arg)) if sarif_arg is not None else None,
            )
        if name == "uvil_inspect":
            return self.service.inspect_artifact(str(args["artifact_id"]))
        if name == "uvil_guarantees":
            return self.service.guarantees(
                emit=bool(args.get("emit", False)),
                certify=bool(args.get("certify", False)),
            )
        if name == "uvil_attest":
            prob = args.get("problem_path")
            return self.service.attest(
                str(args["target"]),
                expect_hash=args.get("expect_hash"),
                problem_path=Path(str(prob)) if prob is not None else None,
            )
        if name == "uvil_ledger_verify":
            return self.service.ledger_verify(expect_head=args.get("expect_head"))
        if name == "uvil_shadows":
            return self.service.shadows(
                str(args["spec_target"]),
                backend=str(args.get("backend", "z3")),
                timeout_s=args.get("timeout_s"),
            )
        raise ValueError(f"unknown MCP tool: {name!r}")

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        """Run line-delimited JSON-RPC 2.0 MCP loop until EOF."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except json.JSONDecodeError as e:
                resp: dict[str, Any] | None = _jsonrpc_error(None, -32700, f"Parse error: {e}")
            else:
                if not isinstance(msg, dict):
                    resp = _jsonrpc_error(None, -32600, "Invalid Request: expected JSON object")
                else:
                    resp = self.handle_message(msg)
            if resp is not None:
                out_stream.write(json.dumps(resp, separators=(",", ":"), sort_keys=True) + "\n")
                out_stream.flush()


def render_mcp_client_config(
    state: Path = Path(".uvil"), *, mode: str = "python"
) -> dict[str, Any]:
    """Generate a standard MCP client configuration block pointing at `uvil mcp`.

    `mode="python"` emits the active Python interpreter (`sys.executable -m uvil.cli.main mcp`);
    `mode="uvx"` emits a zero-clone PyPI `uvx --from uvil[smt] uvil mcp` entry.
    """
    if mode == "python":
        return {
            "mcpServers": {
                "uvil": {
                    "command": sys.executable,
                    "args": ["-m", "uvil.cli.main", "mcp", "--state", str(state)],
                }
            }
        }
    if mode == "uvx":
        return {
            "mcpServers": {
                "uvil": {
                    "command": "uvx",
                    "args": ["--from", "uvil[smt]", "uvil", "mcp", "--state", str(state)],
                }
            }
        }
    raise ValueError(f"unknown MCP config mode {mode!r} (expected 'python' or 'uvx')")
