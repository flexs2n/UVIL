"""Check dispatch, I8 run construction, and G1 ledger recording."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from ..adapters.smt.alethe import (
    CarcaraChecker,
    CarcaraNotInstalled,
    build_alethe_proof_artifact,
)
from ..adapters.smt.backends import SmtBackend, verdict_status
from ..adapters.smt.cex import build_counterexample
from ..adapters.smt.encode import OpaqueTermError, encode_assertions, encode_script
from ..adapters.smt.roundtrip import roundtrip_validate
from ..adapters.smt.session import is_raw_smt2_obligation, resolve_raw_smt2_script
from ..adapters.smt.z3_proof import build_z3_proof_artifact
from ..artifacts import (
    Counterexample,
    Diagnostic,
    Obligation,
    Proof,
    Run,
    Translation,
    Verdict,
    artifact_id,
    sha256_hex,
    validate_artifact_registries,
)
from ..artifacts.run import ToolDescriptor
from ..artifacts.translation import Residuals
from ..ledger import Attestation, Ledger, LedgerEntry
from ..store import ContentStore

logger = logging.getLogger(__name__)

__all__ = [
    "CheckResult",
    "Discipline",
    "SmtBackend",
    "check",
    "record",
    "store_obligations_in_cas",
]

_G1_DETAIL = "solver-verdict G1: no certificates attached (Alethe/LFSC upgrade path M5+)"
_G0_DETAIL = "solver run G0: no obligation decided (open/timeout only)"

Discipline = str  # "none" | "roundtrip" (validated at runtime, fail-loud)


@dataclass
class CheckResult:
    obligations: list[Obligation] = field(default_factory=list)
    source_obligations: list[Obligation] = field(default_factory=list)
    proofs: list[Proof] = field(default_factory=list)
    counterexamples: list[Counterexample] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    translations: list[Translation] = field(default_factory=list)
    run: Run | None = None


def store_obligations_in_cas(
    source_obligations: list[Obligation],
    obligations: list[Obligation],
    store: ContentStore,
    refs: list[str],
) -> None:
    """Store both as-imported and post-check obligations in CAS without duplicates.

    Ensures verdict/proof/counterexample/diagnostic `obligation_ref` hashes
    (which point to the as-imported obligation) always resolve in the CAS.
    """
    seen = set(refs)
    for obl in (*source_obligations, *obligations):
        aid = store.put_artifact(obl)
        if aid not in seen:
            seen.add(aid)
            refs.append(aid)


def _record_proof_for_verdict(
    obl: Obligation,
    *,
    backend: str,
    solver_version: str,
    problem_smt2: str,
    proof_text: str,
    carcara: CarcaraChecker | None,
) -> tuple[Proof | None, Diagnostic | None]:
    if backend == "cvc5":
        return build_alethe_proof_artifact(
            obl,
            solver_version=solver_version,
            problem_smt2=problem_smt2,
            alethe_proof=proof_text,
            carcara=carcara,
        )
    return build_z3_proof_artifact(
        obl,
        solver_version=solver_version,
        problem_smt2=problem_smt2,
        proof_sexpr=proof_text,
    )


def check(
    obligations: list[Obligation],
    backend: str = "z3",
    timeout_ms: int | None = None,
    discipline: Discipline = "none",
    *,
    store: ContentStore | None = None,
    raw_scripts: Mapping[str, str] | None = None,
    produce_proofs: bool = False,
) -> CheckResult:
    """Dispatch obligations to an SMT backend; collect verdicts, I5/I6/I7/I8.

    `discipline="roundtrip"` additionally runs the D2 round-trip validation on
    every obligation before solving: the resulting I9 `Translation` is recorded
    as evidence (non-gating by design - divergences never block the check).
    `produce_proofs=True` requests solver proof objects on `unsat` runs
    (Alethe + Carcara verification for cvc5; structural audit for Z3).
    """
    if discipline not in ("none", "roundtrip"):
        raise ValueError(f"unknown discipline: {discipline!r} (expected 'none' or 'roundtrip')")
    if not obligations:
        raise ValueError("check() requires at least one obligation")
    for obl in obligations:
        validate_artifact_registries(obl)
    engine = SmtBackend(backend)
    carcara: CarcaraChecker | None = None
    if produce_proofs and backend == "cvc5":
        try:
            carcara = CarcaraChecker()
        except CarcaraNotInstalled:
            carcara = None

    result = CheckResult(source_obligations=list(obligations))
    verdicts: list[Verdict] = []

    for obl in obligations:
        raw_script: str | None = None
        if is_raw_smt2_obligation(obl):
            raw_script = resolve_raw_smt2_script(obl, store=store, raw_scripts=raw_scripts)

        if discipline == "roundtrip":
            if raw_script is not None:
                result.translations.append(
                    Translation(
                        source_artifact=artifact_id(obl),
                        target_artifact=f"smt-lib2-raw:{obl.sequent.goal.args[1]}",
                        source_kind="obligation",
                        target_kind="smt-lib2-assertions",
                        soundness_discipline="lossy",
                        residuals=Residuals(
                            dropped_fragments=[
                                "raw SMT-LIB2 passthrough bypasses core-AST roundtrip"
                            ]
                        ),
                        notes="raw SMT-LIB2 passthrough (non-core theories)",
                    )
                )
            else:
                try:
                    result.translations.append(roundtrip_validate(obl).translation)
                except (OpaqueTermError, ValueError) as e:
                    # Fail loud as evidence: record a lossy I9 and keep checking.
                    result.translations.append(
                        Translation(
                            source_artifact=artifact_id(obl),
                            target_artifact=(
                                f"roundtrip-error:{sha256_hex(str(e).encode('utf-8'))}"
                            ),
                            source_kind="obligation",
                            target_kind="smt-lib2-assertions",
                            soundness_discipline="lossy",
                            residuals=Residuals(dropped_fragments=[str(e)]),
                            notes="round-trip validation could not run",
                        )
                    )
        budget = timeout_ms or obl.cost_budget.solver_ms
        try:
            verdict = engine.run(obl, budget, raw_script=raw_script, produce_proof=produce_proofs)
            diagnostic = None
        except (OpaqueTermError, ValueError) as e:
            verdict = None
            native = getattr(e, "native_message", None) or str(e)
            diagnostic = Diagnostic(
                obligation_ref=artifact_id(obl),
                kind="parse",
                native_message=native,
            )

        if verdict is not None:
            status = verdict_status(verdict)
            verdicts.append(
                Verdict(obligation_ref=artifact_id(obl), status=status, time_ms=verdict.time_ms)
            )
            result.obligations.append(obl.model_copy(update={"status": status}))
            if verdict.status == "unsat" and produce_proofs and verdict.proof is not None:
                problem_smt2 = (
                    raw_script
                    if raw_script is not None
                    else (encode_script(obl) if backend == "cvc5" else encode_assertions(obl))
                )
                proof_art, proof_diag = _record_proof_for_verdict(
                    obl,
                    backend=backend,
                    solver_version=verdict.solver_version,
                    problem_smt2=problem_smt2,
                    proof_text=verdict.proof,
                    carcara=carcara,
                )
                if proof_art is not None:
                    result.proofs.append(proof_art)
                if proof_diag is not None:
                    result.diagnostics.append(proof_diag)
            if verdict.status == "sat" and verdict.model is not None:
                result.counterexamples.append(build_counterexample(obl, verdict.model))
                # A refutation is a first-class failure: emit an I7 `unproved`
                # alongside the I6 witness. Deterministic text - no solver
                # timing or session ids inside the message.
                result.diagnostics.append(
                    Diagnostic(
                        obligation_ref=artifact_id(obl),
                        kind="unproved",
                        native_message=(
                            f"obligation refuted: backend {backend} satisfied the "
                            "negated goal; a counterexample valuation (I6) "
                            "accompanies this diagnostic"
                        ),
                    )
                )
            if verdict.status in ("unknown", "timeout"):
                result.diagnostics.append(
                    Diagnostic(
                        obligation_ref=artifact_id(obl),
                        kind="unknown" if verdict.status == "unknown" else "timeout",
                        native_message=(
                            f"backend {backend} returned {verdict.status} within budget {budget}ms"
                        ),
                    )
                )
        else:
            # The obligation could not be checked at all: it stays open, with the
            # failure attached as an I7 (fail-loud, never silently skipped).
            assert diagnostic is not None
            verdicts.append(Verdict(obligation_ref=artifact_id(obl), status="open"))
            result.obligations.append(obl)
            result.diagnostics.append(diagnostic)

    config: dict[str, object] = {
        "backend": backend,
        "timeout_ms": timeout_ms,
        "discipline": discipline,
    }
    if produce_proofs:
        config["proofs"] = True
    result.run = Run(
        tool=ToolDescriptor(name=backend, version=engine.version, flags=[]),
        config=config,
        verdicts=verdicts,
    )
    logger.debug(
        "smt check completed backend=%s obligations=%d",
        backend,
        len(obligations),
    )
    return result


def _record_with_entry(
    result: CheckResult, store: ContentStore, ledger: Ledger
) -> tuple[list[str], LedgerEntry]:
    """Store produced artifacts in the CAS; append the ledger entry and return both."""
    if result.run is None:
        raise ValueError("record() requires a CheckResult with a run")
    run_aid = store.put_artifact(result.run)
    refs = [run_aid]
    store_obligations_in_cas(result.source_obligations, result.obligations, store, refs)
    for proof in result.proofs:
        refs.append(store.put_artifact(proof))
    for cex in result.counterexamples:
        refs.append(store.put_artifact(cex))
    for diag in result.diagnostics:
        refs.append(store.put_artifact(diag.model_copy(update={"run_ref": run_aid})))
    for translation in result.translations:
        if translation is not None:
            refs.append(store.put_artifact(translation))
    decided = any(v.status in ("discharged", "refuted") for v in result.run.verdicts)
    independent_hashes = sorted(
        p.backend.kernel_hash
        for p in result.proofs
        if p.checker.independent and p.backend.kernel_hash
    )
    if decided:
        att_tool = result.run.tool.name
        att_hash: str | None = None
        att_detail = _G1_DETAIL
        if independent_hashes and result.run.tool.name == "cvc5":
            att_tool = "cvc5+carcara"
            att_hash = sha256_hex("\n".join(independent_hashes).encode("utf-8"))
            att_detail = (
                f"solver-verdict G1 + Carcara-checked Alethe proof(s) "
                f"({len(independent_hashes)} verified)"
            )
        entry = ledger.append(
            refs,
            guarantee_class="G1",
            attestation=Attestation(
                tool=att_tool,
                version=result.run.tool.version,
                kernel_hash=att_hash,
                detail=att_detail,
            ),
        )
    else:
        entry = ledger.append(
            refs,
            guarantee_class="G0",
            attestation=Attestation(
                tool=result.run.tool.name,
                version=result.run.tool.version,
                kernel_hash=None,
                detail=_G0_DETAIL,
            ),
        )
    return refs, entry


def record(result: CheckResult, store: ContentStore, ledger: Ledger) -> list[str]:
    """Store produced artifacts in the CAS; append a solver-verdict G1 entry."""
    refs, _entry = _record_with_entry(result, store, ledger)
    return refs
