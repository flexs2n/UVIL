"""Import and corpus verification commands (`translate`, `import-strata`, `import-verus`)."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from ..adapters.boogie.lower import import_module
from ..store import ContentStore
from ._common import (
    DEFAULT_STATE,
    _emit_import,
    _emit_models,
    _store_dir,
    app,
    console,
    corpus_app,
    err,
)


@app.command()
def translate(
    file: Path = typer.Argument(..., exists=True, readable=True, help="Dafny source (.dfy)."),
    out: Path | None = typer.Option(None, "--out", help="Write artifact JSONs here."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Dafny -> Boogie text (pinned wrapper) -> I2/I4 artifacts.

    Runs the pinned Dafny (legacy `/print` CLI, ADR 0002), extracts the
    user-procedure subset slice (the memory-model boilerplate is dropped and
    COUNTED - measured, never hidden), and imports it through the same parser
    as `.bpl` input. Skips with a clear message (exit 0) when Dafny is not
    installed; hard-fails on a version mismatch with PINNED_DAFNY (ADR 0002).
    """
    from ..adapters.boogie.dafny import (
        DafnyFrontend,
        DafnyNotInstalled,
        DafnyVersionMismatch,
        subset_slice,
    )

    frontend = DafnyFrontend()
    try:
        boogie_text = frontend.translate(file)
    except DafnyNotInstalled:
        from ..adapters.boogie.dafny import PINNED_DAFNY

        err.print(f"[yellow]skip[/yellow] Dafny is not installed (pin: {PINNED_DAFNY})")
        raise typer.Exit(code=0) from None
    except DafnyVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e
    except Exception as e:
        err.print(f"[red]translate failed[/red] {e}")
        raise typer.Exit(code=1) from e

    sliced, dropped = subset_slice(boogie_text)
    if dropped:
        console.print(
            f"[yellow]note[/yellow] subset slice dropped {dropped} memory-model "
            "boilerplate line(s) (measured, never hidden)"
        )
    result = import_module(sliced, filename=file.name)
    _emit_import(result, out, state)


@app.command("import-strata")
def import_strata_cmd(
    files: list[Path] = typer.Argument(
        ..., exists=True, readable=True, help="Strata dialect artifacts (.st)."
    ),
    out: Path | None = typer.Option(None, "--out", help="Write artifact JSONs here."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
    vendor_verify: bool = typer.Option(
        False,
        "--vendor-verify",
        help=(
            "Also run the pinned Strata-CLI (`UVIL_STRATA`) on each file and "
            "record its verdict verbatim as opaque I5 payloads "
            "(strata-verifier-result, independent=False - never a guarantee). "
            "Skipped when UVIL_STRATA is unset."
        ),
    ),
) -> None:
    """Strata dialect artifacts -> I2/I3/I4 (import only; Strata is a frontend).

    Vendor-TCB caveat: Strata unifies toward a vendor Lean core; its VC
    generation is not UVIL's TCB. Imported obligations carry guarantees only
    from UVIL's own backends (run `uvil check` on them).
    """
    from ..adapters.strata.importer import (
        STRATA_ENV_VAR,
        find_strata,
        import_strata,
        strata_verify,
        vendor_result_proof,
    )

    if vendor_verify and find_strata() is None:
        err.print(f"[yellow]skip[/yellow] {STRATA_ENV_VAR} is unset; vendor verify skipped")

    store = ContentStore(_store_dir(state)) if out is None else None
    counter = 0
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        counter = sum(1 for _ in out.iterdir())
    any_procedure = False
    for file in files:
        result = import_strata(file.read_text(encoding="utf-8"), filename=file.name)
        for d in result.diagnostics:
            err.print(f"[red]I7 {d.kind} diagnostic[/red] {file}:{d.loc.line}: {d.native_message}")
        if not result.procedures and result.diagnostics:
            raise typer.Exit(code=1)
        any_procedure = any_procedure or bool(result.procedures)

        verify_result = None
        if vendor_verify:
            binary = find_strata()
            if binary is not None:
                verify_result = strata_verify(binary, file)

        for proc in result.procedures.values():
            counter = _emit_models(
                (proc.program, proc.spec, *proc.obligations),
                proc.name,
                store,
                out,
                counter,
            )
            if verify_result is not None:
                proofs = [vendor_result_proof(obl, verify_result) for obl in proc.obligations]
                counter = _emit_models(proofs, proc.name, store, out, counter)
    if not any_procedure:
        err.print("[red]error[/red] no procedures imported")
        raise typer.Exit(code=1)


@app.command("import-verus")
def import_verus_cmd(
    files: list[Path] = typer.Argument(
        ..., exists=True, readable=True, help="Verus/Rust artifacts (.rs)."
    ),
    out: Path | None = typer.Option(None, "--out", help="Write artifact JSONs here."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Verus/Rust scalar-contract subset -> I2/I3/I4 (import only, ADR 0009).

    Vendor-TCB caveat: Verus uses its own VC generation and z3 4.16.0; imported
    obligations carry guarantees only from UVIL's own backends (`uvil check`).
    """
    from ..adapters.verus.importer import import_verus

    store = ContentStore(_store_dir(state)) if out is None else None
    counter = 0
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        counter = sum(1 for _ in out.iterdir())
    any_procedure = False
    for file in files:
        result = import_verus(file.read_text(encoding="utf-8"), filename=file.name)
        for d in result.diagnostics:
            err.print(f"[red]I7 {d.kind} diagnostic[/red] {file}:{d.loc.line}: {d.native_message}")
        if not result.procedures and result.diagnostics:
            raise typer.Exit(code=1)
        any_procedure = any_procedure or bool(result.procedures)
        for proc in result.procedures.values():
            counter = _emit_models(
                (proc.program, proc.spec, *proc.obligations),
                proc.name,
                store,
                out,
                counter,
            )
    if not any_procedure:
        err.print("[red]error[/red] no procedures imported")
        raise typer.Exit(code=1)


@app.command("import-smt2")
def import_smt2_cmd(
    files: list[Path] = typer.Argument(
        ..., exists=True, readable=True, help="SMT-LIB v2 query files (.smt2)."
    ),
    session: bool = typer.Option(
        False, "--session", help="Slice stateful push/pop/multi-check-sat SMT-LIB2 sessions."
    ),
    allow_raw: bool = typer.Option(
        True,
        "--allow-raw/--no-allow-raw",
        help="With --session: wrap non-core-AST VCs as SMTLIB2_RAW_V1 passthrough obligations.",
    ),
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
    out: Path | None = typer.Option(None, "--out", help="Write artifact JSONs here."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """SMT-LIB v2 queries -> I2/I3/I4 artifacts (direct interchange ingestion)."""
    from ..adapters.smt.import_smt2 import import_smt2
    from ..adapters.smt.session import import_smt2_session
    from ..render import to_common_json

    store = ContentStore(_store_dir(state)) if out is None else None
    counter = 0
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        counter = sum(1 for _ in out.iterdir())
    any_procedure = False
    emitted_obls: list[dict[str, str]] = []
    emitted_diags: list[dict[str, object]] = []
    for file in files:
        text = file.read_text(encoding="utf-8")
        result = (
            import_smt2_session(text, filename=file.name, allow_raw=allow_raw)
            if session
            else import_smt2(text, filename=file.name)
        )
        for d in result.diagnostics:
            emitted_diags.append(to_common_json(d))
            if not json_out:
                err.print(
                    f"[red]I7 {d.kind} diagnostic[/red] {file}:{d.loc.line}: {d.native_message}"
                )
        if not result.procedures and result.diagnostics:
            if json_out:
                typer.echo(
                    json.dumps(
                        {"ok": False, "obligations": emitted_obls, "diagnostics": emitted_diags},
                        sort_keys=True,
                        indent=2,
                    )
                )
            raise typer.Exit(code=1)
        any_procedure = any_procedure or bool(result.procedures)
        for proc in result.procedures.values():
            if json_out and store is not None:
                store.put_artifact(proc.program)
                store.put_artifact(proc.spec)
                for obl in proc.obligations:
                    emitted_obls.append(
                        {
                            "procedure": proc.name,
                            "obligation_ref": store.put_artifact(obl),
                            "semantics_model": obl.semantics_model,
                        }
                    )
            else:
                counter = _emit_models(
                    (proc.program, proc.spec, *proc.obligations),
                    proc.name,
                    store,
                    out,
                    counter,
                )
    if not any_procedure:
        err.print("[red]error[/red] no procedures imported")
        raise typer.Exit(code=1)
    if json_out:
        typer.echo(
            json.dumps(
                {
                    "ok": not emitted_diags,
                    "obligations": emitted_obls,
                    "diagnostics": emitted_diags,
                },
                sort_keys=True,
                indent=2,
            )
        )


@app.command("import-vc")
def import_vc_cmd(
    targets: list[Path] = typer.Argument(
        ..., exists=True, help="Source files or .smt2 VC directories."
    ),
    source_format: str = typer.Option(
        "auto",
        "--format",
        help="Input format: auto, smt2, dafny, boogie, verus, or esbmc.",
    ),
    allow_raw: bool = typer.Option(
        True,
        "--allow-raw/--no-allow-raw",
        help="Wrap non-core-AST VCs as SMTLIB2_RAW_V1 passthrough obligations.",
    ),
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Extract & ingest solver VCs from Dafny/Boogie/Verus/ESBMC or `.smt2` logs."""
    from ..service import UvilService

    svc = UvilService(state=_store_dir(state))
    all_obls: list[dict[str, object]] = []
    all_diags: list[dict[str, object]] = []
    ok = True
    for target in targets:
        res = svc.import_vc(path=target, source_format=source_format, allow_raw=allow_raw)
        ok = ok and bool(res["ok"])
        all_obls.extend(res["obligations"])
        all_diags.extend(res["diagnostics"])
        if not json_out:
            for d in res["diagnostics"]:
                err.print(f"[red]I7 {d['kind']} diagnostic[/red] {target}: {d['native_message']}")
            for o in res["obligations"]:
                typer.echo(f"{o['obligation_ref']}  ({o['procedure']}, {o['semantics_model']})")
    if json_out:
        typer.echo(
            json.dumps(
                {"ok": ok, "obligations": all_obls, "diagnostics": all_diags},
                sort_keys=True,
                indent=2,
            )
        )
    if not all_obls:
        raise typer.Exit(code=1)


@corpus_app.command("verify")
def corpus_verify(
    corpus_dir: Path = typer.Argument(
        Path("corpora/boogie"), exists=True, help="Corpus directory with expected.json."
    ),
) -> None:
    """Recompute obligation identities for every corpus entry and check them
    against expected.json (no solving)."""
    expected_path = corpus_dir / "expected.json"
    if not expected_path.exists():
        err.print(f"[red]error[/red] missing {expected_path}")
        raise typer.Exit(code=1)
    expected: dict[str, dict[str, str]] = json.loads(expected_path.read_text(encoding="utf-8"))[
        "expected"
    ]

    from ..store import obligation_identity_for

    problems = 0
    seen: set[str] = set()
    for rel_path in sorted({e["file"] for e in expected.values()}):
        path = corpus_dir / rel_path
        if not path.exists():
            err.print(f"[red]missing corpus file[/red] {path}")
            problems += 1
            continue
        result = import_module(path.read_text(encoding="utf-8"), filename=path.name)
        if not result.ok:
            for d in result.diagnostics:
                err.print(f"[red]I7 parse diagnostic[/red] {path}:{d.loc.line}: {d.native_message}")
            problems += 1
            continue
        for proc in result.procedures.values():
            for obl in proc.obligations:
                obl_id = obligation_identity_for(obl)
                seen.add(obl_id)
                if obl_id not in expected:
                    err.print(f"[red]unknown identity[/red] {path}/{proc.name}")
                    problems += 1
    for obl_id in expected:
        if obl_id not in seen:
            err.print(f"[red]stale manifest entry[/red] {obl_id}")
            problems += 1
    if problems:
        failed = f"{problems} problem(s), {len(seen)}/{len(expected)} identities verified"
        err.print(f"[red]FAILED[/red] {failed}")
        raise typer.Exit(code=1)
    console.print(f"[green]ok[/green] {len(seen)} identities match expected.json")
