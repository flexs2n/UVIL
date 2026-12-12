"""Fixed-width BitVec theory tests across terms, SMT, roundtrip, Z3, and Lean 4 bv_decide."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from tests.fixtures import make_obligation
from uvil.adapters.lean.beq import statement_equivalence
from uvil.adapters.lean.encode import UnsupportedTermError, lean_statement, to_lean_theorem
from uvil.adapters.smt.cex import parse_model_valuation, term_model_value
from uvil.adapters.smt.import_smt2 import import_smt2
from uvil.adapters.smt.roundtrip import roundtrip_validate
from uvil.artifacts import Obligation
from uvil.artifacts.terms import (
    Term,
    bvconst,
    const,
    t_and,
    t_bvadd,
    t_bvand,
    t_bvashr,
    t_bvlshr,
    t_bvmul,
    t_bvneg,
    t_bvnot,
    t_bvor,
    t_bvsdiv,
    t_bvsge,
    t_bvsgt,
    t_bvshl,
    t_bvsle,
    t_bvslt,
    t_bvsrem,
    t_bvsub,
    t_bvudiv,
    t_bvuge,
    t_bvugt,
    t_bvule,
    t_bvult,
    t_bvurem,
    t_bvxor,
    t_eq,
    t_implies,
    t_neq,
    to_smt,
    var,
)
from uvil.check.core import check
from uvil.check.lean import check_lean

LEAN_AVAILABLE = (
    shutil.which("lean") is not None
    or (
        Path.home() / ".elan" / "bin" / ("lean.exe" if sys.platform == "win32" else "lean")
    ).exists()
)


def _bv_obl(
    goal: Term,
    context: list[Term] | None = None,
    var_sorts: dict[str, str] | None = None,
) -> Obligation:
    base = make_obligation()
    return base.model_copy(
        update={
            "theories": ["uvil.core.bool@1", "uvil.core.bitvec@1"],
            "sequent": base.sequent.model_copy(
                update={
                    "context": context or [],
                    "goal": goal,
                    "var_sorts": var_sorts or {"x": "(_ BitVec 32)", "y": "(_ BitVec 32)"},
                }
            ),
        }
    )


def test_bitvec_terms_and_roundtrip_all_ops() -> None:
    x, y = var("x"), var("y")
    c0, c1 = bvconst(0, 32), bvconst(1, 32)
    assert to_smt(bvconst(-1, 8)) == "(_ bv255 8)"
    assert to_smt(t_bvadd(x, y)) == "(bvadd x y)"

    arith_ops = t_eq(
        t_bvadd(
            t_bvsub(t_bvmul(x, c1), t_bvneg(y)),
            t_bvudiv(t_bvurem(x, bvconst(3, 32)), bvconst(2, 32)),
        ),
        t_bvadd(
            t_bvsdiv(t_bvsrem(x, bvconst(5, 32)), bvconst(2, 32)),
            t_bvashr(t_bvlshr(t_bvshl(t_bvnot(t_bvxor(t_bvand(x, y), t_bvor(x, c0))), c1), c1), c1),
        ),
    )
    rel_ops = t_and(
        t_bvult(x, y),
        t_bvule(x, y),
        t_bvugt(x, y),
        t_bvuge(x, y),
        t_bvslt(x, y),
        t_bvsle(x, y),
        t_bvsgt(x, y),
        t_bvsge(x, y),
    )
    obl = _bv_obl(t_implies(rel_ops, arith_ops))
    rt = roundtrip_validate(obl)
    assert rt.lossless, rt.divergences


def test_bitvec_smt2_import_z3_wraparound_and_cex_parsing() -> None:
    # 8-bit unsigned wraparound: x + 1 < x holds iff x == 255
    smt_refutable = """
(declare-const x (_ BitVec 8))
(assert (not (bvult x (bvadd x (_ bv1 8)))))
"""
    imp = import_smt2(smt_refutable, "bv_wrap.smt2")
    assert imp.ok, [d.native_message for d in imp.diagnostics]
    obl = imp.obligations[0]
    assert "uvil.core.bitvec@1" in obl.theories

    chk = check([obl], backend="z3")
    assert chk.obligations[0].status == "refuted"
    assert len(chk.counterexamples) == 1
    assert chk.counterexamples[0].valuation == {"x": bvconst(255, 8)}

    parsed = parse_model_valuation(
        "(model\n"
        "  (define-fun a () (_ BitVec 8) #xff)\n"
        "  (define-fun b () (_ BitVec 4) #b0101)\n"
        "  (define-fun c () (_ BitVec 16) (_ bv42 16))\n"
        ")"
    )
    assert parsed == {"a": bvconst(255, 8), "b": bvconst(5, 4), "c": bvconst(42, 16)}
    assert term_model_value(parsed["a"]) == "255#8"


def test_bitvec_lean_encoding_and_mixed_int_fails_loud() -> None:
    x, y = var("x"), var("y")
    obl = _bv_obl(t_eq(t_bvxor(t_bvxor(x, y), y), x))
    thm = to_lean_theorem(obl)
    assert thm.startswith("import Std.Tactic.BVDecide")
    assert thm.endswith(":= by bv_decide")

    # Mixing BitVec and Int arithmetic must fail loud
    mixed = _bv_obl(
        t_and(t_eq(x, x), t_eq(var("k"), const(0))),
        var_sorts={"x": "(_ BitVec 32)", "k": "Int"},
    )
    with pytest.raises(UnsupportedTermError, match="mixing BitVec"):
        to_lean_theorem(mixed)


@pytest.mark.skipif(not LEAN_AVAILABLE, reason="Lean 4 not installed (skip-if-absent)")
def test_bitvec_live_lean4_bv_decide_attest_and_beq() -> None:
    x, y = var("x"), var("y")
    obl_xor = _bv_obl(t_eq(t_bvxor(t_bvxor(x, y), y), x))
    obl_wrap = _bv_obl(
        t_implies(
            t_neq(x, bvconst(255, 8)),
            t_bvult(x, t_bvadd(x, bvconst(1, 8))),
        ),
        var_sorts={"x": "(_ BitVec 8)"},
    )
    obl_signed = _bv_obl(
        t_bvsle(bvconst(-5, 8), bvconst(3, 8)),
        var_sorts={"x": "(_ BitVec 8)"},
    )

    lean_res = check_lean([obl_xor, obl_wrap, obl_signed], beq=True)
    assert len(lean_res.proofs) == 3, [d.native_message for d in lean_res.diagnostics]
    assert all(o.status == "discharged" for o in lean_res.obligations)
    assert all(e.soundness_discipline == "kernel-checked" for e in lean_res.evidence)

    # Faithful non-identical reformulation passes BEq via bv_decide
    stmt_faithful = "∀ (x : BitVec 32) (y : BitVec 32), (x = ((x ^^^ y) ^^^ y))"
    assert lean_statement(obl_xor).startswith("∀ (x : BitVec 32) (y : BitVec 32),")
    tr_ok = statement_equivalence(obl_xor, stmt_faithful)
    assert tr_ok.soundness_discipline == "kernel-checked"

    # Unfaithful BitVec drift is rejected as lossy
    tr_bad = statement_equivalence(obl_xor, "∀ (x : BitVec 32) (y : BitVec 32), (x = y)")
    assert tr_bad.soundness_discipline == "lossy"
