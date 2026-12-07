"""`uvil` CLI entrypoint (typer).

Commands: init | put | get | render | schema | check | check-lean | attest |
record-translator | guarantees | check-esbmc | import-strata | import-verus |
check-isabelle | bench | shadows | corpus verify | ledger append/verify/diff.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from ..adapters.boogie.lower import ImportResult, import_module
from ..artifacts import Obligation, artifact_id, parse_artifact
from ..ledger import GUARANTEE_CLASSES, Attestation, Ledger
from ..schemas import build_schema
from ..store import ContentStore, merkle_root

app = typer.Typer(help="UVIL: Universal Verification Interchange Layer")
ledger_app = typer.Typer(help="Guarantee ledger operations")
app.add_typer(ledger_app, name="ledger")

console = Console()
err = Console(stderr=True)

DEFAULT_STATE = Path(".uvil")


def _store_dir(state: Path) -> Path:
    return state


def _load_ledger(state: Path) -> Ledger:
    return Ledger(state / "ledger.jsonl")


_TARGET_HELP = (
    "Inputs: .bpl (Boogie), .dfy (Dafny), .st (Strata), .rs (Verus), "
    ".c (C subset), .json (obligation artifact), or uvil:obligation@... CAS IDs."
)


def _load_json_obligation(path: Path) -> Obligation:
    """Load an I4 Obligation from a JSON envelope or raw obligation artifact file."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        err.print(f"[red]parse error[/red] {path}: {e}")
        raise typer.Exit(code=1) from e
    try:
        if isinstance(data, dict) and "artifact" in data:
            model = parse_artifact(data, expected_type="obligation")
        elif isinstance(data, dict):
            uvil_type = data.get("uvil_type")
            if uvil_type is not None and uvil_type != "obligation":
                raise ValueError(f"expected artifact type 'obligation', got {uvil_type!r}")
            model = Obligation.model_validate(data)
        else:
            raise ValueError("JSON root must be an artifact object")
    except Exception as e:
        err.print(f"[red]invalid obligation[/red] {path}: {e}")
        raise typer.Exit(code=1) from e
    assert isinstance(model, Obligation)
    return model


def _load_obligations(targets: list[str], state: Path) -> list[Obligation]:
    """Load I4 Obligations from source files (.bpl/.dfy/.st/.rs/.c), JSON, or CAS IDs."""
    obligations: list[Obligation] = []
    store: ContentStore | None = None

    for target in targets:
        if target.startswith("uvil:"):
            if store is None:
                store = ContentStore(_store_dir(state))
            try:
                model = store.get_artifact(target)
            except Exception as e:
                err.print(f"[red]error[/red] {target}: {e}")
                raise typer.Exit(code=1) from e
            if not isinstance(model, Obligation):
                err.print(
                    f"[red]error[/red] {target}: expected obligation artifact, "
                    f"got {model.uvil_type!r}"
                )
                raise typer.Exit(code=1)
            obligations.append(model)
            continue

        path = Path(target)
        if not path.exists() or not path.is_file():
            err.print(f"[red]error[/red] input not found: {target}")
            raise typer.Exit(code=1)

        ext = path.suffix.lower()
        if ext == ".json":
            obligations.append(_load_json_obligation(path))
            continue

        if ext == ".dfy":
            from ..adapters.boogie.dafny import (
                DafnyFrontend,
                DafnyNotInstalled,
                DafnyTranslateError,
                DafnyVersionMismatch,
                subset_slice,
            )

            try:
                boogie = DafnyFrontend().translate(path)
            except (DafnyNotInstalled, DafnyVersionMismatch, DafnyTranslateError) as e:
                err.print(f"[red]error[/red] {path}: {e}")
                raise typer.Exit(code=1) from e
            sliced, _dropped = subset_slice(boogie)
            imported: ImportResult = import_module(sliced, filename=path.name)
        elif ext == ".bpl":
            imported = import_module(path.read_text(encoding="utf-8"), filename=path.name)
        elif ext == ".st":
            from ..adapters.strata.importer import import_strata

            imported = import_strata(path.read_text(encoding="utf-8"), filename=path.name)
        elif ext == ".rs":
            from ..adapters.verus.importer import import_verus

            imported = import_verus(path.read_text(encoding="utf-8"), filename=path.name)
        elif ext == ".c":
            from ..adapters.esbmc.import_c import import_c

            c_imported = import_c(path.read_text(encoding="utf-8"), filename=path.name)
            for d in c_imported.diagnostics:
                err.print(
                    f"[red]I7 {d.kind} diagnostic[/red] {path}:{d.loc.line}: {d.native_message}"
                )
            if not c_imported.ok:
                raise typer.Exit(code=1)
            obligations.extend(c_imported.obligations)
            continue
        else:
            err.print(
                f"[red]error[/red] unsupported input format {path.suffix!r} for {path} "
                "(expected .bpl, .dfy, .st, .rs, .c, .json, or uvil:obligation@...)"
            )
            raise typer.Exit(code=1)

        for d in imported.diagnostics:
            err.print(f"[red]I7 {d.kind} diagnostic[/red] {path}:{d.loc.line}: {d.native_message}")
        if not imported.ok:
            raise typer.Exit(code=1)
        obligations.extend(imported.obligations)

    if not obligations:
        err.print("[red]error[/red] no obligations found in input")
        raise typer.Exit(code=1)
    return obligations


@app.command()
def init(state: Path = typer.Option(DEFAULT_STATE, help="State directory.")) -> None:
    """Initialize a UVIL workspace (object store + ledger)."""
    ContentStore(_store_dir(state))
    ledger = _load_ledger(state)
    ledger.path.touch(exist_ok=True)
    console.print(f"[green]initialized[/green] UVIL workspace at {state.resolve()}")


@app.command()
def put(
    files: list[Path] = typer.Argument(
        ..., exists=True, readable=True, help="Artifact JSON files."
    ),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Validate artifact JSON, store it, and print its artifact id."""
    store = ContentStore(_store_dir(state))
    for file in files:
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as e:
            err.print(f"[red]parse error[/red] {file}: {e}")
            raise typer.Exit(code=1) from e
        try:
            model = parse_artifact(data)
        except Exception as e:
            err.print(f"[red]invalid artifact[/red] {file}: {e}")
            raise typer.Exit(code=1) from e
        aid = store.put_artifact(model)
        typer.echo(f"{aid}  ({file})")


@app.command()
def get(
    artifact_id_str: str = typer.Argument(..., help="Artifact id (uvil:<type>@<version>:<hash>)."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Fetch an artifact from the store and print its canonical JSON."""
    store = ContentStore(_store_dir(state))
    try:
        model = store.get_artifact(artifact_id_str)
    except (KeyError, ValueError) as e:
        err.print(f"[red]error[/red] {e}")
        raise typer.Exit(code=1) from e
    typer.echo(json.dumps(model.model_dump(mode="json"), sort_keys=True))


@app.command()
def render(
    target: str = typer.Argument(
        ..., help="Artifact id (uvil:<type>@<version>:<hash>) or path to an envelope JSON file."
    ),
    form: str = typer.Option("json", "--form", help="Output form: json (common-JSON) or human."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Render an I6/I7 artifact as common JSON (machine) or human text."""
    from ..artifacts import Counterexample, Diagnostic

    path = Path(target)
    model: object
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            model = parse_artifact(data)
        except (OSError, json.JSONDecodeError, ValueError, KeyError) as e:
            err.print(f"[red]error[/red] cannot load artifact from {path}: {e}")
            raise typer.Exit(code=1) from e
    else:
        store = ContentStore(_store_dir(state))
        try:
            model = store.get_artifact(target)
        except (KeyError, ValueError) as e:
            err.print(f"[red]error[/red] {e}")
            raise typer.Exit(code=1) from e
    if not isinstance(model, (Counterexample, Diagnostic)):
        err.print(
            f"[red]error[/red] render supports I6 counterexample / I7 diagnostic only, "
            f"got {type(model).__name__}"
        )
        raise typer.Exit(code=1)

    from ..render import to_common_json, to_human

    if form == "json":
        typer.echo(json.dumps(to_common_json(model), sort_keys=True))
    elif form == "human":
        typer.echo(to_human(model))
    else:
        err.print(f"[red]error[/red] unknown form {form!r} (expected 'json' or 'human')")
        raise typer.Exit(code=1)


@app.command("schema")
def schema(
    uvil_type: str | None = typer.Argument(None, help="Artifact type (e.g. obligation)."),
    all_schemas: bool = typer.Option(False, "--all", help="Export every type."),
    out: Path | None = typer.Option(None, "--out", help="Directory to write into."),
) -> None:
    """Print or export the JSON Schema for artifact types."""
    if all_schemas:
        if out is None:
            err.print("[red]--all requires --out DIR[/red]")
            raise typer.Exit(code=1)
        from ..schemas import export_schemas

        for path in export_schemas(out):
            console.print(f"wrote {path}")
        return
    if uvil_type is None:
        err.print("provide a type or --all")
        raise typer.Exit(code=1)
    try:
        payload = build_schema(uvil_type)
    except ValueError as e:
        err.print(f"[red]error[/red] {e}")
        raise typer.Exit(code=1) from e
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        (out / f"uvil.{uvil_type}.schema.json").write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        console.print(f"wrote {out / f'uvil.{uvil_type}.schema.json'}")
    else:
        typer.echo(json.dumps(payload, sort_keys=True))


@app.command()
def roots(
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Merkle root over all artifacts currently in the store."""
    store = ContentStore(_store_dir(state))
    digests = [p.name for d in store.objects.iterdir() if d.is_dir() for p in d.iterdir()]
    table = Table(title="store summary")
    table.add_column("objects")
    table.add_column("merkle root")
    table.add_row(str(len(digests)), merkle_root(digests) if digests else "-")
    console.print(table)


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


def _emit_import(result: ImportResult, out: Path | None, state: Path) -> None:
    for d in result.diagnostics:
        err.print(f"[red]I7 parse diagnostic[/red] {d.loc.file}:{d.loc.line}: {d.native_message}")
    if not result.procedures and result.diagnostics:
        raise typer.Exit(code=1)
    store = ContentStore(_store_dir(state)) if out is None else None
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    for proc in result.procedures.values():
        for model in (proc.program, proc.spec, *proc.obligations):
            if store is not None:
                typer.echo(store.put_artifact(model))
            else:
                assert out is not None
                payload = {
                    "uvil_type": model.uvil_type,
                    "schema_version": model.schema_version,
                    "artifact": model.model_dump(mode="json"),
                }
                name = f"{proc.name}.{model.uvil_type}.{len(list(out.iterdir()))}.json"
                text = json.dumps(payload, indent=2, sort_keys=True)
                (out / name).write_text(text, encoding="utf-8")
                console.print(f"wrote {out / name}")


@app.command()
def check(
    targets: list[str] = typer.Argument(..., help=_TARGET_HELP),
    backend: str = typer.Option("z3", "--backend", help="SMT backend: z3 or cvc5."),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Per-obligation budget."),
    discipline: str = typer.Option(
        "none", "--discipline", help="Soundness discipline evidence: none or roundtrip."
    ),
    incremental: bool = typer.Option(
        False,
        "--incremental",
        help="Reuse cached discharged verdicts (M5 protocol); misses re-solve.",
    ),
    incremental_since: int | None = typer.Option(
        None,
        "--incremental-since",
        help="With --incremental: treat only ledger entries <= N as known.",
    ),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Source/obligation input -> SMT check -> verdict table + ledger G1."""
    obligations = _load_obligations(targets, state)

    from ..check.core import check as run_check
    from ..check.core import record

    timeout_ms = int(timeout_s * 1000) if timeout_s is not None else None
    store = ContentStore(_store_dir(state))
    ledger = _load_ledger(state)
    incremental_info: dict[str, object] | None = None
    if incremental:
        from ..protocol import check_incremental

        checked = check_incremental(
            obligations,
            store,
            ledger,
            backend=backend,
            timeout_ms=timeout_ms,
            discipline=discipline,
            incremental_since=incremental_since,
        )
        incremental_info = dict(checked.merkle)
        incremental_info["reused"] = len(checked.reused)
        incremental_info["recomputed"] = len(checked.recomputed)
        checked_result = checked.result
    else:
        checked_result = run_check(
            obligations, backend=backend, timeout_ms=timeout_ms, discipline=discipline
        )
        record(checked_result, store, ledger)

    assert checked_result.run is not None
    table = Table(title=f"verdicts ({backend})")
    table.add_column("obligation")
    table.add_column("status")
    table.add_column("ms")
    cached = set(checked_result.run.config.get("cached", []))
    for verdict in checked_result.run.verdicts:
        table.add_row(
            verdict.obligation_ref.rsplit(":", 1)[-1][:16]
            + (" (cached)" if verdict.obligation_ref in cached else ""),
            verdict.status,
            str(verdict.time_ms) if verdict.time_ms is not None else "-",
        )
    if incremental_info is not None:
        typer.echo(
            f"incremental: {incremental_info['reused']} reused / "
            f"{incremental_info['recomputed']} recomputed "
            f"(merkle {str(incremental_info['old_root'])[:16]} -> "
            f"{str(incremental_info['new_root'])[:16]})"
        )
    console.print(table)
    counts: dict[str, int] = {}
    for v in checked_result.run.verdicts:
        counts[v.status] = counts.get(v.status, 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    decided = any(v.status in ("discharged", "refuted") for v in checked_result.run.verdicts)
    cls = "G1" if decided else "G0"
    typer.echo(f"run stored; ledger {cls} appended ({summary})")


@app.command("check-lean")
def check_lean_cmd(
    targets: list[str] = typer.Argument(..., help=_TARGET_HELP),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Per-compile budget."),
    beq: bool = typer.Option(
        False,
        "--beq",
        help=(
            "Run the BEq statement-equivalence probe on every attested obligation; "
            "kernel-checked evidence upgrades the ledger entry to G2."
        ),
    ),
    warm: bool = typer.Option(
        False, "--warm", help="Check through persistent Pantograph sessions (UVIL_PANTOGRAPH)."
    ),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Source/obligation input -> Lean twin -> pinned-kernel attestation.

    Attested obligations become I5 proofs + ledger G1/G2 (kernel attestation,
    offline-replayable via `uvil attest`; G2 with --beq statement-faithfulness
    evidence); failed/unsupported obligations stay open with I7 diagnostics -
    a failed proof search is never a refutation. Skips cleanly (exit 0) when
    elan is not installed; falls back to plain batched compiles when the warm
    pool is not configured.
    """
    from ..adapters.lean.backend import PINNED_LEAN, LeanNotInstalled, LeanVersionMismatch
    from ..adapters.lean.pool import PantographNotInstalled

    obligations = _load_obligations(targets, state)

    from ..check.lean import check_lean as run_lean_check
    from ..check.lean import record_lean

    try:
        result = run_lean_check(obligations, check_timeout_s=timeout_s, beq=beq, warm=warm)
    except LeanNotInstalled as e:
        err.print(f"[yellow]skip[/yellow] Lean is not installed (pin: {PINNED_LEAN}): {e}")
        raise typer.Exit(code=0) from None
    except LeanVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e
    except PantographNotInstalled as e:
        if warm:
            err.print(f"[yellow]warm pool unavailable[/yellow] {e}; using plain compiles")
            result = run_lean_check(obligations, check_timeout_s=timeout_s, beq=beq, warm=False)
        else:  # pragma: no cover - only raised with warm=True
            raise

    store = ContentStore(_store_dir(state))
    record_lean(result, store, _load_ledger(state))

    assert result.run is not None
    by_obligation = {p.obligation_ref: p for p in result.proofs}
    table = Table(title=f"verdicts (lean4 {PINNED_LEAN})")
    table.add_column("obligation")
    table.add_column("status")
    table.add_column("ms")
    table.add_column("kernel")
    for verdict in result.run.verdicts:
        proof = by_obligation.get(verdict.obligation_ref)
        table.add_row(
            verdict.obligation_ref.rsplit(":", 1)[-1][:16],
            verdict.status,
            str(verdict.time_ms) if verdict.time_ms is not None else "-",
            (proof.backend.kernel_hash or "-")[:16] if proof else "-",
        )
    console.print(table)
    counts: dict[str, int] = {}
    for diag in result.diagnostics:
        counts[diag.kind] = counts.get(diag.kind, 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no diagnostics"
    attested = len(result.proofs)
    # mirror record_lean's G0/G1/G2 emission exactly
    kernel_checked = [e for e in result.evidence if e.soundness_discipline == "kernel-checked"]
    cls = "G0" if not attested else ("G2" if kernel_checked else "G1")
    typer.echo(
        f"run stored; ledger {cls} appended "
        f"({attested} kernel-attested; {len(kernel_checked)} kernel-checked BEq I9(s); {summary})"
    )
    for proof in result.proofs:
        typer.echo(
            f"proof: {artifact_id(proof)}  (replay offline: uvil attest {artifact_id(proof)})"
        )


@app.command("attest")
def attest(
    target: str = typer.Argument(
        ...,
        help="A stored proof artifact id, or a .lean/.thy file path to (re-)attest.",
    ),
    expect_hash: str | None = typer.Option(
        None, "--expect-hash", help="Verify the recomputed kernel hash against this value."
    ),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Offline kernel attestation replay.

    For a stored proof artifact ref: re-runs the pinned kernel (Lean 4 or
    Isabelle/HOL) on the stored inline proof file and verifies the recorded
    kernel_hash. For a `.lean` or `.thy` file path: compiles it and prints the
    computed kernel hash (attach --expect-hash to verify). No UVIL code
    participates in the verification itself - only the pinned toolchain.
    """
    from ..adapters.isabelle.backend import (
        ISABELLE_VERSION_ID,
        IsabelleBackend,
        IsabelleNotInstalled,
        IsabelleVersionMismatch,
    )
    from ..adapters.isabelle.backend import kernel_hash as isabelle_kernel_hash
    from ..adapters.lean.backend import (
        TOOLCHAIN_ID,
        LeanBackend,
        LeanNotInstalled,
        LeanVersionMismatch,
        kernel_hash,
    )
    from ..artifacts import Proof

    path = Path(target)
    inline: str
    recorded: str | None = None
    proof_format = "lean-proof-term"
    if path.exists() and path.suffix in (".lean", ".thy"):
        inline = path.read_text(encoding="utf-8")
        if path.suffix == ".lean":
            if inline.endswith("\n") and not (
                expect_hash is not None and kernel_hash(inline) == expect_hash
            ):
                inline = inline[:-1]
            proof_format = "lean-proof-term"
        else:
            proof_format = "isabelle-theory"
    else:
        store = ContentStore(_store_dir(state))
        try:
            model = store.get_artifact(target)
        except (KeyError, ValueError) as e:
            err.print(f"[red]error[/red] {e}")
            raise typer.Exit(code=1) from e
        if not isinstance(model, Proof):
            err.print(
                f"[red]error[/red] attest requires a proof artifact, got {type(model).__name__}"
            )
            raise typer.Exit(code=1)
        if model.payload.inline is None or model.payload.format not in (
            "lean-proof-term",
            "isabelle-theory",
        ):
            err.print(
                f"[red]error[/red] only lean-proof-term / isabelle-theory inline payloads are "
                f"replayable, got format={model.payload.format!r}"
            )
            raise typer.Exit(code=1)
        proof_format = model.payload.format
        inline = model.payload.inline
        recorded = model.backend.kernel_hash

    if proof_format == "isabelle-theory":
        try:
            isa_backend = IsabelleBackend()
        except IsabelleNotInstalled as e:
            err.print(f"[yellow]skip[/yellow] {e}")
            raise typer.Exit(code=0) from None
        except IsabelleVersionMismatch as e:
            err.print(f"[red]version mismatch[/red] {e}")
            raise typer.Exit(code=1) from e
        exit0, output, _ = isa_backend._run_build(inline)
        computed = isabelle_kernel_hash(inline)
        toolchain_label = ISABELLE_VERSION_ID
    else:
        try:
            backend = LeanBackend()
        except LeanNotInstalled as e:
            err.print(f"[yellow]skip[/yellow] {e}")
            raise typer.Exit(code=0) from None
        except LeanVersionMismatch as e:
            err.print(f"[red]version mismatch[/red] {e}")
            raise typer.Exit(code=1) from e

        with tempfile.NamedTemporaryFile(
            "w", suffix="-attest.lean", delete=False, encoding="utf-8"
        ) as f:
            f.write(inline)
            proof_file = Path(f.name)
        try:
            proc = subprocess.run(
                [backend.executable, proof_file.name],
                capture_output=True,
                text=True,
                check=False,
                env=backend.env(),
                timeout=120,
                cwd=proof_file.parent,
            )
        finally:
            proof_file.unlink(missing_ok=True)
        exit0 = proc.returncode == 0
        output = (proc.stdout or "") + (proc.stderr or "")
        computed = kernel_hash(inline)
        toolchain_label = TOOLCHAIN_ID

    checks: list[tuple[str, bool]] = [("kernel exit-0", exit0)]
    if recorded is not None:
        checks.append(("kernel hash match", computed == recorded))
    if expect_hash is not None:
        checks.append(("expected hash match", computed == expect_hash))
    table = Table(title=f"attestation replay ({toolchain_label})")
    table.add_column("check")
    table.add_column("result")
    for name, ok in checks:
        table.add_row(name, "[green]ok[/green]" if ok else "[red]FAILED[/red]")
    table.add_row("kernel_hash", computed)
    console.print(table)
    if not all(ok for _, ok in checks):
        if output:
            err.print(output)
        raise typer.Exit(code=1)
    typer.echo("attestation verified; the pinned kernel accepts this proof file offline")


@app.command("check-esbmc")
def check_esbmc_cmd(
    files: list[Path] = typer.Argument(
        ..., exists=True, readable=True, help="C harness files (.c)."
    ),
    timeout_s: float | None = typer.Option(
        None,
        "--timeout-s",
        help="Per-harness subprocess budget (--timeout is unimplemented on Windows).",
    ),
    multi_property: bool = typer.Option(
        False,
        "--multi-property",
        help=(
            "Get a verdict on every property (v8.5 has no --bug-finding; this is "
            "the documented multi-property mode)."
        ),
    ),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """C harnesses -> ESBMC (pinned binary) -> I8 run + I6 traces + ledger.

    The model-checking analogue of `uvil check`: C sources are imported into
    obligations (documented subset; out-of-subset files fail loud with I7
    parse diagnostics) and checked by the pinned ESBMC binary. Verdicts are
    run records: they never discharge or refute a deductive obligation - a
    violation carries an I6 trace, and the ledger entry is G1 (model-checking
    run record) or G0. Skips cleanly (exit 0) when ESBMC is not installed.
    """
    from ..adapters.esbmc.backend import (
        PINNED_ESBMC,
        EsbmcNotInstalled,
        EsbmcVersionMismatch,
    )
    from ..adapters.esbmc.import_c import import_c
    from ..check.esbmc import CHarness, record_esbmc
    from ..check.esbmc import check_esbmc as run_esbmc_check

    harnesses: list[CHarness] = []
    for file in files:
        source = file.read_text(encoding="utf-8")
        imported = import_c(source, filename=file.name)
        for d in imported.diagnostics:
            err.print(f"[red]I7 parse diagnostic[/red] {file}:{d.loc.line}: {d.native_message}")
        if not imported.ok:
            raise typer.Exit(code=1)
        obligations = imported.obligations
        if not obligations:
            err.print(
                f"[yellow]note[/yellow] {file}: imported with zero obligations "
                "(no assertion calls in the subset)"
            )
        harnesses.append(CHarness(source=source, filename=file.name, obligations=obligations))
    if not any(h.obligations for h in harnesses):
        err.print("[red]error[/red] no obligations found in input")
        raise typer.Exit(code=1)

    try:
        result = run_esbmc_check(harnesses, timeout_s=timeout_s, multi_property=multi_property)
    except EsbmcNotInstalled as e:
        err.print(f"[yellow]skip[/yellow] ESBMC is not installed (pin: {PINNED_ESBMC}): {e}")
        raise typer.Exit(code=0) from None
    except EsbmcVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e

    store = ContentStore(_store_dir(state))
    record_esbmc(result, store, _load_ledger(state))

    assert result.run is not None
    table = Table(title=f"verdicts (esbmc {PINNED_ESBMC}; model-checking run record)")
    table.add_column("obligation")
    table.add_column("status")
    table.add_column("ms")
    table.add_column("verdict")
    for v in result.run.verdicts:
        table.add_row(
            v.obligation_ref.rsplit(":", 1)[-1][:16],
            v.status,
            str(v.time_ms) if v.time_ms is not None else "-",
            (v.note or "-").removeprefix("model-checking: "),
        )
    console.print(table)
    traces = len(result.counterexamples)
    verified = sum(
        1 for v in result.run.verdicts if (v.note or "").startswith("model-checking: verified")
    )
    esbmc_cls = "G1" if verified else "G0"
    counts: dict[str, int] = {}
    for diag in result.diagnostics:
        counts[diag.kind] = counts.get(diag.kind, 0) + 1
    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no diagnostics"
    typer.echo(
        f"run stored; ledger {esbmc_cls} appended (model-checking run record; "
        f"{traces} trace(s); {summary})"
    )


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
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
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
            for model in (proc.program, proc.spec, *proc.obligations):
                if store is not None:
                    typer.echo(store.put_artifact(model))
                else:
                    assert out is not None
                    payload = {
                        "uvil_type": model.uvil_type,
                        "schema_version": model.schema_version,
                        "artifact": model.model_dump(mode="json"),
                    }
                    name = f"{proc.name}.{model.uvil_type}.{len(list(out.iterdir()))}.json"
                    text = json.dumps(payload, indent=2, sort_keys=True)
                    (out / name).write_text(text, encoding="utf-8")
                    console.print(f"wrote {out / name}")
            if verify_result is not None:
                for obl in proc.obligations:
                    proof = vendor_result_proof(obl, verify_result)
                    if store is not None:
                        typer.echo(store.put_artifact(proof))
                    else:
                        assert out is not None
                        payload = {
                            "uvil_type": proof.uvil_type,
                            "schema_version": proof.schema_version,
                            "artifact": proof.model_dump(mode="json"),
                        }
                        name = f"{proc.name}.proof.{len(list(out.iterdir()))}.json"
                        (out / name).write_text(
                            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
                        )
                        console.print(f"wrote {out / name}")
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
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
    any_procedure = False
    for file in files:
        result = import_verus(file.read_text(encoding="utf-8"), filename=file.name)
        for d in result.diagnostics:
            err.print(f"[red]I7 {d.kind} diagnostic[/red] {file}:{d.loc.line}: {d.native_message}")
        if not result.procedures and result.diagnostics:
            raise typer.Exit(code=1)
        any_procedure = any_procedure or bool(result.procedures)
        for proc in result.procedures.values():
            for model in (proc.program, proc.spec, *proc.obligations):
                if store is not None:
                    typer.echo(store.put_artifact(model))
                else:
                    assert out is not None
                    payload = {
                        "uvil_type": model.uvil_type,
                        "schema_version": model.schema_version,
                        "artifact": model.model_dump(mode="json"),
                    }
                    name = f"{proc.name}.{model.uvil_type}.{len(list(out.iterdir()))}.json"
                    text = json.dumps(payload, indent=2, sort_keys=True)
                    (out / name).write_text(text, encoding="utf-8")
                    console.print(f"wrote {out / name}")
    if not any_procedure:
        err.print("[red]error[/red] no procedures imported")
        raise typer.Exit(code=1)


@app.command("check-isabelle")
def check_isabelle_cmd(
    targets: list[str] = typer.Argument(..., help=_TARGET_HELP),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Per-build budget."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Source/obligation input -> Isabelle/HOL twin -> pinned-bundle attestation.

    The cross-language symmetric of `check-lean` (input obligations in, HOL twin out).
    Attested obligations become I5 proofs + ledger G1 (kernel attestation,
    offline-replayable via the pinned bundle); out-of-boundary obligations
    stay open with an I7 + a measured lossy I9; a failed proof search is
    never a refutation. Skips cleanly (exit 0) when Isabelle is not installed.
    """
    from ..adapters.isabelle.backend import (
        PINNED_ISABELLE,
        IsabelleNotInstalled,
        IsabelleVersionMismatch,
    )
    from ..check.isabelle import check_isabelle as run_isabelle_check
    from ..check.isabelle import record_isabelle

    obligations = _load_obligations(targets, state)

    try:
        result = run_isabelle_check(obligations, check_timeout_s=timeout_s)
    except IsabelleNotInstalled as e:
        err.print(f"[yellow]skip[/yellow] Isabelle is not installed (pin: {PINNED_ISABELLE}): {e}")
        raise typer.Exit(code=0) from None
    except IsabelleVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e

    store = ContentStore(_store_dir(state))
    record_isabelle(result, store, _load_ledger(state))

    assert result.run is not None
    by_obligation = {p.obligation_ref: p for p in result.proofs}
    table = Table(title=f"verdicts (isabelle-hol {PINNED_ISABELLE})")
    table.add_column("obligation")
    table.add_column("status")
    table.add_column("ms")
    table.add_column("kernel")
    for verdict in result.run.verdicts:
        proof = by_obligation.get(verdict.obligation_ref)
        table.add_row(
            verdict.obligation_ref.rsplit(":", 1)[-1][:16],
            verdict.status,
            str(verdict.time_ms) if verdict.time_ms is not None else "-",
            (proof.backend.kernel_hash or "-")[:16] if proof else "-",
        )
    console.print(table)
    downgrades = sum(1 for t in result.translations if t.soundness_discipline == "lossy")
    attested = len(result.proofs)
    typer.echo(
        f"run stored; ledger {'G1' if attested else 'G0'} appended "
        f"({attested} HOL-attested; {downgrades} measured downgrade(s))"
    )


@app.command("record-translator")
def record_translator_cmd(
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Record the D1 verified-translator evidence (check/translator.py).

    Kernel-checks `lean/UVIL/Core.lean` under the pinned toolchain and records
    the kernel-checked I9 + the G1 ledger entry committing to the exact file
    bytes + toolchain id. G3 classification requires this evidence to be live
    (condition 4). Idempotent at the CAS. Skips cleanly (exit 0) when elan is
    not installed; hard-errors when the pinned kernel rejects the file.
    """
    from ..adapters.lean.backend import PINNED_LEAN, LeanVersionMismatch
    from ..check.translator import TranslatorNotInstalled, translator_evidence

    store = ContentStore(_store_dir(state))
    try:
        ref = translator_evidence(store, _load_ledger(state))
    except TranslatorNotInstalled as e:
        err.print(f"[yellow]skip[/yellow] Lean is not installed (pin: {PINNED_LEAN}): {e}")
        raise typer.Exit(code=0) from None
    except LeanVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e
    typer.echo(f"D1 verified-translator evidence recorded: {ref}")


# Pre-registered X10/X11 targets (EXPERIMENTS.md §12/§13) - enforced by this
# command itself, X3-precedent (bench): a missed target fails loud, exit 1.
CHAIN_RATE_TARGET = 1.0
COVERAGE_TARGET = 1.0
G3_SCOPE_TARGET = 1.0

# repo layout pin (same discipline as check.translator.core_lean_path):
# src/uvil/cli/main.py -> parents[3] = the UVIL project root
_REPO_ROOT = Path(__file__).resolve().parents[3]


def _manifest_obligation_refs(manifest_path: Path, corpus_dir: Path) -> dict[str, str]:
    """Resolve a curated expected.json whitelist (obligation identities) to
    the canonical obligation artifact refs, by re-importing the manifest's
    Boogie files (deterministic import - the same discipline as
    `uvil corpus verify`). Fails loud when any entry cannot be resolved."""
    from ..adapters.boogie.lower import import_module as boogie_import
    from ..store import obligation_identity_for

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected: dict[str, dict[str, str]] = data["expected"]
    by_file: dict[str, list[tuple[str, str]]] = {}
    for obl_id, entry in expected.items():
        by_file.setdefault(entry["boogie_file"], []).append((obl_id, entry["proc"]))

    refs: dict[str, str] = {}
    for rel in sorted(by_file):
        path = corpus_dir / rel
        if not path.exists():
            err.print(f"[red]error[/red] manifest Boogie file not found: {path}")
            raise typer.Exit(code=1)
        result = boogie_import(path.read_text(encoding="utf-8"), filename=path.name)
        if not result.ok:
            err.print(f"[red]error[/red] manifest Boogie file failed to import: {path}")
            raise typer.Exit(code=1)
        for obl_id, proc_name in by_file[rel]:
            procs = [p for name, p in result.procedures.items() if name == proc_name]
            for proc in procs:
                for obl in proc.obligations:
                    ident = obligation_identity_for(obl)
                    if ident == obl_id:
                        refs[obl_id] = artifact_id(obl)
    missing = sorted(set(expected) - set(refs))
    if missing:
        err.print(
            f"[red]error[/red] {len(missing)} manifest obligation(s) could not be "
            f"resolved from {corpus_dir} (deterministic import mismatch), e.g. {missing[0]}"
        )
        raise typer.Exit(code=1)
    return refs


@app.command("guarantees")
def guarantees_cmd(
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
    emit: bool = typer.Option(
        False,
        "--emit",
        help=(
            "Append the earned G3/G4 ledger entries (without it: classify and "
            "print only - a dry run). Exit 1 when the G4 bar fails."
        ),
    ),
    json_out: bool = typer.Option(
        False, "--json", help="Print the classification summary JSON only."
    ),
    scope_manifest: Path | None = typer.Option(
        None,
        "--scope-manifest",
        exists=True,
        help=(
            "Curated expected.json whitelist restricting the G4 scope "
            "(obligation identities are resolved against the Boogie corpus)."
        ),
    ),
    corpus_dir: Path | None = typer.Option(
        None,
        "--corpus-dir",
        exists=True,
        help="Boogie corpus root for --scope-manifest resolution (default: corpora/boogie).",
    ),
    certify: bool = typer.Option(
        False,
        "--certify",
        help=(
            "ADR 0012: emit the structured certificate for this classification "
            "and kernel-check it with the pinned Lean toolchain "
            "(lean4-guarantee-checker). Skips cleanly (exit 0) without elan; "
            "HARD-ERRORS when the kernel rejects a claim (fail loud). Records "
            "the acceptance as a G1 ledger entry over the certification."
        ),
    ),
) -> None:
    """Classify the state's guarantee chain (G0-G4) - offline, deterministic.

    Applies the G3 rule per obligation (ADR 0011: G2 base + lossless SMT
    boundary + chain integrity + live D1 evidence + z3/Lean consistency) and
    the G4 rule over the constructive scope (every in-scope obligation
    decided, discharged-in-scope at G3, refuted-in-scope witnessed). Withheld
    G4s are reported with their blocker list - withholding is a result, not
    an error; the pre-registered targets are enforced with exit 1.
    """
    from ..check.guarantees import classify_state, record_chain

    store = ContentStore(_store_dir(state))
    ledger = _load_ledger(state)
    manifest_refs: dict[str, str] | None = None
    if scope_manifest is not None:
        default_corpus = _REPO_ROOT / "corpora" / "boogie"
        manifest_refs = _manifest_obligation_refs(
            scope_manifest, corpus_dir if corpus_dir is not None else default_corpus
        )
    classification = classify_state(
        store, ledger, manifest_refs=set(manifest_refs.values()) if manifest_refs else None
    )
    cert_bundle = None
    if certify:
        from ..adapters.lean.backend import PINNED_LEAN, LeanNotInstalled, LeanVersionMismatch
        from ..check.certificates import CERTIFICATES_TARGET_KIND
        from ..check.certificates import certify as run_certify

        try:
            cert_bundle = run_certify(classification)
        except LeanNotInstalled as e:
            err.print(f"[yellow]skip[/yellow] Lean is not installed (pin: {PINNED_LEAN}): {e}")
            raise typer.Exit(code=0) from None
        except LeanVersionMismatch as e:
            err.print(f"[red]version mismatch[/red] {e}")
            raise typer.Exit(code=1) from e

    appended = record_chain(classification, store, ledger, state=state) if emit else []

    cert_digest: str | None = None
    cert_path: Path | None = None
    cert_already_recorded = False
    cert_n_obligations = 0
    if cert_bundle is not None:
        from ..artifacts.translation import Residuals, Translation

        cert, cert_source, cert_digest = cert_bundle
        cert_n_obligations = len(cert.obligations)
        cert_path = state / "guarantees-cert.json"
        cert_path.write_text(cert.to_json_text(), encoding="utf-8")
        cert_lean_path = state / "guarantees-cert.lean"
        cert_lean_path.write_text(cert_source, encoding="utf-8", newline="\n")
        cert_i9 = Translation(
            source_artifact="uvil:guarantees-cert@1:state",
            target_artifact=f"lean:UVIL/Certificates.lean:{cert_digest}",
            source_kind="guarantee-classification",
            target_kind=CERTIFICATES_TARGET_KIND,
            mapping=[
                {
                    "verifier": "lean/UVIL/Certificates.lean",
                    "entry": "Uvil.verifyCertificate",
                    "obligations": str(cert_n_obligations),
                }
            ],
            soundness_discipline="kernel-checked",
            residuals=Residuals(),
            notes=(
                "ADR 0012 kernel-checked guarantee certificate; offline replay: "
                f"uvil attest {cert_lean_path} --expect-hash {cert_digest}"
            ),
        )
        cert_ref = store.put_artifact(cert_i9)
        if any(cert_ref in e.artifact_refs for e in ledger.entries()):
            cert_already_recorded = True
        else:
            ledger.append(
                [cert_ref],
                guarantee_class="G1",
                attestation=Attestation(
                    tool="lean4",
                    version=PINNED_LEAN,
                    kernel_hash=cert_digest,
                    detail=(
                        f"kernel-checked guarantee certificate (ADR 0012, target kind "
                        f"{CERTIFICATES_TARGET_KIND}): verifyCertificate over "
                        f"{cert_n_obligations} obligation(s) accepted by the pinned "
                        "kernel; offline-replayable via uvil attest on guarantees-cert.lean"
                    ),
                ),
            )

    if json_out:
        rate = classification.chain_integrity_rate()
        payload: dict[str, object] = {
            "counts": classification.counts,
            "lean_attested": classification.lean_attested,
            "chain_integrity_rate": rate,
            "scope": len(classification.scope_ids),
            "decided": classification.decided,
            "g4_emitted": classification.g4_emitted,
            "g4_blockers": classification.g4_blockers,
            "appended": len(appended),
        }
        if cert_digest is not None and cert_path is not None:
            payload["certified"] = cert_digest
            payload["certificate_file"] = str(cert_path)
            payload["certificate_lean_file"] = str(state / "guarantees-cert.lean")
            payload["certificate_obligations"] = cert_n_obligations
        if manifest_refs is not None and classification.scope_ids:
            g3_scope = sum(1 for e in classification.entries if e.scope and e.cls == "G3")
            payload["coverage"] = classification.decided / len(classification.scope_ids)
            payload["g3_rate_in_scope"] = (
                g3_scope / classification.decided if classification.decided else 0.0
            )
        typer.echo(json.dumps(payload, sort_keys=True, indent=2))
    else:
        if cert_digest is not None and cert_path is not None:
            if cert_already_recorded:
                typer.echo(f"certificate already recorded ({cert_digest}); ledger unchanged")
            else:
                typer.echo(
                    f"certificate kernel-checked ({cert_n_obligations} obligations): {cert_digest}"
                )
            typer.echo(f"cert state file: {cert_path}")
        table = Table(title="guarantee classification (offline, ledger-derived)")
        table.add_column("obligation")
        table.add_column("class")
        table.add_column("scope")
        table.add_column("reasons")
        for entry in classification.entries:
            table.add_row(
                entry.ref.rsplit(":", 1)[-1][:16],
                entry.cls,
                "yes" if entry.scope else "-",
                ("; ".join(entry.reasons))[:80] if entry.reasons else "-",
            )
        console.print(table)
        counts = classification.counts
        summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        typer.echo(f"counts: {summary} | lean-attested={classification.lean_attested}")
        rate = classification.chain_integrity_rate()
        if rate is not None:
            typer.echo(
                f"chain-integrity rate (G3 / lean-attested): {rate:.3f} "
                f"(target {CHAIN_RATE_TARGET})"
            )
        if manifest_refs is not None and classification.scope_ids:
            coverage = classification.decided / len(classification.scope_ids)
            g3_scope = sum(1 for e in classification.entries if e.scope and e.cls == "G3")
            g3_rate = g3_scope / classification.decided if classification.decided else 0.0
            typer.echo(
                f"scope |S|={len(classification.scope_ids)} decided={classification.decided} "
                f"coverage={coverage:.3f} (target {COVERAGE_TARGET}) "
                f"G3-in-scope rate={g3_rate:.3f} (target {G3_SCOPE_TARGET})"
            )
        if classification.g4_emitted:
            console.print("[green]G4 emitted[/green] (fragment-conditional completeness)")
        else:
            console.print(
                f"[yellow]G4 withheld[/yellow]: {len(classification.g4_blockers)} blocker(s)"
            )
            for blocker in classification.g4_blockers[:10]:
                err.print(f"  [red]blocker[/red] {blocker}")
            if len(classification.g4_blockers) > 10:
                err.print(f"  ... and {len(classification.g4_blockers) - 10} more")
        if emit:
            typer.echo(f"ledger: {len(appended)} entr(y|ies) appended by this run")

    failed = False
    rate = classification.chain_integrity_rate()
    if rate is not None and rate < CHAIN_RATE_TARGET:
        err.print(f"[red]FAILED[/red] chain-integrity rate {rate:.3f} < target {CHAIN_RATE_TARGET}")
        failed = True
    if manifest_refs is not None:
        if not classification.scope_ids:
            err.print(
                "[red]FAILED[/red] scope manifest resolved but the constructive scope is empty"
            )
            failed = True
        else:
            coverage = classification.decided / len(classification.scope_ids)
            if coverage < COVERAGE_TARGET:
                err.print(
                    f"[red]FAILED[/red] scope coverage {coverage:.3f} < target {COVERAGE_TARGET}"
                )
                failed = True
    if emit and not classification.g4_emitted:
        err.print("[red]FAILED[/red] G4 bar not met (--emit); blockers listed above")
        failed = True
    if failed:
        raise typer.Exit(code=1)
    if not json_out:
        typer.echo("guarantees ok: targets met")


@app.command("bench")
def bench_cmd(
    corpus: Path = typer.Option(
        Path("corpora/churn"), "--corpus", help="Churn corpus directory (expected.json)."
    ),
    state: Path = typer.Option(
        Path(".uvil-bench"), "--state", help="Bench state directory (cache + ledger)."
    ),
    backend: str = typer.Option("z3", "--backend", help="SMT backend: z3 or cvc5."),
    json_out: bool = typer.Option(False, "--json", help="Print the metrics JSON only."),
) -> None:
    """Run the M5 churn benchmark: incremental-protocol metrics, deterministically.

    Primes the verdict cache with each committed baseline scenario, measures
    the churned run, and reports the count-based metrics (cache-hit rate,
    churn survival, control-group hit rate, partition fidelity, downgrade
    rate). Exits 1 if the recorded targets are missed.
    """
    from ..protocol.bench import results_markdown, run_benchmark, targets_met

    if not (corpus / "expected.json").exists():
        err.print(f"[red]error[/red] missing {corpus / 'expected.json'}")
        raise typer.Exit(code=1)
    result = run_benchmark(corpus, state, backend=backend)
    if json_out:
        typer.echo(json.dumps(result.metrics, sort_keys=True, indent=2))
    else:
        table = Table(title=f"churn benchmark ({backend}, {result.metrics['scenarios']} scenarios)")
        table.add_column("metric")
        table.add_column("value")
        table.add_column("target")
        rows: list[tuple[str, str, str]] = [
            ("obligations (churned runs)", str(result.metrics["obligations"]), "-"),
            ("reused", str(result.metrics["reused"]), "-"),
            ("recomputed", str(result.metrics["recomputed"]), "-"),
            (
                "cache-hit rate",
                f"{result.metrics['cache_hit_rate']:.3f}",
                f">= {result.metrics['cache_hit_target']}",
            ),
            ("no-op control hit rate", f"{result.metrics['no_op_hit_rate']:.3f}", "== 1.0"),
            (
                "churn survival",
                f"{result.metrics['churn_survival']:.3f}",
                f">= {result.metrics['churn_survival_target']}",
            ),
            ("partition fidelity", f"{result.metrics['fidelity']:.3f}", "== 1.0"),
            ("downgrade rate", f"{result.metrics['downgrade_rate']:.3f}", "== 0.0"),
        ]
        for metric, value, target in rows:
            table.add_row(metric, value, target)
        console.print(table)
        typer.echo(results_markdown(result.metrics))
    if not targets_met(result.metrics):
        err.print("[red]FAILED[/red] benchmark targets not met")
        raise typer.Exit(code=1)
    if not json_out:
        typer.echo("bench ok: targets met")


@app.command()
def shadows(
    spec_file: Path = typer.Argument(
        ..., exists=True, readable=True, help="Specification artifact envelope JSON."
    ),
    backend: str = typer.Option("z3", "--backend", help="SMT backend: z3 or cvc5."),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Per-probe budget."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory; records I6/I7 into the CAS."),
) -> None:
    """Evaluate a spec's shadow set (R4): vacuity probes per shadow hypothesis."""
    import dataclasses

    from ..artifacts import Specification

    try:
        data = json.loads(spec_file.read_text(encoding="utf-8"))
        model = parse_artifact(data, expected_type="specification")
    except (OSError, json.JSONDecodeError, ValueError, KeyError) as e:
        err.print(f"[red]error[/red] cannot load specification from {spec_file}: {e}")
        raise typer.Exit(code=1) from e
    assert isinstance(model, Specification)

    from ..check.shadows import evaluate_shadows

    timeout_ms = int(timeout_s * 1000) if timeout_s is not None else None
    result = evaluate_shadows(model, backend=backend, timeout_ms=timeout_ms)

    table = Table(title=f"shadow set ({backend})")
    table.add_column("shadow")
    table.add_column("expect")
    table.add_column("status")
    table.add_column("detail")
    for outcome in result.outcomes:
        table.add_row(outcome.name, outcome.expect, outcome.status, outcome.detail)
    console.print(table)

    store = ContentStore(_store_dir(state))
    stored = [store.put_artifact(a) for a in (*result.counterexamples, *result.diagnostics)]
    typer.echo(
        json.dumps(
            {
                "ok": result.ok,
                "outcomes": [dataclasses.asdict(o) for o in result.outcomes],
                "counterexamples": [artifact_id(a) for a in result.counterexamples],
                "diagnostics": [artifact_id(a) for a in result.diagnostics],
                "stored": stored,
            },
            sort_keys=True,
        )
    )


corpus_app = typer.Typer(help="Corpus operations")
app.add_typer(corpus_app, name="corpus")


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

    from ..adapters.boogie.lower import import_module as boogie_import
    from ..store import obligation_identity_for

    problems = 0
    seen: set[str] = set()
    for rel_path in sorted({e["file"] for e in expected.values()}):
        path = corpus_dir / rel_path
        if not path.exists():
            err.print(f"[red]missing corpus file[/red] {path}")
            problems += 1
            continue
        result = boogie_import(path.read_text(encoding="utf-8"), filename=path.name)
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


@ledger_app.command("append")
def ledger_append(
    refs: list[str] = typer.Option(..., "--ref", help="Artifact reference (repeatable)."),
    guarantee: str = typer.Option(..., "--guarantee", help=f"One of {GUARANTEE_CLASSES}."),
    tool: str | None = typer.Option(None, "--tool", help="Attesting tool name."),
    version: str | None = typer.Option(None, "--version", help="Attesting tool version."),
    kernel_hash: str | None = typer.Option(None, "--kernel-hash", help="Kernel hash."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Append a guarantee entry to the ledger."""
    ledger = _load_ledger(state)
    attestation = (
        Attestation(tool=tool or "unknown", version=version, kernel_hash=kernel_hash)
        if (tool or kernel_hash)
        else None
    )
    try:
        entry = ledger.append(refs, guarantee, attestation=attestation)
    except ValueError as e:
        err.print(f"[red]error[/red] {e}")
        raise typer.Exit(code=1) from e
    console.print(f"appended seq={entry.seq} {entry.guarantee_class} {entry.entry_hash}")


@ledger_app.command("verify")
def ledger_verify(
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
    expect_head: str | None = typer.Option(
        None,
        "--expect-head",
        help=(
            "The entry_hash the chain must end at (an external anchor): "
            "without it, deleting the LAST entries leaves a valid shorter "
            "chain that verifies clean; with it, truncation is caught too."
        ),
    ),
) -> None:
    """Verify the ledger hash chain (tamper evidence)."""
    ledger = _load_ledger(state)
    defects = ledger.verify(expected_head=expect_head)
    if defects:
        for d in defects:
            err.print(f"[red]DEFECT[/red] {d}")
        raise typer.Exit(code=1)
    count = len(ledger.entries())
    anchor = ", head anchored" if expect_head else ""
    console.print(f"[green]ok[/green] ledger intact ({count} entries, chain verified{anchor})")


@ledger_app.command("diff")
def ledger_diff(
    other: Path = typer.Argument(..., exists=True, help="Another ledger.jsonl to diff against."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Diff two ledger journals by entry hash."""
    ledger = _load_ledger(state)
    result = ledger.diff(Ledger(other))
    console.print_json(json.dumps(result, sort_keys=True))


def main() -> None:
    app()


if __name__ == "__main__":
    main()
