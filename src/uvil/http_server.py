"""Local loopback HTTP JSON API daemon for UVIL (`uvil serve`)."""

from __future__ import annotations

import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .service import UvilService


def create_http_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    state: Path = Path(".uvil"),
) -> ThreadingHTTPServer:
    """Create a multi-threaded stdlib HTTP JSON server bound to `(host, port)`."""
    service = UvilService(state=state)

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict[str, Any]:
            length_raw = self.headers.get("Content-Length", "0")
            length = int(length_raw)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("request body must be a JSON object")
            return data

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if path == "/v1/health":
                    self._send_json(200, {"status": "ok", "version": "0.2.0"})
                    return
                if path == "/v1/capabilities":
                    self._send_json(200, service.capabilities())
                    return
                if path == "/v1/roots":
                    self._send_json(200, service.store_roots())
                    return
                if path == "/v1/ledger/verify":
                    expect_head = qs.get("expect_head", [None])[0]
                    self._send_json(200, service.ledger_verify(expect_head=expect_head))
                    return
                if path.startswith("/v1/artifacts/"):
                    aid = urllib.parse.unquote(path.removeprefix("/v1/artifacts/"))
                    self._send_json(200, service.inspect_artifact(aid))
                    return
                self._send_json(404, {"error": f"not found: {path}"})
            except KeyError as e:
                self._send_json(404, {"error": str(e)})
            except ValueError as e:
                self._send_json(400, {"error": str(e)})
            except Exception as e:
                self._send_json(500, {"error": str(e)})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
                if path == "/v1/check":
                    res = service.check(
                        targets=body.get("targets"),
                        source=body.get("source"),
                        language=body.get("language"),
                        filename=body.get("filename"),
                        backend=str(body.get("backend", "z3")),
                        incremental=bool(body.get("incremental", True)),
                        discipline=str(body.get("discipline", "none")),
                        timeout_s=body.get("timeout_s"),
                        proofs=bool(body.get("proofs", False)),
                        escalate_lean=bool(body.get("escalate_lean", False)),
                        dafny_mode=str(body.get("dafny_mode", "auto")),
                    )
                    self._send_json(200, res)
                    return
                if path == "/v1/check-lean":
                    res = service.check_lean(
                        targets=body.get("targets"),
                        source=body.get("source"),
                        language=body.get("language"),
                        filename=body.get("filename"),
                        beq=bool(body.get("beq", False)),
                        warm=bool(body.get("warm", False)),
                        timeout_s=body.get("timeout_s"),
                    )
                    self._send_json(200, res)
                    return
                if path == "/v1/check-isabelle":
                    res = service.check_isabelle(
                        targets=body.get("targets"),
                        source=body.get("source"),
                        language=body.get("language"),
                        filename=body.get("filename"),
                        timeout_s=body.get("timeout_s"),
                    )
                    self._send_json(200, res)
                    return
                if path == "/v1/import-vc":
                    p = body.get("path")
                    res = service.import_vc(
                        path=Path(str(p)) if p is not None else None,
                        source=body.get("source"),
                        filename=str(body.get("filename", "input.smt2")),
                        source_format=str(body.get("source_format", "auto")),
                        allow_raw=bool(body.get("allow_raw", True)),
                    )
                    self._send_json(200, res)
                    return
                if path == "/v1/verify-project":
                    paths_raw = body.get("paths")
                    cc_raw = body.get("compile_commands")
                    sarif_raw = body.get("sarif_out")
                    res = service.verify_project(
                        root=Path(str(body.get("root", "."))),
                        paths=[Path(str(x)) for x in paths_raw] if paths_raw is not None else None,
                        changed=bool(body.get("changed", False)),
                        git_ref=body.get("git_ref"),
                        backend=body.get("backend"),
                        incremental=body.get("incremental"),
                        discipline=body.get("discipline"),
                        timeout_s=body.get("timeout_s"),
                        proofs=body.get("proofs"),
                        escalate_lean=body.get("escalate_lean"),
                        dafny_mode=body.get("dafny_mode"),
                        compile_commands=Path(str(cc_raw)) if cc_raw is not None else None,
                        sarif_out=Path(str(sarif_raw)) if sarif_raw is not None else None,
                    )
                    self._send_json(200, res)
                    return
                if path == "/v1/guarantees":
                    res = service.guarantees(
                        emit=bool(body.get("emit", False)),
                        certify=bool(body.get("certify", False)),
                    )
                    self._send_json(200, res)
                    return
                if path == "/v1/attest":
                    prob = body.get("problem_path")
                    res = service.attest(
                        str(body["target"]),
                        expect_hash=body.get("expect_hash"),
                        problem_path=Path(str(prob)) if prob is not None else None,
                    )
                    self._send_json(200, res)
                    return
                if path == "/v1/shadows":
                    res = service.shadows(
                        str(body["spec_target"]),
                        backend=str(body.get("backend", "z3")),
                        timeout_s=body.get("timeout_s"),
                    )
                    self._send_json(200, res)
                    return
                self._send_json(404, {"error": f"not found: {path}"})
            except FileNotFoundError as e:
                self._send_json(404, {"error": str(e)})
            except (KeyError, ValueError, json.JSONDecodeError) as e:
                self._send_json(400, {"error": str(e)})
            except Exception as e:
                self._send_json(500, {"error": str(e)})

    return ThreadingHTTPServer((host, port), _Handler)


def serve_http(
    host: str = "127.0.0.1",
    port: int = 8765,
    state: Path = Path(".uvil"),
) -> None:
    """Start the blocking HTTP JSON API daemon."""
    server = create_http_server(host=host, port=port, state=state)
    try:
        server.serve_forever()
    finally:
        server.server_close()
