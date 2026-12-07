"""G3/G4 guarantee classifier tests (ADR 0011).

- offline units over synthetic CAS states (no tools): the G0/G1/G2 ladder,
  the five G3 conditions and their downgrades, the G4 scope/bar rules,
  determinism, and record_chain idempotency (R1: nothing above the earned
  class is ever appended);
- CLI: `guarantees --emit` appends earned entries and `ledger verify` stays
  clean; a blocked G4 exits 1 (fail loud, X3 precedent); --json and
  --scope-manifest resolution;
- live-Lean (skipif no elan): the end-to-end single-obligation chain
  `import -> check(roundtrip) -> check_lean(beq=True) -> record-translator ->
  classify -> G3` mirroring test_lean_slice's G1/G2 round-trip.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.fixtures import make_obligation
from uvil.adapters.boogie.lower import import_module
from uvil.adapters.lean.backend import LeanBackend, LeanNotInstalled
from uvil.artifacts import Counterexample, Obligation, Proof, Run, Translation, artifact_id
from uvil.artifacts.proof import BackendDescriptor, Checker, ProofPayload
from uvil.artifacts.run import ToolDescriptor, Verdict
from uvil.artifacts.terms import Term, const
from uvil.artifacts.translation import Residuals
from uvil.check.core import check, record
from uvil.check.guarantees import classify_state, record_chain
from uvil.check.lean import check_lean, record_lean
from uvil.check.translator import (
    CORE_TARGET_KIND,
    core_lean_path,
    translator_evidence,
    translator_kernel_hash,
)
from uvil.cli import app
from uvil.ledger import Attestation, Ledger
from uvil.store import ContentStore

runner = CliRunner()

Z3_VERSION = "5.1.0"
LEAN_VERSION = "4.33.1"

PROVABLE_SRC = """
procedure p(x: int)
  requires x >= 0
{
  assert x + 0 == x;
}
"""

REFUTED_SRC = """
procedure r(x: int)
{
  assert x + x == 3 * x;
}
"""


def _obl() -> Obligation:
    return make_obligation()


def _obl2() -> Obligation:
    """A distinct (but still in-slice) obligation for multi-obligation states."""
    obl = _obl()
    goal = obl.sequent.goal
    flipped = Term(op="ge", args=[goal.args[0], goal.args[1]])
    return obl.model_copy(update={"sequent": obl.sequent.model_copy(update={"goal": flipped})})


def _i9(obl: Obligation, target_kind: str, discipline: str) -> Translation:
    clean = discipline in ("kernel-checked", "roundtrip-validated")
    return Translation(
        source_artifact=artifact_id(obl),
        target_artifact=f"{target_kind}:{artifact_id(obl).rsplit(':', 1)[-1]}",
        source_kind="obligation",
        target_kind=target_kind,
        soundness_discipline=discipline,
        residuals=Residuals(dropped_fragments=[] if clean else ["divergent fragment"]),
    )


def _record_all(
    store: ContentStore,
    ledger: Ledger,
    models: list,
    guarantee_class: str = "G1",
    tool: str = "z3",
    kernel_hash: str | None = None,
) -> list[str]:
    refs = [store.put_artifact(m) for m in models]
    attestation = Attestation(tool=tool, kernel_hash=kernel_hash) if kernel_hash else None
    ledger.append(refs, guarantee_class=guarantee_class, attestation=attestation)
    return refs


def _smt_arm(
    store: ContentStore,
    ledger: Ledger,
    obl: Obligation,
    status: str = "discharged",
    roundtrip_discipline: str | None = "roundtrip-validated",
) -> None:
    run = Run(
        tool=ToolDescriptor(name="z3", version=Z3_VERSION, flags=[]),
        config={"backend": "z3"},
        verdicts=[Verdict(obligation_ref=artifact_id(obl), status=status)],
    )
    models: list = [run, obl.model_copy(update={"status": status})]
    if roundtrip_discipline is not None:
        models.append(_i9(obl, "smt-lib2-assertions", roundtrip_discipline))
    _record_all(store, ledger, models, guarantee_class="G1", tool="z3")


def _lean_arm(
    store: ContentStore,
    ledger: Ledger,
    obl: Obligation,
    beq_discipline: str | None = "kernel-checked",
    with_proof: bool = True,
) -> None:
    models: list = []
    if with_proof:
        models.append(
            Proof(
                obligation_ref=artifact_id(obl),
                backend=BackendDescriptor(
                    name="lean4", version=LEAN_VERSION, kernel_hash="sha256:" + "ab" * 32
                ),
                payload=ProofPayload(
                    format="lean-proof-term", inline="theorem t : True := trivial"
                ),
                checker=Checker(entry="uvil-check lean4", independent=True, version=LEAN_VERSION),
            )
        )
    if beq_discipline is not None:
        models.append(_i9(obl, "lean4-statement", beq_discipline))
    cls = "G2" if with_proof and beq_discipline == "kernel-checked" else "G1"
    # record_lean stores the obligation copies alongside run/proofs/evidence
    _record_all(store, ledger, [obl, *models], guarantee_class=cls, tool="lean4")


def _d1_arm(store: ContentStore, ledger: Ledger, core_text: str) -> None:
    digest = translator_kernel_hash(core_text)
    translation = Translation(
        source_artifact="uvil:core-term-ast@1:lia",
        target_artifact=f"lean:UVIL/Core.lean:{digest}",
        source_kind="obligation-term-ast",
        target_kind=CORE_TARGET_KIND,
        soundness_discipline="kernel-checked",
    )
    _record_all(
        store, ledger, [translation], guarantee_class="G1", tool="lean4", kernel_hash=digest
    )


def _full_chain(store: ContentStore, ledger: Ledger, obl: Obligation, core_text: str) -> None:
    _smt_arm(store, ledger, obl)
    _lean_arm(store, ledger, obl)
    _d1_arm(store, ledger, core_text)


def _classification_of(store: ContentStore, ledger: Ledger, **kwargs):
    return classify_state(store, ledger, **kwargs)


# --- offline: the G0/G1/G2 ladder ---------------------------------------------------


def test_unknown_obligation_is_g0(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    ref = store.put_artifact(obl)
    ledger.append([ref], guarantee_class="G0")  # manual entry, no evidence
    classification = _classification_of(store, ledger)
    (entry,) = classification.entries
    assert entry.cls == "G0"
    assert entry.ref == artifact_id(obl)
    assert not entry.scope


def test_solver_only_run_is_g1(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl, roundtrip_discipline=None)
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G1"
    assert any("condition 1" in r for r in entry.reasons)


def test_kernel_only_is_g1(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _lean_arm(store, ledger, obl, beq_discipline=None)
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G1"
    assert any("BEq" in r for r in entry.reasons)


def test_kernel_plus_beq_is_g2(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _lean_arm(store, ledger, obl)
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G2"
    assert entry.lean_attested


# --- offline: the five G3 conditions -------------------------------------------------


def test_g3_happy_path(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _full_chain(store, ledger, obl, core_lean_path().read_text(encoding="utf-8"))
    classification = _classification_of(store, ledger)
    (entry,) = classification.entries
    assert entry.cls == "G3"
    assert entry.scope
    assert entry.reasons == []
    # G3 implies scope (the constructive guard is subsumed by the chain)
    assert classification.scope_ids == [artifact_id(obl)]


def test_lossy_i9_caps_chain_at_g1(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl)
    _lean_arm(store, ledger, obl)
    # an extra lossy I9 anywhere in the obligation's chain caps at G1
    _record_all(store, ledger, [_i9(obl, "smt-lib2-assertions", "lossy")], tool="z3")
    _d1_arm(store, ledger, core_lean_path().read_text(encoding="utf-8"))
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G1"
    assert any("condition 3" in r for r in entry.reasons)


def test_divergent_roundtrip_caps_chain_at_g1(tmp_path) -> None:
    # a lossy (divergent) roundtrip I9 is a dirty I9: condition 3 caps at G1
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    core_text = core_lean_path().read_text(encoding="utf-8")
    _smt_arm(store, ledger, obl, roundtrip_discipline="lossy")
    _lean_arm(store, ledger, obl)
    _d1_arm(store, ledger, core_text)
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G1"
    assert any("condition 3" in r for r in entry.reasons)


def test_missing_roundtrip_i9_stays_g2_with_reason(tmp_path) -> None:
    # checked without the roundtrip discipline: the chain is clean, so the
    # kernel arm still earns G2 - but the SMT boundary (condition 2) blocks G3
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    core_text = core_lean_path().read_text(encoding="utf-8")
    _smt_arm(store, ledger, obl, roundtrip_discipline=None)
    _lean_arm(store, ledger, obl)
    _d1_arm(store, ledger, core_text)
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G2"
    assert any("roundtrip-validated" in r and "condition 2" in r for r in entry.reasons)


def test_missing_d1_entry_never_reaches_g3(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl)
    _lean_arm(store, ledger, obl)
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G2"
    assert any("D1" in r and "condition 4" in r for r in entry.reasons)


def test_d1_hash_mismatch_never_reaches_g3(tmp_path) -> None:
    # the recorded D1 digest commits to the REAL Core.lean; classifying against
    # a mutated copy must detect the drift (condition 4) without compiling
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl)
    _lean_arm(store, ledger, obl)
    _d1_arm(store, ledger, core_lean_path().read_text(encoding="utf-8"))
    mutated = tmp_path / "Core.lean"
    mutated.write_text(
        core_lean_path().read_text(encoding="utf-8") + "-- drift\n", encoding="utf-8"
    )
    (entry,) = _classification_of(store, ledger, core_path=mutated).entries
    assert entry.cls == "G2"
    assert any("condition 4" in r for r in entry.reasons)


def test_smt_lean_contradiction_caps_at_g1(tmp_path) -> None:
    # invariant: z3 discharged AND z3 refuted across runs -> never G2+ (condition 5)
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    core_text = core_lean_path().read_text(encoding="utf-8")
    _smt_arm(store, ledger, obl, status="discharged")
    _smt_arm(store, ledger, obl, status="refuted")
    _lean_arm(store, ledger, obl)
    _d1_arm(store, ledger, core_text)
    (entry,) = _classification_of(store, ledger).entries
    assert entry.cls == "G1"
    assert any("condition 5" in r for r in entry.reasons)


# --- offline: the G4 scope and bar ---------------------------------------------------


def test_g4_emitted_over_scope_complete_corpus(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    a, b = _obl(), _obl2()
    _full_chain(store, ledger, a, core_text)
    _full_chain(store, ledger, b, core_text)
    classification = _classification_of(store, ledger)
    assert len(classification.scope_ids) == 2
    assert classification.decided == 2
    assert classification.g4_emitted
    assert classification.g4_blockers == []
    assert classification.counts == {"G0": 0, "G1": 0, "G2": 0, "G3": 2}


def test_g4_withheld_on_open_in_scope(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    good, stuck = _obl(), _obl2()
    _full_chain(store, ledger, good, core_text)
    # an in-scope obligation left open: boundary evidence complete, no verdict
    _smt_arm(store, ledger, stuck, status="open")
    _lean_arm(store, ledger, stuck)
    _d1_arm(store, ledger, core_text)
    classification = _classification_of(store, ledger)
    assert not classification.g4_emitted
    assert len(classification.open_in_scope) == 1
    assert classification.g4_blockers
    assert any("not decided" in b for b in classification.g4_blockers)


def test_g4_refuted_but_witnessed_is_decided(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    discharged, refuted = _obl(), _obl2()
    _full_chain(store, ledger, discharged, core_text)
    _smt_arm(store, ledger, refuted, status="refuted")
    _lean_arm(store, ledger, refuted, with_proof=False)  # Lean never attests a false goal
    _d1_arm(store, ledger, core_text)
    ref = store.put_artifact(
        Counterexample(
            obligation_ref=artifact_id(refuted),
            kind="valuation",
            valuation={"x": const(1)},
        )
    )
    ledger.append([ref], guarantee_class="G1", attestation=Attestation(tool="z3"))
    classification = _classification_of(store, ledger)
    assert classification.g4_emitted
    assert classification.decided == 2
    (refuted_entry,) = [e for e in classification.entries if e.ref == artifact_id(refuted)]
    assert refuted_entry.cls == "G1"  # refuted obligations cap at G1 (no Lean arm)
    assert refuted_entry.scope


def test_classification_is_deterministic(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    _full_chain(store, ledger, _obl(), core_text)
    assert _classification_of(store, ledger) == _classification_of(store, ledger)


# --- offline: record_chain (R1 + idempotency) -----------------------------------------


def test_record_chain_appends_g3_g4_and_is_idempotent(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _full_chain(store, ledger, obl, core_lean_path().read_text(encoding="utf-8"))
    classification = _classification_of(store, ledger)

    appended = record_chain(classification, store, ledger, state=tmp_path)
    assert len(appended) == 2  # one G3 + one G4
    assert ledger.verify() == []
    classes = [e.guarantee_class for e in ledger.entries()]
    assert classes.count("G3") == 1
    assert classes.count("G4") == 1
    g3 = next(e for e in ledger.entries() if e.guarantee_class == "G3")
    assert artifact_id(obl) in g3.artifact_refs
    assert g3.attestation is not None and g3.attestation.tool == "lean4"
    g4 = next(e for e in ledger.entries() if e.guarantee_class == "G4")
    assert g4.attestation is not None and "scope |S|=1" in (g4.attestation.detail or "")
    # the summary file is a state file, not an artifact
    assert json.loads((tmp_path / "guarantees-summary.json").read_text(encoding="utf-8"))[
        "g4_emitted"
    ]

    # idempotent: re-emitting appends nothing new
    assert record_chain(classification, store, ledger, state=tmp_path) == []
    assert ledger.verify() == []


def test_record_chain_never_appends_above_earned_class(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl)  # G1-only evidence
    before = len(ledger.entries())
    classification = _classification_of(store, ledger)
    assert record_chain(classification, store, ledger) == []
    assert len(ledger.entries()) == before


# --- CLI (offline synthetic states) ---------------------------------------------------


def _scope_complete_state(tmp_path: Path) -> tuple[ContentStore, Ledger]:
    store = ContentStore(tmp_path)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    _full_chain(store, ledger, _obl(), core_lean_path().read_text(encoding="utf-8"))
    return store, ledger


def test_cli_guarantees_emit_then_ledger_verify_clean(tmp_path: Path) -> None:
    _scope_complete_state(tmp_path)
    result = runner.invoke(app, ["guarantees", "--state", str(tmp_path), "--emit"])
    assert result.exit_code == 0, result.output
    assert "G4 emitted" in result.output
    assert "guarantees ok: targets met" in result.output
    verify = runner.invoke(app, ["ledger", "verify", "--state", str(tmp_path)])
    assert verify.exit_code == 0, verify.output


def test_cli_guarantees_blocked_g4_exits_1(tmp_path: Path) -> None:
    store = ContentStore(tmp_path)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    good, stuck = _obl(), _obl2()
    _full_chain(store, ledger, good, core_text)
    _smt_arm(store, ledger, stuck, status="open")
    _lean_arm(store, ledger, stuck)
    _d1_arm(store, ledger, core_text)

    result = runner.invoke(app, ["guarantees", "--state", str(tmp_path), "--emit"])
    assert result.exit_code == 1
    assert "G4 withheld" in result.output
    # the earned G3 was still recorded (withholding is a result, not an error)
    classes = [e.guarantee_class for e in Ledger(tmp_path / "ledger.jsonl").entries()]
    assert classes.count("G3") == 1
    assert "G4" not in classes
    assert runner.invoke(app, ["ledger", "verify", "--state", str(tmp_path)]).exit_code == 0


def test_cli_guarantees_json_output(tmp_path: Path) -> None:
    _scope_complete_state(tmp_path)
    result = runner.invoke(app, ["guarantees", "--state", str(tmp_path), "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["counts"]["G3"] == 1
    assert payload["g4_emitted"] is True
    assert payload["chain_integrity_rate"] == 1.0


def test_cli_guarantees_scope_manifest_restricts_scope(tmp_path: Path) -> None:
    from uvil.store import obligation_identity_for

    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "p.bpl").write_text(PROVABLE_SRC, encoding="utf-8")
    imported = import_module(PROVABLE_SRC, "p.bpl")
    (proc,) = imported.procedures.values()
    (obl,) = proc.obligations
    ident = obligation_identity_for(obl)
    manifest = tmp_path / "expected.json"
    manifest.write_text(
        json.dumps({"expected": {ident: {"boogie_file": "p.bpl", "proc": proc.name}}}),
        encoding="utf-8",
    )

    # a second obligation with a full chain that is NOT in the manifest
    store = ContentStore(tmp_path)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    _full_chain(store, ledger, obl, core_text)
    other = _obl()
    _full_chain(store, ledger, other, core_text)

    result = runner.invoke(
        app,
        [
            "guarantees",
            "--state",
            str(tmp_path),
            "--scope-manifest",
            str(manifest),
            "--corpus-dir",
            str(corpus),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["scope"] == 1
    assert payload["coverage"] == 1.0


# --- live Lean (skipif no elan) --------------------------------------------------------


def _lean_available() -> bool:
    try:
        LeanBackend()
        return True
    except LeanNotInstalled:
        return False


requires_lean = pytest.mark.skipif(not _lean_available(), reason="lean not installed (elan absent)")


@requires_lean
def test_live_end_to_end_chain_reaches_g3_and_g4(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")

    imported = import_module(PROVABLE_SRC, "p.bpl")
    (obl,) = imported.obligations

    checked = check([obl], discipline="roundtrip")
    assert checked.obligations[0].status == "discharged"
    record(checked, store, ledger)

    lean = check_lean([obl], beq=True)
    assert lean.obligations[0].status == "discharged"
    record_lean(lean, store, ledger)

    translator_evidence(store, ledger)

    classification = classify_state(store, ledger)
    (entry,) = classification.entries
    assert entry.cls == "G3"
    assert entry.scope
    assert classification.g4_emitted

    record_chain(classification, store, ledger, state=tmp_path)
    assert ledger.verify() == []
    classes = [e.guarantee_class for e in ledger.entries()]
    assert "G3" in classes and "G4" in classes


@requires_lean
def test_live_cli_check_lean_beq_emits_g2(tmp_path: Path) -> None:
    bpl = tmp_path / "p.bpl"
    bpl.write_text(PROVABLE_SRC, encoding="utf-8")
    state = tmp_path / "state"
    result = runner.invoke(app, ["check-lean", str(bpl), "--beq", "--state", str(state)])
    assert result.exit_code == 0, result.output
    assert "G2" in result.output
    entries = Ledger(state / "ledger.jsonl").entries()
    assert entries[-1].guarantee_class == "G2"


@requires_lean
def test_live_cli_record_translator(tmp_path: Path) -> None:
    state = tmp_path / "state"
    result = runner.invoke(app, ["record-translator", "--state", str(state)])
    assert result.exit_code == 0, result.output
    assert "D1" in result.output
    (entry,) = Ledger(state / "ledger.jsonl").entries()
    assert entry.attestation is not None
    assert entry.attestation.kernel_hash == translator_kernel_hash(
        core_lean_path().read_text(encoding="utf-8")
    )


def test_classify_state_rejects_tampered_ledger(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _full_chain(store, ledger, obl, core_lean_path().read_text(encoding="utf-8"))
    lines = ledger.path.read_text(encoding="utf-8").splitlines()
    tampered = json.loads(lines[0])
    tampered["guarantee_class"] = "G4"
    lines[0] = json.dumps(tampered)
    ledger.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="tampered"):
        classify_state(store, ledger)


def test_classify_state_ignores_g0_or_non_lean_proof_entries(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl)
    proof = Proof(
        obligation_ref=artifact_id(obl),
        backend=BackendDescriptor(
            name="lean4", version=LEAN_VERSION, kernel_hash="sha256:" + "ab" * 32
        ),
        payload=ProofPayload(format="lean-proof-term", inline="theorem t : True := trivial"),
        checker=Checker(entry="uvil-check lean4", independent=True, version=LEAN_VERSION),
    )
    _record_all(
        store,
        ledger,
        [obl, proof, _i9(obl, "lean4-statement", "kernel-checked")],
        guarantee_class="G0",
        tool="unknown",
    )
    (entry,) = classify_state(store, ledger).entries
    assert entry.cls == "G1"
    assert not entry.lean_attested
