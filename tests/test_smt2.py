"""Direct SMT-LIB v2 query ingestion (`import_smt2`) and CLI dispatch tests."""

from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from uvil.adapters.smt.encode import encode_assertions
from uvil.adapters.smt.import_smt2 import SMT2_TARGET_PROFILE, import_smt2
from uvil.adapters.smt.roundtrip import roundtrip_validate
from uvil.check.core import check
from uvil.cli import app
from uvil.semmodels.registry import SMTLIB2_V1

runner = CliRunner()


def test_import_smt2_vc_negated_goal_roundtrips_and_discharges() -> None:
    src = """
(set-logic ALL)
(declare-const x Int)
(declare-const flag Bool)
(assert (>= x 0))
(assert (=> flag (> (+ x 1) 0)))
(assert (not (=> flag (> x (- 1)))))
(check-sat)
"""
    res = import_smt2(src, filename="vc.smt2")
    assert res.ok
    (obl,) = res.obligations
    assert obl.semantics_model == SMTLIB2_V1.model_id
    assert obl.target_profile == SMT2_TARGET_PROFILE
    assert obl.sequent.var_sorts == {"flag": "Bool", "x": "Int"}
    assert "uvil.core.bool@1" in obl.theories
    assert "uvil.core.int@1" in obl.theories

    rt = roundtrip_validate(obl)
    assert rt.lossless, rt.divergences
    encoded = encode_assertions(obl)
    assert "(assert (>= x 0))" in encoded

    checked = check([obl], backend="z3")
    assert checked.obligations[0].status == "discharged"


def test_import_smt2_arrays_and_seqs() -> None:
    arr_src = """
(declare-const a (Array Int Int))
(declare-const i Int)
(assert (not (= (select (store a i 42) i) 42)))
"""
    res = import_smt2(arr_src, "arr.smt2")
    assert res.ok
    (obl,) = res.obligations
    assert obl.sequent.var_sorts["a"] == "(Array Int Int)"
    assert "uvil.core.array@1" in obl.theories
    assert check([obl], backend="z3").obligations[0].status == "discharged"


def test_import_smt2_non_negated_query_and_refutation() -> None:
    src = """
(declare-const x Int)
(assert (> x 0))
(assert (= x 0))
(check-sat)
"""
    res = import_smt2(src, filename="unsat_plain.smt2")
    assert res.ok
    checked = check(res.obligations, backend="z3")
    assert checked.obligations[0].status == "discharged"

    sat_src = """
(declare-const x Int)
(assert (>= x 0))
(assert (not (> x 5)))
(check-sat)
"""
    sat_res = import_smt2(sat_src, filename="sat_ce.smt2")
    assert sat_res.ok
    checked_sat = check(sat_res.obligations, backend="z3")
    assert checked_sat.obligations[0].status == "refuted"
    assert checked_sat.counterexamples[0].valuation is not None


def test_import_smt2_rejects_stateful_and_unmapped_constructs() -> None:
    stateful = """
(declare-const x Int)
(push 1)
(assert (> x 0))
(pop 1)
(check-sat)
"""
    r_state = import_smt2(stateful, "push.smt2")
    assert not r_state.ok
    assert r_state.diagnostics[0].kind == "parse"
    assert "stateful" in r_state.diagnostics[0].native_message

    multi_check = "(declare-const x Int)\n(assert (> x 0))\n(check-sat)\n(check-sat)\n"
    r_multi = import_smt2(multi_check, "multi.smt2")
    assert not r_multi.ok
    assert r_multi.diagnostics[0].kind == "parse"

    uf = "(declare-fun f (Int) Int)\n(declare-const x Int)\n(assert (> (f x) 0))\n"
    r_uf = import_smt2(uf, "uf.smt2")
    assert not r_uf.ok
    assert r_uf.diagnostics[0].kind == "semantic-mismatch"

    empty = "(set-logic ALL)\n(declare-const x Int)\n"
    r_empty = import_smt2(empty, "empty.smt2")
    assert not r_empty.ok
    assert r_empty.diagnostics[0].kind == "parse"


def test_cli_import_smt2_and_check_smt2(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    smt_file = tmp_path / "arith.smt2"
    smt_file.write_text(
        "(declare-const a Int)\n"
        "(declare-const b Int)\n"
        "(assert (>= a 0))\n"
        "(assert (>= b 0))\n"
        "(assert (not (= (+ a b) (+ b a))))\n"
        "(check-sat)\n",
        encoding="utf-8",
    )

    assert runner.invoke(app, ["init"]).exit_code == 0
    imp = runner.invoke(app, ["import-smt2", str(smt_file)])
    assert imp.exit_code == 0, imp.output
    assert "uvil:obligation@1:" in imp.output

    chk = runner.invoke(app, ["check", str(smt_file)])
    assert chk.exit_code == 0, chk.output
    assert "discharged=1" in chk.output

    lean_chk = runner.invoke(app, ["check-lean", str(smt_file)])
    assert lean_chk.exit_code == 0, lean_chk.output
