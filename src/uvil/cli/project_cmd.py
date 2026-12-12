"""Project verification, MCP server, HTTP daemon, and backend doctor CLI commands."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.table import Table

from ._common import DEFAULT_STATE, _store_dir, app, console, err


@app.command("verify")
def verify_cmd(
    targets: list[Path] = typer.Argument(
        None,
        help="Optional files or directories to verify (defaults to project root).",
    ),
    root: Path = typer.Option(Path("."), "--root", help="Project root directory (uvil.toml)."),
    changed: bool = typer.Option(
        False, "--changed", help="Only verify git-modified/untracked files."
    ),
    git_ref: str | None = typer.Option(
        None, "--git-ref", help="Verify files changed relative to this git ref (e.g. origin/main)."
    ),
    backend: str | None = typer.Option(None, "--backend", help="Override backend: z3 or cvc5."),
    incremental: bool | None = typer.Option(
        None,
        "--incremental/--no-incremental",
        help="Reuse cached discharged verdicts across runs.",
    ),
    discipline: str | None = typer.Option(
        None, "--discipline", help="Soundness discipline: none or roundtrip."
    ),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Per-obligation budget."),
    proofs: bool | None = typer.Option(
        None, "--proofs/--no-proofs", help="Extract SMT proof objects (Alethe/Carcara or Z3)."
    ),
    escalate_lean: bool | None = typer.Option(
        None,
        "--escalate-lean/--no-escalate-lean",
        help="Escalate discharged core-AST obligations to Lean 4 kernel + BEq.",
    ),
    dafny_mode: str | None = typer.Option(
        None,
        "--dafny-mode",
        help="Dafny ingestion mode: auto (subset then /proverLog), subset, or prover-log.",
    ),
    compile_commands: Path | None = typer.Option(
        None,
        "--compile-commands",
        exists=True,
        readable=True,
        help="Path to compile_commands.json for C/ESBMC project discovery.",
    ),
    sarif: Path | None = typer.Option(None, "--sarif", help="Write SARIF 2.1.0 report here."),
    strict: bool = typer.Option(
        False, "--strict", help="Exit non-zero on open/timeout obligations too."
    ),
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
    state: Path | None = typer.Option(None, "--state", help="Override state directory."),
) -> None:
    """Discover and incrementally verify a multi-language project (CI & engineer workflow)."""
    from ..project import to_sarif, verify_project

    try:
        report = verify_project(
            root,
            paths=targets or None,
            changed=changed,
            git_ref=git_ref,
            backend=backend,
            incremental=incremental,
            discipline=discipline,
            timeout_s=timeout_s,
            proofs=proofs,
            escalate_lean=escalate_lean,
            dafny_mode=dafny_mode,
            compile_commands=compile_commands,
            state=state,
        )
    except (FileNotFoundError, ValueError) as e:
        err.print(f"[red]error[/red] {e}")
        raise typer.Exit(code=1) from e

    payload = report.to_dict()
    if sarif is not None:
        sarif_doc = to_sarif(report)
        sarif.parent.mkdir(parents=True, exist_ok=True)
        sarif.write_text(json.dumps(sarif_doc, indent=2, sort_keys=True), encoding="utf-8")
        payload["sarif_file"] = str(sarif.resolve())

    if json_out:
        typer.echo(json.dumps(payload, sort_keys=True, indent=2))
    else:
        table = Table(title=f"uvil verify ({report.backend}, incremental={report.incremental})")
        table.add_column("file")
        table.add_column("obls")
        table.add_column("discharged")
        table.add_column("refuted")
        table.add_column("open/to")
        table.add_column("cached")
        table.add_column("diags")
        for f in report.files:
            table.add_row(
                f.path,
                str(f.obligations),
                str(f.discharged),
                str(f.refuted),
                str(f.open + f.timeout),
                str(f.reused),
                str(len(f.diagnostics)),
            )
        console.print(table)
        typer.echo(
            f"summary: files={len(report.files)} obls={report.total_obligations} "
            f"discharged={report.discharged} refuted={report.refuted} "
            f"open={report.open} timeout={report.timeout} "
            f"reused={report.reused} recomputed={report.recomputed} "
            f"proofs={report.proofs} lean_attested={report.lean_attested}"
        )
        if sarif is not None:
            typer.echo(f"sarif: {sarif.resolve()}")

    has_diag_errors = any(
        d.get("kind") in ("parse", "semantic-mismatch") for f in report.files for d in f.diagnostics
    )
    if report.refuted > 0 or has_diag_errors:
        raise typer.Exit(code=1)
    if strict and (report.open > 0 or report.timeout > 0):
        raise typer.Exit(code=2)


@app.command("mcp")
def mcp_cmd(
    print_config: bool = typer.Option(
        False,
        "--print-config",
        help="Print standard MCP client configuration JSON and exit.",
    ),
    mode: str = typer.Option(
        "python",
        "--mode",
        help="Client command mode for --print-config: python (local env) or uvx (PyPI).",
    ),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Start the UVIL Model Context Protocol (MCP) JSON-RPC 2.0 server over stdio."""
    from ..mcp_server import UvilMcpServer, render_mcp_client_config

    if print_config:
        try:
            cfg = render_mcp_client_config(state=_store_dir(state), mode=mode)
        except ValueError as e:
            err.print(f"[red]error[/red] {e}")
            raise typer.Exit(code=1) from e
        typer.echo(json.dumps(cfg, indent=2))
        return
    server = UvilMcpServer(state=_store_dir(state))
    server.serve_stdio()


@app.command("serve")
def serve_cmd(
    host: str = typer.Option("127.0.0.1", "--host", help="Bind host (loopback recommended)."),
    port: int = typer.Option(8765, "--port", help="Bind TCP port."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Start the local HTTP JSON API daemon (`http://127.0.0.1:8765`)."""
    from ..http_server import serve_http

    typer.echo(f"uvil HTTP API listening on http://{host}:{port} (state={state.resolve()})")
    serve_http(host=host, port=port, state=_store_dir(state))


@app.command("doctor")
def doctor_cmd(
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Check installed verification backends, version pins, and workspace health."""
    from ..service import UvilService

    caps = UvilService(state=_store_dir(state)).capabilities()
    if json_out:
        typer.echo(json.dumps(caps, sort_keys=True, indent=2))
        return
    table = Table(title="uvil doctor (pinned toolchain status)")
    table.add_column("tool")
    table.add_column("status")
    table.add_column("pin")
    table.add_column("version / detail")
    for name, info in caps["tools"].items():
        status = info["status"]
        styled = (
            "[green]available[/green]"
            if status == "available"
            else (
                "[red]version-mismatch[/red]"
                if status == "version-mismatch"
                else "[yellow]unavailable[/yellow]"
            )
        )
        detail = str(info.get("version") or info.get("detail") or "")
        table.add_row(name, styled, str(info["pin"]), detail[:72])
    console.print(table)
