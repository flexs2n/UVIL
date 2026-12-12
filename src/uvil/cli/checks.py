"""Checker and attestation CLI commands (`check`, `check-lean`, `check-isabelle`, `attest`)."""

from __future__ import annotations

import json
from pathlib import Path

import typer
from rich.table import Table

from ..artifacts import artifact_id
from ..render import to_common_json
from ..store import ContentStore
from ._common import (
    _TARGET_HELP,
    DEFAULT_STATE,
    _load_ledger,
    _load_obligations,
    _load_obligations_bundle,
    _store_dir,
    app,
    console,
    err,
)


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
    proofs: bool = typer.Option(
        False,
        "--proofs",
        help="Extract solver proof objects (Alethe+Carcara for cvc5; structural audit for Z3).",
    ),
    escalate_lean: bool = typer.Option(
        False,
        "--escalate-lean",
        help="Escalate discharged core-AST obligations to Lean 4 kernel + BEq (skip-if-absent).",
    ),
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Source/obligation input -> SMT check -> verdict table + ledger G1."""
    obligations, raw_scripts = _load_obligations_bundle(
        targets, state, smt2_session=True, persist_context=True
    )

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
            raw_scripts=raw_scripts,
            produce_proofs=proofs,
        )
        incremental_info = dict(checked.merkle)
        incremental_info["reused"] = len(checked.reused)
        incremental_info["recomputed"] = len(checked.recomputed)
        checked_result = checked.result
    else:
        checked_result = run_check(
            obligations,
            backend=backend,
            timeout_ms=timeout_ms,
            discipline=discipline,
            store=store,
            raw_scripts=raw_scripts,
            produce_proofs=proofs,
        )
        record(checked_result, store, ledger)

    assert checked_result.run is not None
    cached = set(checked_result.run.config.get("cached", []))
    counts: dict[str, int] = {}
    for v in checked_result.run.verdicts:
        counts[v.status] = counts.get(v.status, 0) + 1

    lean_escalation: dict[str, object] | None = None
    if escalate_lean:
        from ..adapters.lean.backend import LeanNotInstalled
        from ..adapters.smt.session import is_raw_smt2_obligation
        from ..check.lean import check_lean as run_lean_check
        from ..check.lean import record_lean

        discharged_core = [
            o
            for o in obligations
            if not is_raw_smt2_obligation(o)
            and any(
                v.obligation_ref == artifact_id(o) and v.status == "discharged"
                for v in checked_result.run.verdicts
            )
        ]
        if discharged_core:
            try:
                lean_res = run_lean_check(discharged_core, check_timeout_s=timeout_s, beq=True)
                record_lean(lean_res, store, ledger)
                lean_escalation = {
                    "skipped": False,
                    "attested": len(lean_res.proofs),
                    "proofs": [
                        {
                            "artifact_id": artifact_id(p),
                            "obligation_ref": p.obligation_ref,
                            "kernel_hash": p.backend.kernel_hash,
                        }
                        for p in lean_res.proofs
                    ],
                }
            except LeanNotInstalled as e:
                lean_escalation = {"skipped": True, "reason": str(e), "attested": 0, "proofs": []}
        else:
            lean_escalation = {"skipped": False, "attested": 0, "proofs": []}

    if json_out:
        entries = ledger.entries()
        payload: dict[str, object] = {
            "ok": all(v.status == "discharged" for v in checked_result.run.verdicts),
            "backend": backend,
            "run_ref": artifact_id(checked_result.run),
            "counts": counts,
            "verdicts": [
                {
                    "obligation_ref": v.obligation_ref,
                    "status": v.status,
                    "time_ms": v.time_ms,
                    "cached": v.obligation_ref in cached,
                }
                for v in checked_result.run.verdicts
            ],
            "counterexamples": [to_common_json(c) for c in checked_result.counterexamples],
            "diagnostics": [to_common_json(d) for d in checked_result.diagnostics],
            "proofs": [
                {
                    "artifact_id": artifact_id(p),
                    "obligation_ref": p.obligation_ref,
                    "backend": p.backend.name,
                    "format": p.payload.format,
                    "independent": p.checker.independent,
                    "kernel_hash": p.backend.kernel_hash,
                }
                for p in checked_result.proofs
            ],
            "ledger": {
                "entries": len(entries),
                "head": entries[-1].entry_hash if entries else None,
            },
        }
        if incremental_info is not None:
            payload["incremental"] = incremental_info
        if lean_escalation is not None:
            payload["lean_escalation"] = lean_escalation
        typer.echo(json.dumps(payload, sort_keys=True, indent=2))
        return

    table = Table(title=f"verdicts ({backend})")
    table.add_column("obligation")
    table.add_column("status")
    table.add_column("ms")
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
    summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
    decided = any(v.status in ("discharged", "refuted") for v in checked_result.run.verdicts)
    cls = "G1" if decided else "G0"
    extra = f"; {len(checked_result.proofs)} proof(s)" if checked_result.proofs else ""
    if lean_escalation is not None:
        extra += f"; lean_attested={lean_escalation['attested']}"
    typer.echo(f"run stored; ledger {cls} appended ({summary}{extra})")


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
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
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
    from ..adapters.lean.beq import BEQ_TARGET_KIND
    from ..adapters.lean.pool import PantographNotInstalled

    obligations = _load_obligations(targets, state)

    from ..check.lean import check_lean as run_lean_check
    from ..check.lean import record_lean

    try:
        result = run_lean_check(obligations, check_timeout_s=timeout_s, beq=beq, warm=warm)
    except LeanNotInstalled as e:
        if json_out:
            typer.echo(json.dumps({"ok": False, "skipped": True, "reason": str(e)}, sort_keys=True))
            raise typer.Exit(code=0) from None
        err.print(f"[yellow]skip[/yellow] Lean is not installed (pin: {PINNED_LEAN}): {e}")
        raise typer.Exit(code=0) from None
    except LeanVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e
    except PantographNotInstalled as e:
        if warm:
            if not json_out:
                err.print(f"[yellow]warm pool unavailable[/yellow] {e}; using plain compiles")
            result = run_lean_check(obligations, check_timeout_s=timeout_s, beq=beq, warm=False)
        else:  # pragma: no cover - only raised with warm=True
            raise

    store = ContentStore(_store_dir(state))
    record_lean(result, store, _load_ledger(state))

    assert result.run is not None
    if json_out:
        typer.echo(
            json.dumps(
                {
                    "ok": len(result.proofs) == len(obligations),
                    "skipped": False,
                    "run_ref": artifact_id(result.run),
                    "verdicts": [
                        {
                            "obligation_ref": v.obligation_ref,
                            "status": v.status,
                            "time_ms": v.time_ms,
                        }
                        for v in result.run.verdicts
                    ],
                    "proofs": [
                        {
                            "artifact_id": artifact_id(p),
                            "obligation_ref": p.obligation_ref,
                            "kernel_hash": p.backend.kernel_hash,
                        }
                        for p in result.proofs
                    ],
                    "diagnostics": [to_common_json(d) for d in result.diagnostics],
                },
                sort_keys=True,
                indent=2,
            )
        )
        return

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
    # Mirror record_lean's exact G0/G1/G2 emission rule: G2 requires BEq covering every proof.
    beq_checked_refs = {
        e.source_artifact
        for e in result.evidence
        if e.target_kind == BEQ_TARGET_KIND and e.soundness_discipline == "kernel-checked"
    }
    all_proofs_beq = bool(beq_checked_refs) and all(
        p.obligation_ref in beq_checked_refs for p in result.proofs
    )
    cls = "G0" if not attested else ("G2" if all_proofs_beq else "G1")
    typer.echo(
        f"run stored; ledger {cls} appended "
        f"({attested} kernel-attested; {len(beq_checked_refs)} kernel-checked BEq I9(s); "
        f"{summary})"
    )
    for proof in result.proofs:
        typer.echo(
            f"proof: {artifact_id(proof)}  (replay offline: uvil attest {artifact_id(proof)})"
        )


@app.command("attest")
def attest(
    target: str = typer.Argument(
        ...,
        help="A stored proof artifact id, or a .lean/.thy/.alethe file path to (re-)attest.",
    ),
    expect_hash: str | None = typer.Option(
        None, "--expect-hash", help="Verify the recomputed kernel hash against this value."
    ),
    problem: Path | None = typer.Option(
        None, "--problem", exists=True, readable=True, help="Problem .smt2 file (for .alethe)."
    ),
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
    state: Path = typer.Option(DEFAULT_STATE, help="State directory."),
) -> None:
    """Offline kernel attestation replay (Lean 4, Isabelle/HOL, or Carcara/Alethe)."""
    from ..adapters.isabelle.backend import IsabelleVersionMismatch
    from ..adapters.lean.backend import LeanVersionMismatch
    from ..adapters.smt.alethe import CarcaraVersionMismatch
    from ..check.attest import replay_proof

    try:
        outcome = replay_proof(
            target, state=_store_dir(state), expect_hash=expect_hash, problem_path=problem
        )
    except (LeanVersionMismatch, IsabelleVersionMismatch, CarcaraVersionMismatch) as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e
    except (KeyError, ValueError) as e:
        err.print(f"[red]error[/red] {e}")
        raise typer.Exit(code=1) from e

    if outcome.skipped:
        if json_out:
            typer.echo(
                json.dumps(
                    {
                        "skipped": True,
                        "passed": False,
                        "toolchain": outcome.toolchain_label,
                        "reason": outcome.skip_reason,
                    },
                    sort_keys=True,
                )
            )
        else:
            err.print(f"[yellow]skip[/yellow] {outcome.skip_reason}")
        raise typer.Exit(code=0)

    if json_out:
        typer.echo(
            json.dumps(
                {
                    "skipped": False,
                    "passed": outcome.passed,
                    "toolchain": outcome.toolchain_label,
                    "proof_format": outcome.proof_format,
                    "kernel_hash": outcome.computed_hash,
                    "recorded_hash": outcome.recorded_hash,
                    "expect_hash": outcome.expect_hash,
                    "checks": [{"name": n, "ok": ok} for n, ok in outcome.checks],
                },
                sort_keys=True,
                indent=2,
            )
        )
        if not outcome.passed:
            raise typer.Exit(code=1)
        return

    table = Table(title=f"attestation replay ({outcome.toolchain_label})")
    table.add_column("check")
    table.add_column("result")
    for name, ok in outcome.checks:
        table.add_row(name, "[green]ok[/green]" if ok else "[red]FAILED[/red]")
    table.add_row("kernel_hash", outcome.computed_hash)
    console.print(table)
    if not outcome.passed:
        if outcome.output:
            err.print(outcome.output)
        raise typer.Exit(code=1)
    typer.echo("attestation verified; the pinned kernel accepts this proof file offline")


@app.command("check-esbmc")
def check_esbmc_cmd(
    files: list[Path] = typer.Argument(
        ..., exists=True, readable=True, help="C harness files (.c)."
    ),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Per-harness budget."),
    multi_property: bool = typer.Option(
        False,
        "--multi-property",
        help=(
            "Get a verdict on every property (v8.5 has no --bug-finding; this is "
            "the documented multi-property mode)."
        ),
    ),
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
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
        if not obligations and not json_out:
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
        if json_out:
            typer.echo(json.dumps({"ok": False, "skipped": True, "reason": str(e)}, sort_keys=True))
            raise typer.Exit(code=0) from None
        err.print(f"[yellow]skip[/yellow] ESBMC is not installed (pin: {PINNED_ESBMC}): {e}")
        raise typer.Exit(code=0) from None
    except EsbmcVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e

    store = ContentStore(_store_dir(state))
    record_esbmc(result, store, _load_ledger(state))

    assert result.run is not None
    if json_out:
        typer.echo(
            json.dumps(
                {
                    "ok": True,
                    "skipped": False,
                    "run_ref": artifact_id(result.run),
                    "verdicts": [
                        {
                            "obligation_ref": v.obligation_ref,
                            "status": v.status,
                            "time_ms": v.time_ms,
                            "note": v.note,
                        }
                        for v in result.run.verdicts
                    ],
                    "counterexamples": [to_common_json(c) for c in result.counterexamples],
                    "diagnostics": [to_common_json(d) for d in result.diagnostics],
                },
                sort_keys=True,
                indent=2,
            )
        )
        return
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


@app.command("check-isabelle")
def check_isabelle_cmd(
    targets: list[str] = typer.Argument(..., help=_TARGET_HELP),
    timeout_s: float | None = typer.Option(None, "--timeout-s", help="Per-build budget."),
    json_out: bool = typer.Option(False, "--json", help="Print machine-readable JSON output only."),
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
        if json_out:
            typer.echo(json.dumps({"ok": False, "skipped": True, "reason": str(e)}, sort_keys=True))
            raise typer.Exit(code=0) from None
        err.print(f"[yellow]skip[/yellow] Isabelle is not installed (pin: {PINNED_ISABELLE}): {e}")
        raise typer.Exit(code=0) from None
    except IsabelleVersionMismatch as e:
        err.print(f"[red]version mismatch[/red] {e}")
        raise typer.Exit(code=1) from e

    store = ContentStore(_store_dir(state))
    record_isabelle(result, store, _load_ledger(state))

    assert result.run is not None
    if json_out:
        typer.echo(
            json.dumps(
                {
                    "ok": len(result.proofs) == len(obligations),
                    "skipped": False,
                    "run_ref": artifact_id(result.run),
                    "verdicts": [
                        {
                            "obligation_ref": v.obligation_ref,
                            "status": v.status,
                            "time_ms": v.time_ms,
                        }
                        for v in result.run.verdicts
                    ],
                    "proofs": [
                        {
                            "artifact_id": artifact_id(p),
                            "obligation_ref": p.obligation_ref,
                            "kernel_hash": p.backend.kernel_hash,
                        }
                        for p in result.proofs
                    ],
                    "diagnostics": [to_common_json(d) for d in result.diagnostics],
                },
                sort_keys=True,
                indent=2,
            )
        )
        return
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
