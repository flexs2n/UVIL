"""Regression tests for all Phase 1 (soundness) and Phase 2 (reliability/packaging/CLI) fixes."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.fixtures import make_obligation
from tests.test_guarantees import _d1_arm, _lean_arm, _obl, _obl2, _smt_arm, requires_lean
from uvil.adapters.boogie.dafny import (
    DafnyFrontend,
    DafnyTranslateError,
    DafnyVersionMismatch,
    subset_slice,
)
from uvil.adapters.boogie.lower import import_module
from uvil.adapters.esbmc.backend import EsbmcVerdict
from uvil.adapters.isabelle.backend import PINNED_ISABELLE, IsabelleVersionMismatch
from uvil.adapters.isabelle.beq import statement_equivalence as isabelle_beq
from uvil.adapters.isabelle.encode import to_hol_theorem
from uvil.adapters.lean.backend import LeanVersionMismatch
from uvil.adapters.lean.beq import statement_equivalence as lean_beq
from uvil.adapters.lean.encode import UnsupportedTermError, lean_statement, to_lean_theorem
from uvil.adapters.smt.backends import Cvc5Backend, Cvc5VersionMismatch
from uvil.artifacts import Counterexample, Proof, artifact_id
from uvil.artifacts.proof import BackendDescriptor, Checker, ProofPayload
from uvil.artifacts.terms import (
    Term,
    const,
    t_and,
    t_exists,
    t_forall,
    t_ge,
    t_implies,
    t_le,
    t_lt,
    var,
)
from uvil.check.certificates import certificate_ok, certify
from uvil.check.esbmc import CHarness, check_esbmc
from uvil.check.guarantees import classify_state
from uvil.check.lean import check_lean, record_lean
from uvil.check.translator import core_lean_path
from uvil.cli import app
from uvil.lean_sources import resolve_lean_resource
from uvil.ledger import Attestation, Ledger
from uvil.protocol import VerdictCache, check_incremental, obligation_cache_identity
from uvil.store import ContentStore, obligation_identity_for

runner = CliRunner()


def _obl_with(goal: Term, context: list[Term] | None = None) -> object:
    base = make_obligation()
    return base.model_copy(
        update={"sequent": base.sequent.model_copy(update={"context": context or [], "goal": goal})}
    )


# --- S2: Lean bounded-quantifier guard soundness --------------------------------------


def test_s2_bounded_forall_rejects_compound_lhs_in_guard() -> None:
    # (i + 10) < 5 must NOT be silently simplified to i < 5
    guard = t_and(
        t_le(const(0), var("i")),
        t_lt(Term(op="add", args=[var("i"), const(10)]), const(5)),
    )
    body = t_implies(guard, t_ge(var("i"), const(0)))
    obl = _obl_with(t_forall("i", "Int", body))
    with pytest.raises(UnsupportedTermError):
        to_lean_theorem(obl)


def test_s2_bounded_forall_preserves_multiple_bounds() -> None:
    # 0 <= i && 2 <= i && i < 10 && i < 8 ==> i >= 2 must keep ALL four bounds
    guard = Term(
        op="and",
        args=[
            t_le(const(0), var("i")),
            t_le(const(2), var("i")),
            t_lt(var("i"), const(10)),
            t_lt(var("i"), const(8)),
        ],
    )
    body = t_implies(guard, t_ge(var("i"), const(2)))
    stmt = lean_statement(_obl_with(t_forall("i", "Int", body)))
    assert "(0 ≤ i)" in stmt and "(2 ≤ i)" in stmt
    assert "(i < 10)" in stmt and "(i < 8)" in stmt


# --- S3: Isabelle quantifier encoding & havoc escaping --------------------------------


def test_s3_isabelle_exists_not_encoded_as_universal_and_implies_spaced() -> None:
    obl = _obl_with(
        t_exists("j", "Int", Term(op="eq", args=[var("j"), const(0)])),
        context=[t_implies(t_ge(var("x"), const(0)), t_ge(var("x"), const(0)))],
    )
    hol = to_hol_theorem(obl)
    assert "\\<exists>j::int." in hol
    assert "\\<And>j::int." not in hol
    assert "\\<longrightarrow> (" in hol


def test_s3_havoc_bang_identifier_escapes_cleanly_in_lean_and_isabelle() -> None:
    res = import_module("procedure p(x: int) { havoc x; assert x >= 0; }", "h.bpl")
    (obl,) = res.obligations
    lean_thm = to_lean_theorem(obl)
    hol_thm = to_hol_theorem(obl)
    assert "!" not in lean_thm
    assert "!" not in hol_thm
    assert "x_havoc_0" in lean_thm
    assert "x_havoc_0" in hol_thm


# --- S4 & S5: BEq binder-type / injection / version mismatch guards -------------------


def test_s4_lean_beq_rejects_mismatched_binder_sort_and_injection() -> None:
    obl = make_obligation()
    # Nat instead of Int must be rejected as lossy even without invoking Lean
    tr_nat = lean_beq(
        obl, "∀ (cap len : Nat), (cap ≥ 0) → (len ≤ cap) → (len < cap) → (cap ≥ len + 1)"
    )
    assert tr_nat.soundness_discipline == "lossy"
    tr_inj = lean_beq(obl, "True := by sorry --")
    assert tr_inj.soundness_discipline == "lossy"


def test_s4_isabelle_beq_rejects_mismatched_binder_sort_and_injection() -> None:
    obl = make_obligation()
    tr_nat = isabelle_beq(obl, "\\<And>cap::nat. \\<And>len::int. True")
    assert tr_nat.soundness_discipline == "lossy"
    tr_inj = isabelle_beq(obl, 'True" sorry')
    assert tr_inj.soundness_discipline == "lossy"


def test_s5_beq_reraises_version_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom_lean(*_a, **_kw):
        raise LeanVersionMismatch("wrong lean")

    def boom_isa(*_a, **_kw):
        raise IsabelleVersionMismatch("wrong isabelle")

    monkeypatch.setattr("uvil.adapters.lean.beq.LeanBackend", boom_lean)
    with pytest.raises(LeanVersionMismatch):
        lean_beq(make_obligation(), lean_statement(make_obligation()))

    monkeypatch.setattr("uvil.adapters.isabelle.beq.IsabelleBackend", boom_isa)
    with pytest.raises(IsabelleVersionMismatch):
        isabelle_beq(make_obligation(), "True")


# --- S6 & S7: Non-circular G4, Certificates.lean parity, and partial BEq --------------


def test_s6_open_in_scope_without_beq_still_blocks_g4(tmp_path: Path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    good, stuck = _obl(), _obl2()
    _lean_arm(store, ledger, good)
    _smt_arm(store, ledger, good)
    # stuck has SMT roundtrip + open verdict, NO Lean/BEq at all:
    # previously circularly excluded from S; now MUST enter S and block G4!
    _smt_arm(store, ledger, stuck, status="open")
    _d1_arm(store, ledger, core_text)

    classification = classify_state(store, ledger)
    assert len(classification.scope_ids) == 2
    assert not classification.g4_emitted
    assert any("not decided" in b for b in classification.g4_blockers)


def test_s6_wrong_lean_version_proof_is_ignored(tmp_path: Path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl)
    bad_proof = Proof(
        obligation_ref=artifact_id(obl),
        backend=BackendDescriptor(name="lean4", version="4.0.0", kernel_hash="ab" * 32),
        payload=ProofPayload(format="lean-proof-term", inline="theorem t : True := trivial"),
        checker=Checker(entry="uvil-check lean4", independent=True, version="4.0.0"),
    )
    refs = [store.put_artifact(bad_proof)]
    ledger.append(refs, guarantee_class="G1", attestation=Attestation(tool="lean4"))
    (entry,) = classify_state(store, ledger).entries
    assert not entry.lean_attested
    assert entry.cls == "G1"


@requires_lean
def test_s6_refuted_in_scope_with_witness_certifies_in_lean(tmp_path: Path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    core_text = core_lean_path().read_text(encoding="utf-8")
    discharged, refuted = _obl(), _obl2()
    _smt_arm(store, ledger, discharged)
    _lean_arm(store, ledger, discharged)
    _smt_arm(store, ledger, refuted, status="refuted")
    cex_ref = store.put_artifact(
        Counterexample(
            obligation_ref=artifact_id(refuted),
            kind="valuation",
            valuation={"x": const(1)},
        )
    )
    ledger.append([cex_ref], guarantee_class="G1", attestation=Attestation(tool="z3"))
    _d1_arm(store, ledger, core_text)

    classification = classify_state(store, ledger)
    assert classification.g4_emitted
    cert, _src, _digest = certify(classification)
    assert certificate_ok(cert)


@requires_lean
def test_s7_partial_beq_does_not_upgrade_whole_run_to_g2(tmp_path: Path) -> None:
    res = import_module(
        "procedure p(x: int) { assert x + 0 == x; }\nprocedure q(y: int) { assert y - 0 == y; }\n",
        "two.bpl",
    )
    o1, o2 = res.obligations
    checked = check_lean([o1, o2], beq=False)
    assert len(checked.proofs) == 2
    # Only o1 has kernel-checked BEq; o2 has none -> whole run must stay G1
    from uvil.artifacts import Translation
    from uvil.artifacts.translation import Residuals

    checked.evidence.append(
        Translation(
            source_artifact=artifact_id(o1),
            target_artifact="lean4-statement:only-one",
            source_kind="obligation",
            target_kind="lean4-statement",
            soundness_discipline="kernel-checked",
            residuals=Residuals(),
        )
    )
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    record_lean(checked, store, ledger)
    (entry,) = ledger.entries()
    assert entry.guarantee_class == "G1"


# --- S8 & S9: Dafny version pin & subset_slice safety ---------------------------------


def test_s8_dafny_frontend_version_enforces_pin(monkeypatch: pytest.MonkeyPatch) -> None:
    frontend = DafnyFrontend(executable="dafny")
    monkeypatch.setattr(frontend, "available", lambda: True)
    monkeypatch.setattr(frontend, "_run", lambda _args, cwd=None: "Dafny 4.8.1.00000")
    with pytest.raises(DafnyVersionMismatch):
        frontend.version()


def test_s9_dafny_subset_slice_preserves_user_alloc_var_and_catches_collision() -> None:
    text = (
        "procedure P(alloc_size#0: int);\n"
        "  free requires 0 == $FunctionContextHeight;\n"
        "  requires alloc_size#0 >= 0;\n"
        "implementation Impl$$P(alloc_size#0: int)\n"
        "{\n"
        "  assert alloc_size#0 >= 0;\n"
        "}\n"
    )
    sliced, dropped = subset_slice(text)
    assert dropped == 1
    assert "assert alloc_size_0 >= 0;" in sliced

    colliding = (
        "procedure P(x#0: int, x_0: int);\n"
        "implementation Impl$$P(x#0: int, x_0: int)\n{\n  assert x#0 == x_0;\n}\n"
    )
    with pytest.raises(DafnyTranslateError, match="collision"):
        subset_slice(colliding)


# --- S10: Cvc5 version pin & timeout classification -----------------------------------


def test_s10_cvc5_enforces_pin_and_classifies_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    def fake_run(cmd, **_kwargs):
        if "--version" in cmd:
            return subprocess.CompletedProcess(
                cmd, 0, stdout="This is cvc5 version 0.0.0\n", stderr=""
            )
        raise AssertionError("unexpected")

    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(Cvc5VersionMismatch):
        Cvc5Backend("cvc5")

    def ok_version_run(cmd, **_kwargs):
        return subprocess.CompletedProcess(cmd, 0, stdout="This is cvc5 version 1.2.1\n", stderr="")

    monkeypatch.setattr(subprocess, "run", ok_version_run)
    backend = Cvc5Backend("cvc5")
    assert backend._parse_output("cvc5 interrupted by timeout", 100).status == "timeout"


# --- R2, R3, R4: Unified identity, cache discipline, CAS/ledger safety ----------------


def test_r2_r3_unified_identity_and_roundtrip_cache_isolation(tmp_path: Path) -> None:
    res = import_module("procedure p(x: int) requires x >= 0 { assert x + 0 == x; }", "u.bpl")
    (obl,) = res.obligations
    assert obligation_cache_identity(obl) == obligation_identity_for(obl)

    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    # Warm cache with discipline="none"
    check_incremental([obl, obl], store, ledger, discipline="none")
    # Now request discipline="roundtrip": MUST NOT skip roundtrip I9s or collapse duplicates!
    rt_res = check_incremental([obl, obl], store, ledger, discipline="roundtrip")
    assert len(rt_res.result.obligations) == 2
    assert len(rt_res.result.run.verdicts) == 2  # type: ignore[union-attr]
    assert len(rt_res.result.translations) == 2
    assert all(t.soundness_discipline == "roundtrip-validated" for t in rt_res.result.translations)
    assert (
        VerdictCache(store.root / "verdict-cache.json").get(
            obligation_cache_identity(obl), "z3", "5.1.0", discipline="roundtrip"
        )
        is not None
    )


def test_r4_cas_rejects_traversal_and_ledger_concurrent_appends(tmp_path: Path) -> None:
    store = ContentStore(tmp_path / "store")
    with pytest.raises(ValueError, match="invalid object digest"):
        store.get_bytes("../../etc/passwd")

    ledger = Ledger(tmp_path / "ledger.jsonl")
    ref = store.put_artifact(make_obligation())
    errors: list[Exception] = []

    def worker(n: int) -> None:
        try:
            for _ in range(5):
                ledger.append([ref], guarantee_class="G0", attestation=Attestation(tool=f"t{n}"))
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(ledger.entries()) == 20
    assert ledger.verify() == []


# --- R5, R6, R7, R8, R11, R12: Packaging, ESBMC flag, Replay, CLI ---------------------


def test_r5_bundled_lean_resources_match_lake_sources() -> None:
    repo_root = Path(__file__).resolve().parent.parent
    for name in ("Core.lean", "Certificates.lean"):
        lake_file = repo_root / "lean" / "UVIL" / name
        pkg_file = resolve_lean_resource(repo_root / "nonexistent" / name, name)
        assert pkg_file.read_bytes() == lake_file.read_bytes()


def test_r6_check_esbmc_forwards_multi_property(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[bool] = []

    class FakeEsbmc:
        esbmc_version = "8.5.0"

        def run_source(self, source, filename="harness.c", timeout_s=None, multi_property=False):
            seen.append(multi_property)
            return EsbmcVerdict(
                status="verified",
                esbmc_version="8.5.0",
                time_ms=1,
                raw_output="VERIFICATION SUCCESSFUL",
                report_json=None,
            )

    monkeypatch.setattr("uvil.check.esbmc.EsbmcBackend", lambda: FakeEsbmc())
    (obl,) = import_module("procedure p(x: int) { assert x >= 0; }", "a.bpl").obligations
    check_esbmc(
        [CHarness(source="int main(){return 0;}", filename="a.c", obligations=[obl])],
        multi_property=True,
    )
    assert seen == [True]


def test_r7_isabelle_inline_payload_matches_kernel_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    from uvil.adapters.isabelle.backend import IsabelleVerdict, kernel_hash
    from uvil.check.isabelle import check_isabelle

    full_thy = 'theory T\n  imports Main\nbegin\n\ntheorem x: "(1::int) = 1" by arith\n\nend\n'
    digest = kernel_hash(full_thy)

    class FakeIsa:
        isabelle_version = PINNED_ISABELLE

        def check_batch(self, theorems):
            return [
                IsabelleVerdict(
                    status="attested",
                    isabelle_version=PINNED_ISABELLE,
                    theory_digest=digest,
                    time_ms=5,
                    native_output=None,
                    theory_content=full_thy,
                )
                for _ in theorems
            ]

    monkeypatch.setattr("uvil.check.isabelle.IsabelleBackend", lambda **_kw: FakeIsa())
    (obl,) = import_module("procedure p(x: int) { assert x + 0 == x; }", "p.bpl").obligations
    res = check_isabelle([obl])
    (proof,) = res.proofs
    assert proof.payload.inline == full_thy
    assert kernel_hash(proof.payload.inline) == proof.backend.kernel_hash


@requires_lean
def test_r8_attest_expect_hash_is_checked_on_stored_ref(tmp_path: Path) -> None:
    bpl = tmp_path / "p.bpl"
    bpl.write_text("procedure p(x: int) { assert x + 0 == x; }\n", encoding="utf-8")
    state = tmp_path / "state"
    res = runner.invoke(app, ["check-lean", str(bpl), "--state", str(state)])
    assert res.exit_code == 0, res.output
    proof_ref = next(
        ln.split()[1] for ln in res.output.splitlines() if ln.startswith("proof: uvil:proof@1:")
    )
    bad = runner.invoke(
        app, ["attest", proof_ref, "--expect-hash", "0" * 64, "--state", str(state)]
    )
    assert bad.exit_code == 1


def test_r12_cli_import_verus(tmp_path: Path) -> None:
    rs = tmp_path / "t.rs"
    rs.write_text(
        "verus! {\nfn add1(x: i32)\n  requires x >= 0\n"
        "  ensures x + 1 >= 1\n{\n  assert(x + 1 >= 1);\n}\n}\n",
        encoding="utf-8",
    )
    state = tmp_path / "state"
    res = runner.invoke(app, ["import-verus", str(rs), "--state", str(state)])
    assert res.exit_code == 0, res.output
    assert "uvil:obligation@1:" in res.output
