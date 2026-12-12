"""Shared Typer apps, consoles, input loaders, and artifact output helpers."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import typer
from rich.console import Console

from ..adapters.boogie.lower import ImportResult, import_module
from ..artifacts import Artifact, Obligation, parse_artifact, validate_artifact_registries
from ..ledger import Ledger
from ..store import ContentStore

app = typer.Typer(help="UVIL: Universal Verification Interchange Layer")
ledger_app = typer.Typer(help="Guarantee ledger operations")
app.add_typer(ledger_app, name="ledger")
corpus_app = typer.Typer(help="Corpus operations")
app.add_typer(corpus_app, name="corpus")

console = Console()
err = Console(stderr=True)

DEFAULT_STATE = Path(".uvil")

# repo layout pin (same discipline as check.translator.core_lean_path):
# src/uvil/cli/_common.py -> parents[3] = the UVIL project root
_REPO_ROOT = Path(__file__).resolve().parents[3]

_TARGET_HELP = (
    "Inputs: .bpl (Boogie), .dfy (Dafny), .st (Strata), .rs (Verus), "
    ".c (C subset), .smt2 (SMT-LIB2), .json (obligation artifact), "
    "or uvil:obligation@... CAS IDs."
)


def _store_dir(state: Path) -> Path:
    return state


def _load_ledger(state: Path) -> Ledger:
    return Ledger(state / "ledger.jsonl")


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


def _load_obligations_bundle(
    targets: list[str],
    state: Path,
    *,
    smt2_session: bool = True,
    persist_context: bool = False,
) -> tuple[list[Obligation], dict[str, str]]:
    """Load I4 Obligations (and any raw SMT-LIB2 scripts) from files, JSON, or CAS IDs."""
    obligations: list[Obligation] = []
    raw_scripts: dict[str, str] = {}
    store: ContentStore | None = None

    def get_store() -> ContentStore:
        nonlocal store
        if store is None:
            store = ContentStore(_store_dir(state))
        return store

    def absorb(imp: ImportResult, source_path: Path) -> None:
        for d in imp.diagnostics:
            err.print(
                f"[red]I7 {d.kind} diagnostic[/red] {source_path}:{d.loc.line}: {d.native_message}"
            )
        if not imp.ok:
            raise typer.Exit(code=1)
        if persist_context:
            s = get_store()
            for proc in imp.procedures.values():
                s.put_artifact(proc.program)
                s.put_artifact(proc.spec)
        obligations.extend(imp.obligations)
        from ..adapters.smt.session import collect_raw_scripts

        raw_scripts.update(collect_raw_scripts(imp))

    for target in targets:
        if target.startswith("uvil:"):
            try:
                model = get_store().get_artifact(target)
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
            absorb(import_module(sliced, filename=path.name), path)
        elif ext == ".bpl":
            absorb(import_module(path.read_text(encoding="utf-8"), filename=path.name), path)
        elif ext == ".st":
            from ..adapters.strata.importer import import_strata

            absorb(import_strata(path.read_text(encoding="utf-8"), filename=path.name), path)
        elif ext == ".rs":
            from ..adapters.verus.importer import import_verus

            absorb(import_verus(path.read_text(encoding="utf-8"), filename=path.name), path)
        elif ext == ".smt2":
            if smt2_session:
                from ..adapters.smt.session import import_smt2_session

                absorb(
                    import_smt2_session(
                        path.read_text(encoding="utf-8"), filename=path.name, allow_raw=True
                    ),
                    path,
                )
            else:
                from ..adapters.smt.import_smt2 import import_smt2

                absorb(import_smt2(path.read_text(encoding="utf-8"), filename=path.name), path)
        elif ext == ".c":
            from ..adapters.esbmc.import_c import import_c

            c_imported = import_c(path.read_text(encoding="utf-8"), filename=path.name)
            for d in c_imported.diagnostics:
                err.print(
                    f"[red]I7 {d.kind} diagnostic[/red] {path}:{d.loc.line}: {d.native_message}"
                )
            if not c_imported.ok:
                raise typer.Exit(code=1)
            if persist_context:
                s = get_store()
                for harness in c_imported.harnesses:
                    s.put_artifact(harness.program)
                    s.put_artifact(harness.spec)
            obligations.extend(c_imported.obligations)
        else:
            err.print(
                f"[red]error[/red] unsupported input format {path.suffix!r} for {path} "
                "(expected .bpl, .dfy, .st, .rs, .c, .smt2, .json, or uvil:obligation@...)"
            )
            raise typer.Exit(code=1)

    if not obligations:
        err.print("[red]error[/red] no obligations found in input")
        raise typer.Exit(code=1)
    for obl in obligations:
        try:
            validate_artifact_registries(obl)
        except ValueError as e:
            err.print(f"[red]error[/red] {e}")
            raise typer.Exit(code=1) from e
    return obligations, raw_scripts


def _load_obligations(targets: list[str], state: Path) -> list[Obligation]:
    """Load I4 Obligations from source files (.bpl/.dfy/.st/.rs/.c/.smt2), JSON, or CAS IDs."""
    obligations, _raw = _load_obligations_bundle(targets, state, smt2_session=False)
    return obligations


def _emit_models(
    models: Sequence[Artifact],
    proc_name: str,
    store: ContentStore | None,
    out: Path | None,
    counter: int,
) -> int:
    """Write imported artifacts either into the CAS or sequentially as envelope JSONs."""
    for model in models:
        if store is not None:
            typer.echo(store.put_artifact(model))
        else:
            assert out is not None
            payload = {
                "uvil_type": model.uvil_type,
                "schema_version": model.schema_version,
                "artifact": model.model_dump(mode="json"),
            }
            name = f"{proc_name}.{model.uvil_type}.{counter}.json"
            text = json.dumps(payload, indent=2, sort_keys=True)
            (out / name).write_text(text, encoding="utf-8")
            console.print(f"wrote {out / name}")
            counter += 1
    return counter


def _emit_import(result: ImportResult, out: Path | None, state: Path) -> None:
    for d in result.diagnostics:
        err.print(f"[red]I7 parse diagnostic[/red] {d.loc.file}:{d.loc.line}: {d.native_message}")
    if not result.procedures and result.diagnostics:
        raise typer.Exit(code=1)
    store = ContentStore(_store_dir(state)) if out is None else None
    counter = 0
    if out is not None:
        out.mkdir(parents=True, exist_ok=True)
        counter = sum(1 for _ in out.iterdir())
    for proc in result.procedures.values():
        counter = _emit_models(
            (proc.program, proc.spec, *proc.obligations),
            proc.name,
            store,
            out,
            counter,
        )
