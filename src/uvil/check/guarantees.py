"""G3/G4 guarantee classification: offline, deterministic, ledger-derived.

The classifier re-derives the guarantee state of a UVIL workspace (CAS +
ledger) WITHOUT invoking any solver or kernel: it walks the ledger entries,
resolves artifact refs against the store, and applies the emission rules of
ADR 0011. The only repository contact is reading `lean/UVIL/Core.lean` bytes
for the D1 drift check (condition 4 below) - a hash comparison, never a
compile (the optional live D1 re-check lives behind the `slow` test marker).

Evidence-vs-guarantee framing (ADR 0010): G0-G4 are *evidence classes*; the
per-obligation G3 entry and the run-level G4 entry produced here record
kernel-anchored evidence chains, which is what makes them guarantee-class
claims. Only kernel-attested evidence reaches G2+.

G3 rule (per obligation O, ADR 0011) - O reaches G3 iff ALL of:
1. **G2 base**: a Lean I5 proof for O (kernel-attested, `backend.name
   ="lean4"` with a kernel hash) AND a BEq I9 for O with
   `soundness_discipline="kernel-checked"` (`adapters/lean/beq.py`);
2. **SMT boundary**: the SMT arm's verdict for O (a z3/cvc5 run verdict) is
   `discharged` AND O's roundtrip I9 (`adapters/smt/roundtrip.py`) has
   discipline `roundtrip-validated` (lossless z3 parse-back);
3. **Chain integrity**: every I9 recorded for O has discipline in
   {`kernel-checked`, `roundtrip-validated`} - any `lossy`/`unverified`/
   `shadow-validated` I9 caps O at G1 with the reason;
4. **D1 evidence live**: the ledger carries the D1 kernel-checked I9
   (`check/translator.py`, target kind `lean4-core-formalization`) and its
   recorded `kernel_hash` equals `translator_kernel_hash` over the CURRENT
   `Core.lean` bytes (recomputed at classification time - catches Core.lean
   drift without recompiling);
5. **Consistency**: O's z3 verdicts and Lean attestation agree - a
   z3-discharged-and-also-refuted contradiction (across runs) caps O at G1
   (the no-upgrade invariant of X1, applied at classification).

Failure of any condition is a *downgrade with a recorded reason*, never a
silent pass (R1).

G4 rule (run-level, scope S, ADR 0011) - scope S is CONSTRUCTIVE fragment
membership, decidable by pure code: `to_lean_theorem(O)` succeeds (Lean/omega
guard) AND `encode_assertions(O)` succeeds (no `OpaqueTermError`) AND O's
roundtrip I9 is `roundtrip-validated` (or manifest-restricted). The
guard is recorded, not argued - this IS the "completeness blind spot
explicitly narrowed". One G4 entry is emitted over the classified corpus iff:
- every `O in S` is decided (SMT verdict in {`discharged`, `refuted`});
- every *discharged* `O in S` reached G3 (requires Lean + BEq + D1 + clean chain);
- every *refuted* `O in S` carries an I6 witness (boundary I9 roundtrip
  validation is already a scope condition).
If any condition fails: no G4, and the blocker list is reported (fail loud;
`record_chain` withholds the entry - withholding is a result, not an error).

No artifact-type or schema changes (ADR 0001 freeze): classification results
live in these plain dataclasses (they do NOT subclass `Artifact`), in ledger
`Attestation.detail` strings, and in `Run.config` free-form dicts.

Canonical-ref note: `record()`/`record_lean()` store obligation copies whose
`status` field was updated post-check, which changes their content hash. All
per-obligation evidence (I5 `obligation_ref`, I9 `source_artifact`, run
verdicts) references the obligation AS IMPORTED (status `open`), so the
classifier normalizes every stored obligation copy to that canonical ref via
`artifact_id(copy-with-status-open)` - the sequent, which is all the encoder
guards read, is identical across copies.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from ..adapters.lean.backend import PINNED_LEAN
from ..adapters.lean.beq import BEQ_TARGET_KIND
from ..adapters.lean.encode import to_lean_theorem
from ..adapters.smt.encode import encode_assertions
from ..adapters.smt.roundtrip import TARGET_KIND as ROUNDTRIP_TARGET_KIND
from ..artifacts import (
    Counterexample,
    Obligation,
    Proof,
    Run,
    Translation,
    artifact_id,
    sha256_hex,
)
from ..ledger import Attestation, Ledger
from ..store import ContentStore
from .translator import CORE_TARGET_KIND, core_lean_path, translator_kernel_hash

CLASSIFIER_VERSION = "1"

#: I9 disciplines that keep an obligation's evidence chain intact (G3
#: condition 3); anything else caps the chain at G1.
CHAIN_DISCIPLINES = frozenset({"kernel-checked", "roundtrip-validated"})

#: Run tools whose verdicts are SMT-arm evidence (G3 condition 2). Lean runs
#: attest through I5 proofs, not through their verdicts; other tools (ESBMC
#: model-checking records) count as base G1 tool-verdict evidence only.
SMT_TOOLS = frozenset({"z3", "cvc5"})

#: Verdict precedence when one obligation was checked by several runs
#: (deterministic resolution; the discharged/refuted *contradiction* is
#: handled separately as a G3-condition-5 cap).
_STATUS_PRECEDENCE = ("discharged", "refuted", "timeout", "unknown", "open")

G3_DETAIL_PREFIX = "kernel-anchored G3 chain"
G4_DETAIL_PREFIX = "kernel-anchored G4 fragment-completeness"


@dataclass
class ObligationClassification:
    """Per-obligation classification result (plain data, NOT an artifact).

    `conditions` carries the five ADR 0011 G3 conditions as booleans (the
    certificate producer of `check/certificates.py` consumes them; ADR 0012
    - additive, no schema change)."""

    ref: str
    scope: bool
    cls: str
    reasons: list[str]
    evidence_refs: list[str]
    lean_attested: bool = False
    conditions: dict[str, bool] = field(default_factory=dict)
    smt_status: str | None = None


@dataclass
class ChainClassification:
    """Run-level classification over the whole state (ADR 0011)."""

    entries: list[ObligationClassification] = field(default_factory=list)
    scope_ids: list[str] = field(default_factory=list)
    decided: int = 0
    open_in_scope: list[str] = field(default_factory=list)
    g4_emitted: bool = False
    g4_blockers: list[str] = field(default_factory=list)
    run_refs: list[str] = field(default_factory=list)

    @property
    def counts(self) -> dict[str, int]:
        counts = {"G0": 0, "G1": 0, "G2": 0, "G3": 0}
        for entry in self.entries:
            counts[entry.cls] = counts.get(entry.cls, 0) + 1
        return counts

    @property
    def lean_attested(self) -> int:
        return sum(1 for e in self.entries if e.lean_attested)

    def chain_integrity_rate(self) -> float | None:
        """G3 / Lean-attested - the X10 chain-integrity metric; None when no
        obligation is Lean-attested (vacuous)."""
        denominator = self.lean_attested
        if not denominator:
            return None
        return self.counts["G3"] / denominator

    def detail(self) -> str:
        """Machine-checkable summary for the ledger attestation detail."""
        counts = self.counts
        complement = len(self.entries) - len(self.scope_ids)
        return (
            f"{G4_DETAIL_PREFIX}: scope |S|={len(self.scope_ids)} "
            f"decided-in-S={self.decided} G3={counts['G3']} "
            f"G2={counts['G2']} G1={counts['G1']} G0={counts['G0']} "
            f"blind-spot complement={complement}"
        )


@dataclass
class _Evidence:
    """Evidence buckets keyed by canonical obligation ref (see module docstring)."""

    obligations: dict[str, Obligation] = field(default_factory=dict)
    smt_statuses: dict[str, set[str]] = field(default_factory=dict)
    any_verdict: set[str] = field(default_factory=set)
    proofs: dict[str, list[tuple[str, Proof]]] = field(default_factory=dict)
    i9s: dict[str, list[tuple[str, Translation]]] = field(default_factory=dict)
    counterexamples: dict[str, list[str]] = field(default_factory=dict)
    d1_digests: set[str] = field(default_factory=set)
    run_refs: list[str] = field(default_factory=list)


def _canonical_ref(obl: Obligation) -> str:
    """The obligation ref all per-obligation evidence points at (the artifact
    id of the obligation as imported, status `open` - see module docstring)."""
    return artifact_id(obl.model_copy(update={"status": "open"}))


def _collect(store: ContentStore, ledger: Ledger) -> _Evidence:
    """Walk the ledger in seq order and bucket every resolvable artifact ref."""
    ev = _Evidence()
    for entry in ledger.entries():
        for ref in entry.artifact_refs:
            try:
                model = store.get_artifact(ref)
            except (KeyError, ValueError):
                continue  # a ref into another store; carries no evidence here
            if isinstance(model, Obligation):
                ev.obligations.setdefault(_canonical_ref(model), model)
            elif isinstance(model, Run):
                ev.run_refs.append(ref)
                for verdict in model.verdicts:
                    ev.any_verdict.add(verdict.obligation_ref)
                    if model.tool.name in SMT_TOOLS:
                        ev.smt_statuses.setdefault(verdict.obligation_ref, set()).add(
                            verdict.status
                        )
            elif isinstance(model, Proof):
                if (
                    entry.guarantee_class != "G0"
                    and (entry.attestation is None or entry.attestation.tool == "lean4")
                    and model.checker.independent
                    and model.backend.name == "lean4"
                    and model.backend.version == PINNED_LEAN
                    and model.backend.kernel_hash
                ):
                    ev.proofs.setdefault(model.obligation_ref, []).append((ref, model))
            elif isinstance(model, Translation):
                if model.target_kind == CORE_TARGET_KIND:
                    if (
                        entry.guarantee_class != "G0"
                        and model.soundness_discipline == "kernel-checked"
                        and entry.attestation is not None
                        and entry.attestation.tool == "lean4"
                        and entry.attestation.kernel_hash is not None
                    ):
                        ev.d1_digests.add(entry.attestation.kernel_hash)
                elif model.source_artifact.startswith("uvil:obligation@"):
                    ev.i9s.setdefault(model.source_artifact, []).append((ref, model))
            elif isinstance(model, Counterexample):
                ev.counterexamples.setdefault(model.obligation_ref, []).append(ref)
    return ev


def _smt_status(statuses: set[str]) -> str | None:
    for candidate in _STATUS_PRECEDENCE:
        if candidate in statuses:
            return candidate
    return None


def _encoders_accept(obl: Obligation) -> tuple[bool, str | None]:
    """Constructive fragment membership via the pure encoder guards: both the
    Lean/omega encoder and the SMT-LIB2 assertion encoder must accept the
    obligation. Never invokes a solver or kernel."""
    try:
        to_lean_theorem(obl)
        encode_assertions(obl)
    except ValueError as e:  # UnsupportedTermError / OpaqueTermError (both ValueError)
        return False, str(e)
    return True, None


def _classify_one(
    ref: str,
    ev: _Evidence,
    d1_live: bool,
    manifest_refs: frozenset[str] | None,
) -> ObligationClassification:
    """Apply the G3 rule to one obligation's evidence bucket (ADR 0011)."""
    reasons: list[str] = []
    evidence_refs: list[str] = [r for r, _ in ev.proofs.get(ref, [])]
    evidence_refs += [r for r, _ in ev.i9s.get(ref, [])]

    obl = ev.obligations.get(ref)
    if obl is None:
        return ObligationClassification(
            ref=ref,
            scope=False,
            cls="G0",
            reasons=["no obligation artifact resolvable for the evidence refs"],
            evidence_refs=evidence_refs,
            lean_attested=False,
        )

    i9s = ev.i9s.get(ref, [])
    statuses = ev.smt_statuses.get(ref, set())
    smt = _smt_status(statuses)
    proofs = ev.proofs.get(ref, [])
    lean_attested = bool(proofs)
    beq_ok = any(
        t.target_kind == BEQ_TARGET_KIND and t.soundness_discipline == "kernel-checked"
        for _, t in i9s
    )
    roundtrip_ok = any(
        t.target_kind == ROUNDTRIP_TARGET_KIND and t.soundness_discipline == "roundtrip-validated"
        for _, t in i9s
    )

    # --- constructive scope (pure encoder guards + SMT roundtrip evidence)
    # Note: scope membership must NOT require `beq_ok`, because BEq is only
    # run on Lean-attested proofs; requiring `beq_ok` would silently drop all
    # refuted or unproved obligations out of scope S (tautological G4, S6).
    in_scope = False
    scope_reason: str | None = None
    encoders_ok, guard_message = _encoders_accept(obl)
    if not encoders_ok:
        scope_reason = f"outside the constructive guard: {guard_message}"
    elif not roundtrip_ok:
        scope_reason = "constructive guard passes but SMT roundtrip evidence missing"
    elif manifest_refs is not None and ref not in manifest_refs:
        scope_reason = "outside the scope manifest"
    else:
        in_scope = True

    # --- base class: G0 (no evidence) / G1 (any recorded tool evidence)
    has_verdict = ref in ev.any_verdict
    if not (has_verdict or lean_attested or i9s):
        cls = "G0"
        reasons.append("no recorded evidence (no verdict, proof, or I9)")
    else:
        cls = "G1"
    capped = cls == "G0"

    # --- chain integrity (condition 3): a dirty I9 caps at G1
    dirty = [t for _, t in i9s if t.soundness_discipline not in CHAIN_DISCIPLINES]
    if dirty:
        capped = True
        reasons.append(
            f"I9 outside {sorted(CHAIN_DISCIPLINES)} caps the chain at G1 "
            f"(condition 3): {dirty[0].soundness_discipline}"
        )

    # --- consistency (condition 5): a discharged/refuted SMT contradiction
    if "discharged" in statuses and "refuted" in statuses:
        capped = True
        reasons.append("z3 verdicts contradict across runs (discharged AND refuted; condition 5)")

    # --- G2 base (condition 1): the upgrade never overrides a cap (R1)
    if lean_attested and beq_ok:
        if not capped:
            cls = "G2"
    elif lean_attested:
        reasons.append("no kernel-checked BEq I9 (condition 1)")
    elif cls != "G0":
        reasons.append("no kernel-attested Lean proof (condition 1)")

    # --- G3 (conditions 2 and 4)
    if cls == "G2":
        if smt != "discharged":
            reasons.append(f"SMT verdict is {smt!r}, not discharged (condition 2)")
        if not roundtrip_ok:
            reasons.append("no roundtrip-validated I9 (condition 2)")
        if not d1_live:
            reasons.append("D1 evidence missing or Core.lean drift detected (condition 4)")
        if not reasons:
            cls = "G3"

    if not in_scope and scope_reason is not None:
        reasons.append(scope_reason)

    conditions = {
        "has_evidence": has_verdict or lean_attested or bool(i9s),
        "g2_base": lean_attested and beq_ok,
        "beq_kernel_checked": beq_ok,
        "smt_boundary": smt == "discharged" and roundtrip_ok,
        "roundtrip_validated": roundtrip_ok,
        "has_witness": bool(ev.counterexamples.get(ref)),
        "chain_clean": not dirty and cls != "G0",
        "d1_live": d1_live,
        "consistent": not ("discharged" in statuses and "refuted" in statuses),
    }

    return ObligationClassification(
        ref=ref,
        scope=in_scope,
        cls=cls,
        reasons=reasons,
        evidence_refs=evidence_refs,
        lean_attested=lean_attested,
        conditions=conditions,
        smt_status=smt,
    )


def classify_state(
    store: ContentStore,
    ledger: Ledger,
    manifest_refs: set[str] | None = None,
    core_path: Path | None = None,
) -> ChainClassification:
    """Classify every obligation evidenced in the ledger (offline, deterministic).

    `manifest_refs` (optional) restricts the G4 scope to a pre-registered
    whitelist (e.g. `corpora/lean/expected.json` obligations, resolved to
    canonical artifact refs by the CLI) - classification itself always covers
    the whole ledger. `core_path` overrides the Core.lean location (tests).
    """
    defects = ledger.verify()
    if defects:
        raise ValueError("refusing to classify tampered/corrupted ledger: " + "; ".join(defects))
    ev = _collect(store, ledger)
    core_text = core_lean_path(core_path).read_text(encoding="utf-8")
    d1_live = translator_kernel_hash(core_text) in ev.d1_digests
    manifest = frozenset(manifest_refs) if manifest_refs is not None else None

    entries = [_classify_one(ref, ev, d1_live, manifest) for ref in sorted(ev.obligations)]
    scope_ids = [e.ref for e in entries if e.scope]

    blockers: list[str] = []
    open_in_scope: list[str] = []
    if not scope_ids:
        blockers.append("empty scope: no obligation passes the constructive guard")
    for entry in entries:
        if not entry.scope:
            continue
        statuses = ev.smt_statuses.get(entry.ref, set())
        smt = _smt_status(statuses)
        if smt not in ("discharged", "refuted"):
            open_in_scope.append(entry.ref)
            blockers.append(
                f"{entry.ref.rsplit(':', 1)[-1][:16]}: SMT verdict {smt!r} in scope (not decided)"
            )
        elif smt == "discharged" and entry.cls != "G3":
            blockers.append(
                f"{entry.ref.rsplit(':', 1)[-1][:16]}: discharged in scope but "
                f"classified {entry.cls} ({'; '.join(entry.reasons)})"
            )
        elif smt == "refuted" and not ev.counterexamples.get(entry.ref):
            blockers.append(
                f"{entry.ref.rsplit(':', 1)[-1][:16]}: refuted in scope without an I6 witness"
            )

    return ChainClassification(
        entries=entries,
        scope_ids=scope_ids,
        decided=len(scope_ids) - len(open_in_scope),
        open_in_scope=open_in_scope,
        g4_emitted=bool(scope_ids) and not blockers,
        g4_blockers=blockers,
        run_refs=sorted(set(ev.run_refs)),
    )


def _entry_key(guarantee_class: str, refs: list[str]) -> tuple[str, tuple[str, ...]]:
    return guarantee_class, tuple(sorted(refs))


def record_chain(
    classification: ChainClassification,
    store: ContentStore,
    ledger: Ledger,
    state: Path | None = None,
) -> list[str]:
    """Append the earned ledger entries: one G3 per classified obligation and,
    when the G4 bar is met, the single run-level G4 entry (ADR 0011).

    Refuses to append any class above the earned one (R1 - G3 entries only for
    G3 classifications, the G4 entry only when `g4_emitted`). Idempotent: an
    entry with the same (class, refs) is skipped, so re-running
    `guarantees --emit` over an emitted state does not duplicate entries.
    When `state` is given, a machine-readable summary is written to
    `guarantees-summary.json` beside the ledger (state file, not an artifact).

    Returns the entry hashes appended by this call (empty = nothing new).
    """
    existing = {_entry_key(e.guarantee_class, e.artifact_refs) for e in ledger.entries()}
    appended: list[str] = []

    for entry in classification.entries:
        if entry.cls != "G3":  # R1: never record above the earned class
            continue
        refs = [entry.ref, *entry.evidence_refs]
        key = _entry_key("G3", refs)
        if key in existing:
            continue
        kernel_hashes = sorted(
            m.backend.kernel_hash
            for _, m in _iter_proof_refs(store, entry)
            if m.backend.kernel_hash
        )
        combined = None
        if kernel_hashes:
            combined = sha256_hex("\n".join(kernel_hashes).encode("utf-8"))
        e = ledger.append(
            refs,
            guarantee_class="G3",
            attestation=Attestation(
                tool="lean4",
                version=PINNED_LEAN,
                kernel_hash=combined,
                detail=(
                    f"{G3_DETAIL_PREFIX}: Lean kernel attestation + kernel-checked BEq I9 "
                    "+ roundtrip-validated SMT boundary + live D1 evidence (ADR 0011); "
                    f"{len(entry.evidence_refs)} evidence artifact(s)"
                ),
            ),
        )
        existing.add(key)
        appended.append(e.entry_hash)

    if classification.g4_emitted:
        refs = classification.run_refs or classification.scope_ids
        key = _entry_key("G4", refs)
        if key not in existing and refs:
            e = ledger.append(
                refs,
                guarantee_class="G4",
                attestation=Attestation(
                    tool="uvil-guarantees",
                    version=CLASSIFIER_VERSION,
                    detail=classification.detail(),
                ),
            )
            appended.append(e.entry_hash)

    if state is not None:
        summary = {
            "counts": classification.counts,
            "scope": len(classification.scope_ids),
            "decided": classification.decided,
            "g4_emitted": classification.g4_emitted,
            "g4_blockers": classification.g4_blockers,
            "open_in_scope": classification.open_in_scope,
        }
        path = Path(state) / "guarantees-summary.json"
        path.write_text(json.dumps(summary, sort_keys=True, indent=2), encoding="utf-8")

    return appended


def _iter_proof_refs(
    store: ContentStore, entry: ObligationClassification
) -> Iterator[tuple[str, Proof]]:
    """Resolve the I5 proofs among an obligation's evidence refs."""
    for ref in entry.evidence_refs:
        try:
            model = store.get_artifact(ref)
        except (KeyError, ValueError):
            continue
        if isinstance(model, Proof):
            yield ref, model
