"""Evaluation, classification, benchmark, and shadow commands."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.table import Table

from ..adapters.boogie.lower import import_module as boogie_import
from ..artifacts import artifact_id, parse_artifact
from ..ledger import Attestation
from ..store import ContentStore
from ._common import (
    _REPO_ROOT,
    DEFAULT_STATE,
    _load_ledger,
    _store_dir,
    app,
    console,
    err,
)

# Pre-registered X10/X11 targets (EXPERIMENTS.md §12/§13) - enforced by guarantees_cmd.
CHAIN_RATE_TARGET = 1.0
COVERAGE_TARGET = 1.0
G3_SCOPE_TARGET = 1.0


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


def _manifest_obligation_refs(manifest_path: Path, corpus_dir: Path) -> dict[str, str]:
    """Resolve a curated expected.json whitelist (obligation identities) to
    canonical obligation artifact refs, failing loud on mismatches."""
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
        # Store portable filename rather than local filesystem path so CAS hashes are reproducible.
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
                f"uvil attest {cert_lean_path.name} --expect-hash {cert_digest}"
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
    json_out: bool = typer.Option(
        False, "--json", help="Print the machine JSON payload only (suppress summary table)."
    ),
    strict: bool = typer.Option(
        False, "--strict", help="Exit 1 when any shadow fails (vacuous/unknown/timeout/parse)."
    ),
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

    if not json_out:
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
    if strict and not result.ok:
        raise typer.Exit(code=1)
