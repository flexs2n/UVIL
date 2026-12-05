"""C3 fragment-extension tests: bounded quantifiers over Int ranges
(ADR 0012 §5; PLAN_C_SOUNDCORE.md C3).

- the encoder accepts bounded `forall` (`L <= i && i < U ==> P`) with constant
  Int range bounds and renders omega-decidable theorems (live kernel verifies);
- BOUNDED `exists`, VARIABLE range bounds, UNBOUNDED quantifiers, and malformed
  range shapes keep failing LOUD (measured omega boundaries preserved without
  approximation).

The SMT arm needs no extension: `to_smt` already renders quantifiers and
the pinned z3 decides bounded linear ranges (the encoder guards - not the
SMT rendering - were the bottleneck).
"""

from __future__ import annotations

import pytest

from tests.fixtures import make_obligation
from uvil.adapters.lean.backend import LeanBackend, LeanNotInstalled
from uvil.adapters.lean.encode import UnsupportedTermError, lean_statement, to_lean_theorem
from uvil.artifacts import Obligation
from uvil.artifacts.terms import Term, const, var

LEAN_AVAILABLE = True
try:
    LeanBackend()
except LeanNotInstalled:
    LEAN_AVAILABLE = False

requires_lean = pytest.mark.skipif(not LEAN_AVAILABLE, reason="lean not installed (elan absent)")


def _quant_obl(quantifier: str, body: Term) -> Obligation:
    base = make_obligation()
    return base.model_copy(
        update={
            "sequent": base.sequent.model_copy(
                update={
                    "context": [],
                    "goal": Term(
                        op=quantifier,
                        args=["i", "Int", body],
                    ),
                }
            )
        }
    )


def _bounded_forall(conclusion: Term) -> Term:
    # forall i: 0 <= i && i < 10 ==> conclusion(i)
    guard = Term(
        op="and",
        args=[
            Term(op="le", args=[const(0), var("i")]),
            Term(op="lt", args=[var("i"), const(10)]),
        ],
    )
    return Term(op="implies", args=[guard, conclusion])


def _bounded_exists(conclusion: Term) -> Term:
    return Term(
        op="and",
        args=[
            Term(op="le", args=[const(0), var("i")]),
            Term(op="lt", args=[var("i"), const(10)]),
            conclusion,
        ],
    )


def _var_bounded_forall() -> Term:
    # forall i: n <= i && i < n + 5 ==> i >= n  (variable bounds)
    guard = Term(
        op="and",
        args=[
            Term(op="ge", args=[var("i"), var("n")]),
            Term(op="lt", args=[var("i"), Term(op="add", args=[var("n"), const(5)])]),
        ],
    )
    return Term(op="implies", args=[guard, Term(op="ge", args=[var("i"), var("n")])])


def test_bounded_forall_renders_range_guards() -> None:
    obl = _quant_obl("forall", _bounded_forall(Term(op="ge", args=[var("i"), const(0)])))
    statement = lean_statement(obl)
    assert "∀ (i : Int)" in statement or "∀ i : Int" in statement
    assert "≤" in statement and "→" in statement
    assert to_lean_theorem(obl).endswith(":= by omega")


def test_bounded_exists_is_a_measured_omega_boundary() -> None:
    # live-kernel finding (2026-09-14): `(∃ i, 0 ≤ i ∧ i < 10 ∧ i = 3)` is
    # omega-invisible ("no usable constraints found") - bounded exists stays
    # unsupported (fail loud, discovery pin); the single-comparison ∃ shape
    # keeps working
    with pytest.raises(UnsupportedTermError, match="BOUNDED"):
        to_lean_theorem(
            _quant_obl("exists", _bounded_exists(Term(op="eq", args=[var("i"), const(3)])))
        )


def test_variable_bounds_are_a_measured_omega_boundary() -> None:
    # live-kernel finding (2026-09-14): inside a nested quantifier, omega
    # reports "no usable constraints found" for VARIABLE bounds - they stay
    # unsupported (fail loud), never approximated
    with pytest.raises(UnsupportedTermError):
        to_lean_theorem(_quant_obl("forall", _var_bounded_forall()))


def test_unbounded_quantifier_still_fails_loud() -> None:
    # the discovery pin preserved: a bare implication spine (no bounds)
    body = Term(
        op="implies",
        args=[Term(op="ge", args=[var("i"), const(0)]), Term(op="ge", args=[var("i"), const(0)])],
    )
    with pytest.raises(UnsupportedTermError, match="BOUNDED"):
        to_lean_theorem(_quant_obl("forall", body))


def test_one_sided_range_still_fails_loud() -> None:
    # only a lower bound: not a bounded range - fail loud, never approximate
    guard = Term(op="le", args=[const(0), var("i")])
    body = Term(op="implies", args=[guard, Term(op="ge", args=[var("i"), const(0)])])
    with pytest.raises(UnsupportedTermError):
        to_lean_theorem(_quant_obl("forall", body))


def test_garbage_guard_shape_still_fails_loud() -> None:
    # a non-comparison conjunct in the guard is not a bounded range
    body = Term(
        op="implies",
        args=[
            Term(op="eq", args=[var("i"), var("i")]),
            Term(op="ge", args=[var("i"), const(0)]),
        ],
    )
    del body
    quant = Term(
        op="forall",
        args=[
            "i",
            "Int",
            Term(
                op="implies",
                args=[
                    Term(
                        op="and",
                        args=[
                            Term(
                                op="add",
                                args=[var("i"), const(1)],
                            ),
                            Term(op="ge", args=[var("i"), const(0)]),
                        ],
                    ),
                    Term(op="ge", args=[var("i"), const(0)]),
                ],
            ),
        ],
    )
    with pytest.raises(UnsupportedTermError):
        to_lean_theorem(_quant_obl("forall", quant.args[2]))  # type: ignore[arg-type]


@requires_lean
def test_bounded_quantifier_theorems_kernel_attest() -> None:
    # goal-position bounded forall + a HYPOTHESIS-position bounded forall
    # feeding a comparison goal (both constant-bounded)
    theorems = [
        to_lean_theorem(
            _quant_obl("forall", _bounded_forall(Term(op="ge", args=[var("i"), const(0)])))
        ),
        to_lean_theorem(_hypothesis_position_obl()),
    ]
    verdicts = LeanBackend().check_batch(theorems)
    assert all(v.status == "attested" for v in verdicts), [v.native_output for v in verdicts]


def _hypothesis_position_obl() -> Obligation:
    # context: forall i: 0 <= i && i < 10 ==> i * 1 >= 0 ; goal: 1 >= 0
    base = make_obligation()
    hypothesis = Term(
        op="forall",
        args=[
            "i",
            "Int",
            Term(
                op="implies",
                args=[
                    Term(
                        op="and",
                        args=[
                            Term(op="le", args=[const(0), var("i")]),
                            Term(op="lt", args=[var("i"), const(10)]),
                        ],
                    ),
                    Term(
                        op="ge",
                        args=[
                            Term(op="mul", args=[var("i"), const(1)]),
                            const(0),
                        ],
                    ),
                ],
            ),
        ],
    )
    return base.model_copy(
        update={
            "sequent": base.sequent.model_copy(
                update={"context": [hypothesis], "goal": Term(op="ge", args=[const(1), const(0)])}
            )
        }
    )
