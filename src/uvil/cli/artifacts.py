"""Store, schema, render, and ledger commands for the `uvil` CLI."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.table import Table

from ..artifacts import parse_artifact
from ..ledger import GUARANTEE_CLASSES, Attestation, Ledger
from ..schemas import build_schema
from ..store import ContentStore, merkle_root
from ._common import (
    DEFAULT_STATE,
    _load_ledger,
    _store_dir,
    app,
    console,
    err,
    ledger_app,
)


@app.command()
def init(
    project: bool = typer.Option(
        False, "--project", help="Also create a starter uvil.toml in the current directory."
    ),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Initialize a UVIL workspace (object store + ledger)."""
    ContentStore(_store_dir(state))
    ledger = _load_ledger(state)
    ledger.path.touch(exist_ok=True)
    if project:
        from ..project import render_default_uvil_toml

        cfg_path = Path("uvil.toml")
        if not cfg_path.exists():
            cfg_path.write_text(
                render_default_uvil_toml(Path.cwd().name or "uvil-project"),
                encoding="utf-8",
            )
            console.print(f"[green]wrote[/green] {cfg_path.resolve()}")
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
    digests = [
        p.name
        for d in store.objects.iterdir()
        if d.is_dir()
        for p in d.iterdir()
        if p.is_file() and not p.name.startswith(".tmp")
    ]
    table = Table(title="store summary")
    table.add_column("objects")
    table.add_column("merkle root")
    table.add_row(str(len(digests)), merkle_root(digests) if digests else "-")
    console.print(table)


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
