"""Lean check dispatch: I4 obligations -> I5 kernel-attested proofs + I8 run.

The code path to I4 `discharged` via Lean is EXCLUSIVELY a kernel-attested
proof (exit-0 compile of the standalone theorem file under the pinned
toolchain) - R1 in practice:
- failed/timeout proof search  -> obligation stays `open` + I7
  (`unproved`/`timeout`); never `refuted` (a failed proof search produces no
  counterexample) and never `discharged`;
- encoding failure (term outside the omega subset) -> I7 `semantic-mismatch`
  with the verbatim SMT sexpr; obligation stays open;
- every attested obligation carries an I5 `Proof` whose `BackendDescriptor.
  kernel_hash` is sha256 over the exact standalone proof-file bytes + the
  toolchain id - replayable offline with the pinned toolchain alone.

`record_lean` CAS-stores the artifacts and appends the guarantee-class entry:
G1 (kernel attestation) when at least one proof was attested, G0 (processed,
no guarantee) otherwise - a run with zero attested proofs must not fabricate
a kernel guarantee. When the run carries kernel-attested statement-faithfulness
evidence (BEq biconditional I9s from `check_lean(..., beq=True)`), the entry
upgrades to G2 - the obligation is not only kernel-proved, its recorded Lean
statement is proven faithful to the obligation sequent.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..adapters.lean.backend import (
    LEAN_BATCH_SIZE,
    PINNED_LEAN,
    TOOLCHAIN_ID,
    LeanBackend,
    LeanVerdict,
    lean_status,
)
from ..adapters.lean.beq import BEQ_TARGET_KIND, statement_equivalence
from ..adapters.lean.encode import UnsupportedTermError, to_lean_theorem
from ..adapters.lean.pool import LeanSessionPool
from ..artifacts import (
    Diagnostic,
    Obligation,
    Proof,
    Run,
    Verdict,
    artifact_id,
    sha256_hex,
    validate_artifact_registries,
)
from ..artifacts.proof import BackendDescriptor, Checker, ProofPayload
from ..artifacts.run import KernelAttestation, ToolDescriptor
from ..artifacts.translation import Translation
from ..ledger import Attestation, Ledger
from ..store import ContentStore
from .core import store_obligations_in_cas

CHECKER_ENTRY = "uvil-check lean4"


@dataclass
class LeanCheckResult:
    obligations: list[Obligation] = field(default_factory=list)
    source_obligations: list[Obligation] = field(default_factory=list)
    proofs: list[Proof] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    evidence: list[Translation] = field(default_factory=list)
    run: Run | None = None


def check_lean(
    obligations: list[Obligation],
    check_timeout_s: float | None = None,
    beq: bool = False,
    warm: bool = False,
) -> LeanCheckResult:
    """Encode obligations as Lean theorems and attest them with the pinned
    kernel. Raises `LeanNotInstalled` when elan is absent (skip-if-absent).

    `beq=True` additionally runs the BEq statement-equivalence probe (R4) on
    every attested obligation: a kernel-accepted biconditional proves the
    recorded Lean statement faithful to the obligation sequent and is stored
    as evidence (the G1 -> G2 upgrade path).

    `warm=True` checks through persistent Pantograph REPL sessions
    (`LeanSessionPool`) instead of batched standalone compiles; raises
    `PantographNotInstalled` when `UVIL_PANTOGRAPH` is unset. Verdict
    semantics are identical on both paths."""
    if not obligations:
        raise ValueError("check_lean() requires at least one obligation")
    for obl in obligations:
        validate_artifact_registries(obl)
    backend = LeanBackend(check_timeout_s=check_timeout_s)

    result = LeanCheckResult(source_obligations=list(obligations))
    verdicts: list[Verdict] = []
    kernel_hashes: list[str] = []

    # encoded[i] stays None exactly when obligation i is outside the Lean/omega
    # subset - the list stays aligned with `obligations` by position (an
    # encode-error-compressed list misindexes every obligation after the first
    # failure; live-corpus discovery, 2026-09-11)
    encoded: list[str | None] = [None] * len(obligations)
    encode_errors: dict[int, UnsupportedTermError] = {}
    for i, obl in enumerate(obligations):
        try:
            encoded[i] = to_lean_theorem(obl)
        except UnsupportedTermError as e:
            encode_errors[i] = e

    # batch + compile (only obligations that encoded); warm path swaps the
    # transport (persistent REPL sessions) but not the verdict semantics
    checkable = [i for i in range(len(obligations)) if i not in encode_errors]
    verdict_map: dict[int, LeanVerdict] = {}
    if checkable:
        to_check = [t for i in checkable if (t := encoded[i]) is not None]
        if warm:
            pool = LeanSessionPool()
            try:
                raw = [pool.submit(theorem, timeout_s=check_timeout_s) for theorem in to_check]
            finally:
                pool.close()
        else:
            raw = backend.check_batch(to_check)
        verdict_map = dict(zip(checkable, raw, strict=True))

    # assemble strictly in input order (the run's verdict list is the
    # machine-readable record; ordering must be deterministic)
    for i, obl in enumerate(obligations):
        error = encode_errors.get(i)
        if error is not None:
            verdicts.append(Verdict(obligation_ref=artifact_id(obl), status="open"))
            result.obligations.append(obl)
            result.diagnostics.append(
                Diagnostic(
                    obligation_ref=artifact_id(obl),
                    kind="semantic-mismatch",
                    native_message=(
                        f"term outside the Lean/omega subset; obligation left open "
                        f"(fail-loud R3): {error.native_message}"
                    ),
                )
            )
            # Measured downgrade (parity with check_isabelle): record an honest
            # lossy I9 translation alongside the I7 diagnostic.
            from ..adapters.lean.encode import TARGET_KIND
            from ..artifacts.translation import Residuals

            result.evidence.append(
                Translation(
                    source_artifact=artifact_id(obl),
                    target_artifact=f"downgrade-error:{sha256_hex(str(error).encode('utf-8'))}",
                    source_kind="obligation",
                    target_kind=TARGET_KIND,
                    soundness_discipline="lossy",
                    residuals=Residuals(dropped_fragments=[error.native_message]),
                    notes="obligation outside the Lean/omega subset (downgrade rate metric)",
                )
            )
            continue

        theorem = encoded[i]
        assert theorem is not None  # i is not in encode_errors
        lean_verdict = verdict_map[i]
        status = lean_status(lean_verdict)
        verdicts.append(
            Verdict(
                obligation_ref=artifact_id(obl),
                status=status,
                time_ms=lean_verdict.time_ms,
            )
        )
        result.obligations.append(obl.model_copy(update={"status": status}))
        if lean_verdict.status == "attested":
            proof = Proof(
                obligation_ref=artifact_id(obl),
                backend=BackendDescriptor(
                    name="lean4",
                    version=PINNED_LEAN,
                    kernel_hash=lean_verdict.file_digest,
                ),
                payload=ProofPayload(format="lean-proof-term", inline=theorem),
                checker=Checker(entry=CHECKER_ENTRY, independent=True, version=PINNED_LEAN),
            )
            result.proofs.append(proof)
            kernel_hashes.append(lean_verdict.file_digest)
        elif lean_verdict.status == "failed":
            result.diagnostics.append(
                Diagnostic(
                    obligation_ref=artifact_id(obl),
                    kind="unproved",
                    native_message=(
                        "the pinned Lean kernel rejected the generated theorem "
                        "(obligation left open; a failed proof search is never a "
                        f"refutation):\n{lean_verdict.native_output}"
                    ),
                )
            )
        else:
            result.diagnostics.append(
                Diagnostic(
                    obligation_ref=artifact_id(obl),
                    kind="timeout",
                    native_message=(
                        "lean compile exceeded the time budget; obligation left "
                        "open (never discharged, never refuted)"
                    ),
                )
            )

    if beq and result.proofs:
        # BEq statement-equivalence probe (R4) on every attested obligation:
        # the recorded claim (the statement inside the I5 payload) must be
        # kernel-equivalent to the obligation sequent. Generated statements
        # pass by construction; the identical guard later covers hand-written
        # or LLM-translated statements.
        by_ref = {artifact_id(o): o for o in obligations}
        for proof in result.proofs:
            obl = by_ref[proof.obligation_ref]
            assert proof.payload.inline is not None
            result.evidence.append(
                statement_equivalence(obl, _statement_of(proof.payload.inline), backend=backend)
            )

    kernel_attestations = [
        KernelAttestation(backend="lean4", kernel_hash=h, checked=True) for h in kernel_hashes
    ]
    counts = {"attested": len(result.proofs)}
    for v in verdicts:
        counts[v.status] = counts.get(v.status, 0) + 1
    result.run = Run(
        tool=ToolDescriptor(name="lean4", version=PINNED_LEAN, flags=[]),
        config={
            "toolchain": TOOLCHAIN_ID,
            "check_timeout_s": check_timeout_s,
            "batch_size": LEAN_BATCH_SIZE,
            "warm": warm,
        },
        verdicts=verdicts,
        resource_stats={
            "obligations": len(verdicts),
            **{f"status_{k}": v for k, v in sorted(counts.items())},
        },
        kernel_attestations=kernel_attestations,
    )
    return result


def _statement_of(inline: str) -> str:
    """Extract the statement part of a generated theorem text
    (`theorem NAME : STATEMENT := by omega`)."""
    body = inline.split(" : ", 1)[1]
    return body.rsplit(" := by", 1)[0].strip()


def record_lean(result: LeanCheckResult, store: ContentStore, ledger: Ledger) -> list[str]:
    """Store produced artifacts in the CAS; append the guarantee-class entry.

    G2 (kernel attestation + statement-faithfulness evidence) when the run
    carries kernel-checked BEq I9s covering its proofs; G1 (kernel
    attestation) when proofs exist without that evidence; G0 when the run
    produced no proof (a run with zero attested proofs must not fabricate a
    kernel guarantee - R1).
    """
    if result.run is None:
        raise ValueError("record_lean() requires a LeanCheckResult with a run")
    run_aid = store.put_artifact(result.run)
    refs = [run_aid]
    store_obligations_in_cas(result.source_obligations, result.obligations, store, refs)
    for proof in result.proofs:
        refs.append(store.put_artifact(proof))
    for diag in result.diagnostics:
        refs.append(store.put_artifact(diag.model_copy(update={"run_ref": run_aid})))
    for evidence in result.evidence:
        refs.append(store.put_artifact(evidence))

    if not result.proofs:
        ledger.append(
            refs,
            guarantee_class="G0",
            attestation=Attestation(
                tool="lean4",
                version=PINNED_LEAN,
                detail="no Lean proofs attested; run recorded without guarantee (R1)",
            ),
        )
        return refs

    # the run-level attestation commits to every per-obligation kernel hash
    combined = sha256_hex(
        "\n".join(sorted(p.backend.kernel_hash or "" for p in result.proofs)).encode("utf-8")
    )
    beq_checked_refs = {
        e.source_artifact
        for e in result.evidence
        if e.target_kind == BEQ_TARGET_KIND and e.soundness_discipline == "kernel-checked"
    }
    all_proofs_beq = all(p.obligation_ref in beq_checked_refs for p in result.proofs)
    if beq_checked_refs and all_proofs_beq:
        ledger.append(
            refs,
            guarantee_class="G2",
            attestation=Attestation(
                tool="lean4",
                version=PINNED_LEAN,
                kernel_hash=combined,
                detail=(
                    f"kernel-attested G2: {len(result.proofs)} proof(s) accepted by "
                    f"the pinned Lean kernel ({TOOLCHAIN_ID}) AND {len(beq_checked_refs)} "
                    "kernel-checked statement-equivalence I9(s) (BEq) covering every proof - "
                    "the recorded Lean statements are proven faithful to the obligation sequents"
                ),
            ),
        )
    else:
        ledger.append(
            refs,
            guarantee_class="G1",
            attestation=Attestation(
                tool="lean4",
                version=PINNED_LEAN,
                kernel_hash=combined,
                detail=(
                    f"kernel-attested G1: {len(result.proofs)} proof(s) accepted by the "
                    f"pinned Lean kernel ({TOOLCHAIN_ID}); offline-replayable from the "
                    "stored I5 payloads"
                ),
            ),
        )
    return refs
