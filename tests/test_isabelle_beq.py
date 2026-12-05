"""HOL BEq statement-equivalence probe tests (ADR 0012 §6 groundwork).

Mirror of test_lean_beq.py against the pinned Isabelle2025 kernel
(skip-if-absent; hard-error on a present-but-mismatched bundle per ADR
0002). The generated HOL twin passes BY CONSTRUCTION (the plumbing probe's
documented caveat, ADR 0011); a subtly wrong statement must come back
`lossy`, never kernel-checked.
"""

from __future__ import annotations

import pytest

from tests.fixtures import make_obligation
from uvil.adapters.isabelle.backend import IsabelleBackend, IsabelleNotInstalled
from uvil.adapters.isabelle.beq import beq_theorem_name, statement_equivalence
from uvil.adapters.isabelle.encode import hol_statement
from uvil.artifacts import artifact_id

ISABELLE_AVAILABLE = True
try:
    IsabelleBackend()
except IsabelleNotInstalled:
    ISABELLE_AVAILABLE = False
except Exception:
    raise  # version mismatch and anything else: hard error (ADR 0002)

requires_isabelle = pytest.mark.skipif(
    not ISABELLE_AVAILABLE, reason="isabelle not installed (bundle absent)"
)


@requires_isabelle
def test_generated_statement_is_kernel_checked() -> None:
    obl = make_obligation()
    statement, _tactic = hol_statement(obl)
    translation = statement_equivalence(obl, statement)
    assert translation.soundness_discipline == "kernel-checked"
    assert translation.source_kind == "obligation"
    assert translation.target_kind == "isabelle-hol-statement"
    assert translation.residuals.dropped_fragments == []
    assert translation.source_artifact == artifact_id(obl)


@requires_isabelle
def test_wrong_statement_is_lossy() -> None:
    # the key soundness guard: a drifted claim must come back lossy,
    # never kernel-checked (the G2-guard analogue for the HOL chain)
    obl = make_obligation()
    statement, _tactic = hol_statement(obl)
    wrong = statement.replace("(len + 1)", "(len + 2)")
    assert wrong != statement  # the drift is real
    translation = statement_equivalence(obl, wrong)
    assert translation.soundness_discipline == "lossy"
    assert translation.residuals.dropped_fragments
    assert wrong in translation.residuals.dropped_fragments  # verbatim statement kept
    assert translation.notes is not None and "not faithful" in translation.notes


@requires_isabelle
def test_garbage_statement_is_lossy() -> None:
    translation = statement_equivalence(make_obligation(), "theorem nonsense: \\<And>x. False")
    assert translation.soundness_discipline == "lossy"


def test_beq_theorem_name_binds_statement_content() -> None:
    obl = make_obligation()
    a = beq_theorem_name(obl, "x \\<ge> 0")
    b = beq_theorem_name(obl, "x \\<ge> 1")
    assert a != b
    assert beq_theorem_name(obl, "x \\<ge> 0") == a  # stable
    assert a.startswith("uvil_hol_beq_")


@requires_isabelle
def test_probe_accepts_logically_equivalent_statement_text() -> None:
    # a differently-phrased but equivalent claim must still come back
    # kernel-checked (the interface accepts any statement text)
    obl = make_obligation()
    equivalent = (
        "\\<And>cap::int. \\<And>len::int. (cap \\<ge> 0 \\<longrightarrow> len \\<le> cap"
        " \\<longrightarrow> len < cap \\<longrightarrow> cap \\<ge> len + 1)"
    )
    translation = statement_equivalence(obl, equivalent)
    assert translation.soundness_discipline == "kernel-checked"
