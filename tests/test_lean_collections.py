"""Lean 4 attestation tests for `(Array Int Int)` and sound `(Seq Int)` via `by grind`."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

from tests.fixtures import make_obligation
from uvil.adapters.boogie.lower import import_module
from uvil.adapters.lean.encode import UnsupportedTermError, to_lean_theorem
from uvil.artifacts import Obligation
from uvil.artifacts.terms import (
    Term,
    const,
    t_add,
    t_eq,
    t_ge,
    t_implies,
    t_select,
    t_store,
    var,
)
from uvil.check.attest import replay_proof
from uvil.check.core import check
from uvil.check.lean import check_lean, record_lean
from uvil.ledger import Ledger
from uvil.store import ContentStore

REPO_ROOT = Path(__file__).resolve().parent.parent
LEAN_AVAILABLE = (
    shutil.which("lean") is not None
    or (
        Path.home() / ".elan" / "bin" / ("lean.exe" if sys.platform == "win32" else "lean")
    ).exists()
)


def _coll_obl(
    goal: Term, context: list[Term] | None = None, *, var_sorts: dict[str, str]
) -> Obligation:
    base = make_obligation()
    return base.model_copy(
        update={
            "theories": [
                "uvil.core.int@1",
                "uvil.core.bool@1",
                "uvil.core.array@1",
                "uvil.core.seq@1",
            ],
            "sequent": base.sequent.model_copy(
                update={"context": context or [], "goal": goal, "var_sorts": var_sorts}
            ),
        }
    )


def test_array_store_select_encoding_avoids_binder_collision() -> None:
    # A user variable named `_k` must not collide with the generated `store` lambda binder
    obl = _coll_obl(
        t_eq(t_select(t_store(var("a"), var("_k"), const(7)), var("_k")), const(7)),
        var_sorts={"a": "(Array Int Int)", "_k": "Int"},
    )
    thm = to_lean_theorem(obl)
    assert "(fun _k1 =>" in thm
    assert thm.endswith(":= by grind")

    # Wrong argument sort fails loud
    bad = _coll_obl(
        t_eq(t_select(var("x"), const(0)), const(0)),
        var_sorts={"x": "Int"},
    )
    with pytest.raises(UnsupportedTermError):
        to_lean_theorem(bad)


@pytest.mark.skipif(not LEAN_AVAILABLE, reason="Lean 4 not installed (skip-if-absent)")
def test_live_lean4_arrays_and_sequences_attest_and_reject_oob(tmp_path: Path) -> None:
    bpl = (REPO_ROOT / "corpora" / "boogie" / "array_store_select.bpl").read_text(encoding="utf-8")
    imp = import_module(bpl, "array_store_select.bpl")
    assert imp.ok

    # Array + linear arithmetic combination
    arr_arith = _coll_obl(
        t_eq(
            t_select(
                t_store(var("a"), var("i"), t_add(t_select(var("a"), var("i")), const(1))), var("i")
            ),
            t_add(t_select(var("a"), var("i")), const(1)),
        ),
        context=[t_ge(t_select(var("a"), var("i")), const(0))],
        var_sorts={"a": "(Array Int Int)", "i": "Int"},
    )

    # Sequence constructors + length + sound in-bounds nth
    seq_len_obl = _coll_obl(
        t_eq(
            Term(
                op="seq.len",
                args=[Term(op="seq.cons", args=[const(5), Term(op="seq.empty", args=[])])],
            ),
            const(1),
        ),
        var_sorts={},
    )
    seq_nth_inbounds = _coll_obl(
        t_eq(
            Term(
                op="seq.nth",
                args=[Term(op="seq.cons", args=[var("x"), var("s")]), const(0)],
            ),
            var("x"),
        ),
        var_sorts={"x": "Int", "s": "(Seq Int)"},
    )

    seq_bpl = import_module(
        (REPO_ROOT / "corpora" / "boogie" / "seq_ops.bpl").read_text(encoding="utf-8"),
        "seq_ops.bpl",
    )
    seq_len_bpl = [
        o
        for proc in seq_bpl.procedures.values()
        for o in proc.obligations
        if proc.name != "seq_nth_nonneg"
    ]

    smt_obls = [*imp.obligations, *seq_len_bpl, arr_arith]
    smt_chk = check(smt_obls, backend="z3")
    assert all(o.status == "discharged" for o in smt_chk.obligations)

    obls = [*smt_obls, seq_len_obl, seq_nth_inbounds]
    lean_chk = check_lean(obls)
    assert len(lean_chk.proofs) == len(obls), [d.native_message for d in lean_chk.diagnostics]
    assert all(o.status == "discharged" for o in lean_chk.obligations)

    store = ContentStore(tmp_path / ".uvil")
    ledger = Ledger(tmp_path / ".uvil" / "ledger.jsonl")
    refs = record_lean(lean_chk, store, ledger)
    proof_ref = next(r for r in refs if r.startswith("uvil:proof@"))
    assert replay_proof(proof_ref, state=tmp_path / ".uvil").passed

    # Soundness negative test (R1): out-of-bounds seq.nth on empty list MUST NOT verify!
    oob = _coll_obl(
        t_eq(Term(op="seq.nth", args=[Term(op="seq.empty", args=[]), const(0)]), const(0)),
        var_sorts={},
    )
    oob_res = check_lean([oob])
    assert oob_res.obligations[0].status == "open"
    assert not oob_res.proofs
    assert oob_res.diagnostics[0].kind == "unproved"

    # Also test seq implication over variables
    seq_mono = _coll_obl(
        t_implies(
            t_ge(Term(op="seq.len", args=[var("s")]), const(0)),
            t_ge(
                Term(op="seq.len", args=[Term(op="seq.cons", args=[const(1), var("s")])]), const(1)
            ),
        ),
        var_sorts={"s": "(Seq Int)"},
    )
    assert len(check_lean([seq_mono]).proofs) == 1
