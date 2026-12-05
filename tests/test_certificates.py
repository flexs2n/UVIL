"""Kernel-checked guarantee-certificate tests (ADR 0012).

- pure-Python shape tests (always run, no tools): emit_certificate over
  synthetic full-chain states, the `certificate_ok` mirror (accept the
  honest classification; reject every tampered claim - flipped class,
  dropped condition, inconsistent G4);
- live-kernel cases (skipif no elan): the pinned kernel ACCEPTS the
  rendered certificate for the honest classification and REJECTS every
  negative control (compile failure - fail loud, R3); the mirror/kernel
  parity discipline (`certificate_ok` <==> kernel verdict).
"""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from tests.test_guarantees import (  # reuse the synthetic-state builders
    PROVABLE_SRC,
    _full_chain,
    _obl,
    _smt_arm,
    requires_lean,
)
from uvil.adapters.lean.backend import LeanBackend
from uvil.check.certificates import (
    GuaranteeCert,
    ObligationCert,
    certificate_ok,
    certificates_kernel_hash,
    certify,
    emit_certificate,
    render_lean_check,
)
from uvil.check.guarantees import classify_state
from uvil.check.translator import (
    core_lean_path,
)
from uvil.cli import app
from uvil.ledger import Ledger
from uvil.store import ContentStore

runner = CliRunner()

CORE_TEXT = core_lean_path().read_text(encoding="utf-8")


def _g3_cert(tmp_path: Path) -> tuple[GuaranteeCert, ContentStore, Ledger]:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    _full_chain(store, ledger, _obl(), CORE_TEXT)
    return emit_certificate(classify_state(store, ledger)), store, ledger


def _tamper(cert: GuaranteeCert, **updates) -> GuaranteeCert:
    (o,) = cert.obligations
    return GuaranteeCert(
        classifier_version=cert.classifier_version,
        obligations=[ObligationCert(**{**o.__dict__, **updates})],
        g4_claimed=cert.g4_claimed,
        g4_bar_met=cert.g4_bar_met,
    )


# --- pure-Python shape tests -----------------------------------------------------------


def test_emit_certificate_matches_earned_classes(tmp_path) -> None:
    cert, _store, _ledger = _g3_cert(tmp_path)
    assert len(cert.obligations) == 1
    (o,) = cert.obligations
    assert o.claimed_class == "G3"
    assert o.lean_attested and o.beq_kernel_checked
    assert o.smt_discharged and o.roundtrip_validated
    assert o.chain_clean and o.d1_live and o.consistent
    assert o.in_scope
    assert cert.g4_claimed and cert.g4_bar_met
    assert certificate_ok(cert)
    # JSON round-trip: the state file is the same data
    data = json.loads(json.dumps(cert.to_json()))
    assert data["obligations"][0]["claimed_class"] == "G3"
    assert cert.classifier_version == "1"


def test_g1_classification_certifies_at_g1(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    _smt_arm(store, ledger, obl)  # solver-only evidence
    cert = emit_certificate(classify_state(store, ledger))
    (o,) = cert.obligations
    assert o.claimed_class == "G1"
    assert not cert.g4_claimed
    assert certificate_ok(cert)


def test_g0_classification_certifies_at_g0(tmp_path) -> None:
    store = ContentStore(tmp_path / "store")
    ledger = Ledger(tmp_path / "ledger.jsonl")
    obl = _obl()
    ref = store.put_artifact(obl)
    ledger.append([ref], guarantee_class="G0")  # manual entry, no evidence
    cert = emit_certificate(classify_state(store, ledger))
    (o,) = cert.obligations
    assert o.claimed_class == "G0"
    assert certificate_ok(cert)


def test_mirror_rejects_dropped_condition(tmp_path) -> None:
    cert, _, _ = _g3_cert(tmp_path)
    # claim G3 with the D1 condition dropped: the earned class is G2
    assert not certificate_ok(_tamper(cert, d1_live=False))
    # claim G3 with the chain dirty: the earned class is G1
    assert not certificate_ok(_tamper(cert, chain_clean=False))
    # claim G3 with a consistency contradiction: the earned class is G1
    assert not certificate_ok(_tamper(cert, consistent=False))
    # claim G3 with no Lean attestation: the earned class is G1
    assert not certificate_ok(_tamper(cert, lean_attested=False))


def test_mirror_rejects_upgrade_above_earned_class(tmp_path) -> None:
    upgraded = ObligationCert(
        ref="x",
        claimed_class="G2",
        has_evidence=True,
        lean_attested=False,
        beq_kernel_checked=False,
        smt_discharged=True,
        roundtrip_validated=True,
        chain_clean=True,
        d1_live=True,
        consistent=True,
        in_scope=False,
    )
    assert not certificate_ok(GuaranteeCert(classifier_version="1", obligations=[upgraded]))


def test_mirror_rejects_inconsistent_g4_claim(tmp_path) -> None:
    cert, _, _ = _g3_cert(tmp_path)
    (o,) = cert.obligations
    out_of_scope = ObligationCert(**{**o.__dict__, "in_scope": False})
    tampered = GuaranteeCert(
        classifier_version=cert.classifier_version,
        obligations=[out_of_scope],
        g4_claimed=True,
        g4_bar_met=True,
    )
    assert not certificate_ok(tampered)


# --- live kernel (skipif no elan) -------------------------------------------------------


@requires_lean
def test_kernel_accepts_the_honest_certificate(tmp_path) -> None:
    _cert, store, ledger = _g3_cert(tmp_path)
    classification = classify_state(store, ledger)
    cert, source, digest = certify(classification)
    assert digest == certificates_kernel_hash(source)
    assert "theorem cert_ok" in source
    assert certificate_ok(cert)  # mirror/kernel parity on the accept side


@requires_lean
def test_kernel_rejects_tampered_certificate(tmp_path) -> None:
    _cert, store, ledger = _g3_cert(tmp_path)
    tampered = _tamper(emit_certificate(classify_state(store, ledger)), d1_live=False)
    assert not certificate_ok(tampered)  # the mirror agrees with the kernel
    verdict = LeanBackend().check_batch([render_lean_check(tampered)])[0]
    assert verdict.status == "failed"


@requires_lean
def test_kernel_rejects_class_upgrade(tmp_path) -> None:
    upgraded = ObligationCert(
        ref="x",
        claimed_class="G2",
        has_evidence=True,
        lean_attested=False,
        beq_kernel_checked=False,
        smt_discharged=True,
        roundtrip_validated=True,
        chain_clean=True,
        d1_live=True,
        consistent=True,
        in_scope=False,
    )
    verdict = LeanBackend().check_batch(
        [render_lean_check(GuaranteeCert(classifier_version="1", obligations=[upgraded]))]
    )[0]
    assert verdict.status == "failed"


@requires_lean
def test_cli_guarantees_certify(tmp_path: Path) -> None:
    store = ContentStore(tmp_path)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    _full_chain(store, ledger, _obl(), CORE_TEXT)
    result = runner.invoke(app, ["guarantees", "--state", str(tmp_path), "--certify", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["certified"]
    assert (tmp_path / "guarantees-cert.json").exists()
    entries = [
        e
        for e in ledger.entries()
        if e.attestation and "guarantee certificate" in (e.attestation.detail or "")
    ]
    assert len(entries) == 1
    assert entries[0].guarantee_class == "G1"
    assert entries[0].attestation.kernel_hash is not None
    # idempotent: re-certifying appends nothing
    again = runner.invoke(app, ["guarantees", "--state", str(tmp_path), "--certify"])
    assert again.exit_code == 0, again.output
    assert "already recorded" in again.output
    assert ledger.verify() == []


def test_cli_guarantees_emit_certify_is_atomic_on_rejection(tmp_path: Path, monkeypatch) -> None:
    """If kernel certification fails, --emit must NOT mutate the ledger (ADR 0012)."""
    store = ContentStore(tmp_path)
    ledger = Ledger(tmp_path / "ledger.jsonl")
    _full_chain(store, ledger, _obl(), CORE_TEXT)
    before_count = len(ledger.entries())

    def reject(_classification):
        raise ValueError("certificate rejected by pinned kernel")

    monkeypatch.setattr("uvil.check.certificates.certify", reject)
    result = runner.invoke(app, ["guarantees", "--state", str(tmp_path), "--emit", "--certify"])
    assert result.exit_code != 0
    assert len(ledger.entries()) == before_count
    assert ledger.verify() == []


@requires_lean
def test_cli_guarantees_certify_live_end_to_end(tmp_path: Path) -> None:
    """The X18 path end to end with LIVE arms: import -> check(roundtrip)
    -> check-lean(beq) -> record-translator -> guarantees --certify."""
    bpl = tmp_path / "p.bpl"
    bpl.write_text(PROVABLE_SRC, encoding="utf-8")
    state = tmp_path / "state"
    checked = runner.invoke(
        app, ["check", str(bpl), "--discipline", "roundtrip", "--state", str(state)]
    )
    assert checked.exit_code == 0, checked.output
    lean = runner.invoke(app, ["check-lean", str(bpl), "--beq", "--state", str(state)])
    assert lean.exit_code == 0, lean.output
    assert runner.invoke(app, ["record-translator", "--state", str(state)]).exit_code == 0
    result = runner.invoke(
        app, ["guarantees", "--state", str(state), "--certify", "--emit", "--json"]
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["counts"]["G3"] == 1
    assert payload["certified"]
