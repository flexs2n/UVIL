"""SMT proof certificate tests: Z3 proof audit, cvc5 Alethe + Carcara, attest, Lean escalation."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.fixtures import make_obligation
from uvil.adapters.boogie.lower import import_module as import_boogie
from uvil.adapters.smt.alethe import (
    PINNED_CARCARA,
    CarcaraChecker,
    CarcaraVersionMismatch,
    alethe_kernel_hash,
    build_alethe_proof_artifact,
)
from uvil.adapters.smt.backends import Cvc5Backend
from uvil.adapters.smt.z3_proof import Z3_PROOF_FORMAT, audit_z3_proof
from uvil.artifacts import Proof, artifact_id
from uvil.check.attest import replay_proof
from uvil.check.core import check, record
from uvil.cli import app
from uvil.ledger import Ledger
from uvil.store import ContentStore

LEAN_AVAILABLE = (
    shutil.which("lean") is not None
    or (
        Path.home() / ".elan" / "bin" / ("lean.exe" if sys.platform == "win32" else "lean")
    ).exists()
)

runner = CliRunner()


def _write_fake_carcara(
    tmp_path: Path,
    *,
    version: str = PINNED_CARCARA,
    verdict: str = "valid",
    exit_code: int = 0,
) -> Path:
    if sys.platform == "win32":
        script = tmp_path / "carcara.cmd"
        script.write_text(
            "@echo off\r\n"
            f'if "%1"=="--version" (\r\n  echo carcara {version}\r\n  exit /b 0\r\n)\r\n'
            f"echo {verdict}\r\n"
            f"exit /b {exit_code}\r\n",
            encoding="utf-8",
        )
        return script
    script = tmp_path / "carcara.sh"
    script.write_text(
        "#!/bin/sh\n"
        f'if [ "$1" = "--version" ]; then echo "carcara {version}"; exit 0; fi\n'
        f'echo "{verdict}"\n'
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_z3_proof_extraction_audit_and_cas_storage(tmp_path: Path) -> None:
    imp = import_boogie("procedure p(x: int)\n  requires x >= 1\n{\n  assert x >= 0;\n}\n", "p.bpl")
    assert imp.ok
    store = ContentStore(tmp_path / ".uvil")
    ledger = Ledger(tmp_path / ".uvil" / "ledger.jsonl")

    res = check(imp.obligations, backend="z3", produce_proofs=True)
    assert res.obligations[0].status == "discharged"
    assert len(res.proofs) == 1
    proof = res.proofs[0]
    assert proof.payload.format == Z3_PROOF_FORMAT
    assert proof.checker.independent is False
    assert proof.backend.kernel_hash is None
    assert proof.payload.metadata["root_is_false"] is True
    assert proof.payload.metadata["step_count"] >= 1

    refs = record(res, store, ledger)
    proof_ref = artifact_id(proof)
    assert proof_ref in refs
    assert isinstance(store.get_artifact(proof_ref), Proof)


def test_z3_proof_audit_rejects_broken_or_non_false_proofs() -> None:
    assert not audit_z3_proof("", "").ok
    assert not audit_z3_proof("", "(mp (asserted true)").ok
    bad_root = audit_z3_proof("", "(asserted true)")
    assert not bad_root.ok
    assert "expected 'false'" in (bad_root.reason or "")


def test_cvc5_alethe_proof_parsing() -> None:
    backend = object.__new__(Cvc5Backend)
    backend.cvc5_version = "1.2.1"
    parsed = backend._parse_output(
        "unsat\n(assume a0 (not (>= x 0)))\n(step t1 (cl false) :rule resolution)\n",
        elapsed_ms=12,
        produce_proof=True,
    )
    assert parsed.status == "unsat"
    assert parsed.proof is not None
    assert "(step t1" in parsed.proof


def test_carcara_alethe_verification_accept_reject_holey_and_attest_replay(
    tmp_path: Path, monkeypatch
) -> None:
    obl = make_obligation()
    problem_smt2 = "(set-logic ALL)\n(declare-const x Int)\n(assert (not (= x x)))\n(check-sat)\n"
    alethe = (
        "(assume a0 (not (= x x)))\n"
        "(step t1 (cl (= x x)) :rule refl)\n"
        "(step t2 (cl) :rule resolution :premises (a0 t1))\n"
    )

    # Without Carcara: unchecked proof (independent=False, kernel_hash=None)
    unchecked_p, unchecked_d = build_alethe_proof_artifact(
        obl,
        solver_version="1.2.1",
        problem_smt2=problem_smt2,
        alethe_proof=alethe,
        carcara=None,
    )
    assert unchecked_d is None and unchecked_p is not None
    assert unchecked_p.checker.independent is False
    assert unchecked_p.backend.kernel_hash is None

    # With pinned Carcara returning valid: independent=True + pinned kernel_hash
    good_bin = _write_fake_carcara(tmp_path, version=PINNED_CARCARA, verdict="valid", exit_code=0)
    monkeypatch.setenv("UVIL_CARCARA", str(good_bin))
    checker = CarcaraChecker()
    valid_p, valid_d = build_alethe_proof_artifact(
        obl,
        solver_version="1.2.1",
        problem_smt2=problem_smt2,
        alethe_proof=alethe,
        carcara=checker,
    )
    assert valid_d is None and valid_p is not None
    assert valid_p.checker.independent is True
    assert valid_p.backend.kernel_hash == alethe_kernel_hash(problem_smt2, alethe, PINNED_CARCARA)

    # Store in CAS and replay offline with `uvil attest`
    state = tmp_path / ".uvil"
    store = ContentStore(state)
    proof_ref = store.put_artifact(valid_p)
    outcome = replay_proof(proof_ref, state=state)
    assert outcome.passed and not outcome.skipped
    assert outcome.computed_hash == valid_p.backend.kernel_hash

    cli_att = runner.invoke(app, ["attest", proof_ref, "--state", str(state), "--json"])
    assert cli_att.exit_code == 0, cli_att.output
    assert json.loads(cli_att.output)["passed"] is True

    # Holey or invalid proof must fail loud (R1)
    holey_bin = (
        _write_fake_carcara(
            tmp_path / "holey", version=PINNED_CARCARA, verdict="holey", exit_code=0
        )
        if False
        else None
    )
    del holey_bin
    holey_dir = tmp_path / "holey_dir"
    holey_dir.mkdir()
    holey_script = _write_fake_carcara(
        holey_dir, version=PINNED_CARCARA, verdict="holey", exit_code=0
    )
    holey_checker = CarcaraChecker(str(holey_script))
    hp, hd = build_alethe_proof_artifact(
        obl,
        solver_version="1.2.1",
        problem_smt2=problem_smt2,
        alethe_proof=alethe,
        carcara=holey_checker,
    )
    assert hp is None and hd is not None
    assert hd.kind == "semantic-mismatch"

    # Version mismatch must hard-fail
    bad_ver_dir = tmp_path / "bad_ver"
    bad_ver_dir.mkdir()
    bad_ver_script = _write_fake_carcara(bad_ver_dir, version="0.9.0", verdict="valid", exit_code=0)
    with pytest.raises(CarcaraVersionMismatch):
        CarcaraChecker(str(bad_ver_script))


@pytest.mark.skipif(not LEAN_AVAILABLE, reason="Lean 4 not installed (skip-if-absent)")
def test_cli_check_escalate_lean_live(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    bpl = tmp_path / "arith.bpl"
    bpl.write_text(
        "procedure ok(x: int)\n  requires x >= 0\n{\n  assert x + 1 >= 1;\n}\n",
        encoding="utf-8",
    )
    assert runner.invoke(app, ["init"]).exit_code == 0
    res = runner.invoke(app, ["check", str(bpl), "--proofs", "--escalate-lean", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert data["ok"] is True
    assert len(data["proofs"]) == 1
    assert data["lean_escalation"]["skipped"] is False
    assert data["lean_escalation"]["attested"] == 1
