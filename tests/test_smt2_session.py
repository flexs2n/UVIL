"""Multi-query SMT-LIB2 session slicing, raw VC passthrough, and Dafny /proverLog tests."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from typer.testing import CliRunner

from uvil.adapters.boogie.dafny import PINNED_DAFNY, DafnyFrontend
from uvil.adapters.lean.encode import UnsupportedTermError, to_lean_theorem
from uvil.adapters.smt.encode import OpaqueTermError
from uvil.adapters.smt.roundtrip import roundtrip_validate
from uvil.adapters.smt.session import (
    SMT2_RAW_TARGET_PROFILE,
    collect_raw_scripts,
    import_smt2_session,
    is_raw_smt2_obligation,
    resolve_raw_smt2_script,
)
from uvil.adapters.vc_drivers import import_vc_source
from uvil.artifacts import artifact_id
from uvil.check.core import check
from uvil.cli import app
from uvil.ledger import Ledger
from uvil.protocol import check_incremental
from uvil.semmodels.registry import SMTLIB2_RAW_V1, SMTLIB2_V1
from uvil.store import ContentStore

REPO_ROOT = Path(__file__).resolve().parent.parent
DAFNY_DIR = REPO_ROOT / "corpora" / "dafny"
DAFNY_ON_PATH = shutil.which("dafny") is not None
runner = CliRunner()


def test_session_slices_push_pop_reset_and_assuming() -> None:
    src = """
(set-logic ALL)
(declare-const x Int)
(assert (>= x 0))
(echo "vc_safe")
(push 1)
(assert (not (>= (+ x 1) 1)))
(check-sat)
(pop 1)
(echo "vc_assuming")
(check-sat-assuming ((not (> x 5))))
(push 2)
(assert (< x 0))
(pop 2)
(reset-assertions)
(declare-const y Int)
(assert (= y 2))
(assert (not (= (+ y y) 4)))
(check-sat)
"""
    res = import_smt2_session(src, filename="multi.smt2")
    assert res.ok, [d.native_message for d in res.diagnostics]
    assert list(res.procedures.keys()) == ["vc_safe", "vc_assuming", "multi_vc_3"]
    assert all(o.semantics_model == SMTLIB2_V1.model_id for o in res.obligations)

    chk = check(res.obligations, backend="z3")
    statuses = [o.status for o in chk.obligations]
    assert statuses == ["discharged", "refuted", "discharged"]
    assert len(chk.counterexamples) == 1


def test_session_rejects_malformed_stack_and_unterminated_strings() -> None:
    bad_pop = "(declare-const x Int)\n(assert (> x 0))\n(pop 1)\n(check-sat)\n"
    res_pop = import_smt2_session(bad_pop, "bad_pop.smt2")
    assert not res_pop.ok
    assert res_pop.diagnostics[0].kind == "parse"

    bad_str = '(echo "unclosed)\n(check-sat)\n'
    res_str = import_smt2_session(bad_str, "bad_str.smt2")
    assert not res_str.ok
    assert res_str.diagnostics[0].kind == "parse"


def test_session_raw_passthrough_solve_tamper_and_incremental_cache(tmp_path: Path) -> None:
    src = """
(set-logic ALL)
(declare-sort T 0)
(declare-fun f (T) Int)
(declare-const a T)
(declare-const b T)
(echo "uf_valid")
(push 1)
(assert (= a b))
(assert (not (= (f a) (f b))))
(check-sat)
(pop 1)
(echo "uf_refutable")
(push 1)
(assert (not (= (f a) (f b))))
(check-sat)
(pop 1)
"""
    res = import_smt2_session(src, filename="uf.smt2", allow_raw=True)
    assert res.ok, [d.native_message for d in res.diagnostics]
    assert len(res.obligations) == 2
    for obl in res.obligations:
        assert obl.semantics_model == SMTLIB2_RAW_V1.model_id
        assert obl.target_profile == SMT2_RAW_TARGET_PROFILE
        assert is_raw_smt2_obligation(obl)

    # Raw passthroughs must fail loud on Lean encoder and roundtrip_validate,
    # and record a lossy I9 translation under check(..., discipline="roundtrip")
    with pytest.raises(UnsupportedTermError):
        to_lean_theorem(res.obligations[0])
    with pytest.raises(OpaqueTermError):
        roundtrip_validate(res.obligations[0])

    store = ContentStore(tmp_path / ".uvil")
    ledger = Ledger(tmp_path / ".uvil" / "ledger.jsonl")
    for proc in res.procedures.values():
        store.put_artifact(proc.program)
        store.put_artifact(proc.spec)
        for obl in proc.obligations:
            store.put_artifact(obl)

    # Tampered raw script must fail SHA-256 verification
    with pytest.raises(ValueError, match="hash mismatch"):
        resolve_raw_smt2_script(
            res.obligations[0],
            raw_scripts={res.obligations[0].program_ref: "(assert false)\n"},
        )

    raw_scripts = collect_raw_scripts(res)
    first = check_incremental(
        res.obligations,
        store,
        ledger,
        backend="z3",
        discipline="roundtrip",
        raw_scripts=raw_scripts,
    )
    assert len(first.result.translations) == 2
    assert all(t.soundness_discipline == "lossy" for t in first.result.translations)
    assert len(first.recomputed) == 2
    assert len(first.reused) == 0
    assert [o.status for o in first.result.obligations] == ["discharged", "refuted"]

    # Second incremental run resolves from CAS & reuses the discharged raw VC
    second = check_incremental(res.obligations, store, ledger, backend="z3", discipline="roundtrip")
    assert first.result.run is not None
    assert len(second.reused) == 1
    assert len(second.recomputed) == 1
    assert second.reused == [artifact_id(res.obligations[0])]


def test_session_disallow_raw_fails_loud_with_semantic_mismatch() -> None:
    src = "(declare-fun f (Int) Int)\n(declare-const x Int)\n(assert (not (= (f x) 0)))\n"
    res = import_smt2_session(src, filename="uf.smt2", allow_raw=False)
    assert not res.ok
    assert res.diagnostics[0].kind == "semantic-mismatch"


def test_import_vc_source_directory_and_cli(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    vc_dir = tmp_path / "vcs"
    vc_dir.mkdir()
    (vc_dir / "q1.smt2").write_text(
        "(declare-fun f (Int) Int)\n"
        "(declare-const x Int)\n"
        "(assert (= x 1))\n"
        "(assert (not (= (f x) (f 1))))\n"
        "(check-sat)\n",
        encoding="utf-8",
    )
    (vc_dir / "q2.smt2").write_text(
        "(declare-const a Int)\n(assert (> a 0))\n(assert (not (>= a 1)))\n(check-sat)\n",
        encoding="utf-8",
    )
    imp = import_vc_source(vc_dir)
    assert imp.ok
    assert len(imp.obligations) == 2

    assert runner.invoke(app, ["init"]).exit_code == 0
    cli_imp = runner.invoke(app, ["import-vc", str(vc_dir), "--json"])
    assert cli_imp.exit_code == 0, cli_imp.output
    assert "model:smtlib2-raw.v1" in cli_imp.output
    assert "model:smtlib2.v1" in cli_imp.output


@pytest.mark.skipif(not DAFNY_ON_PATH, reason="Dafny not installed (skip-if-absent)")
def test_dafny_prover_log_ingests_previously_out_of_subset_programs() -> None:
    frontend = DafnyFrontend()
    assert frontend.version() == PINNED_DAFNY

    for fname in ("divmod_const.dfy", "seq_append.dfy", "array_sum.dfy"):
        res = frontend.extract_vcs(DAFNY_DIR / fname, allow_raw=True)
        assert res.ok, (fname, [d.native_message for d in res.diagnostics])
        assert res.obligations, fname
        chk = check(res.obligations, backend="z3", raw_scripts=collect_raw_scripts(res))
        assert [o.status for o in chk.obligations] == ["discharged"] * len(res.obligations), fname
