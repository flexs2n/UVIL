"""Tests for source-level counterexample back-mapping and Dafny/Verus symbol recovery."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.fixtures import make_obligation
from uvil.adapters.boogie.dafny import PINNED_DAFNY, DafnyFrontend
from uvil.adapters.smt.cex import build_counterexample, parse_model_valuation
from uvil.adapters.smt.session import import_smt2_session
from uvil.adapters.smt.source_map import (
    backmap_valuation,
    demangle_symbol,
    extract_smt2_source_hints,
    is_internal_verifier_symbol,
    parse_dafny_diagnostics,
    parse_dafny_mv,
)
from uvil.artifacts.terms import const

REPO_ROOT = Path(__file__).resolve().parent.parent
DAFNY_DIR = REPO_ROOT / "corpora" / "dafny"
DAFNY_ON_PATH = shutil.which("dafny") is not None


def test_internal_symbol_detection_and_demangling() -> None:
    assert is_internal_verifier_symbol("$Heap")
    assert is_internal_verifier_symbol("ControlFlow")
    assert is_internal_verifier_symbol("|fuel%f|")
    assert is_internal_verifier_symbol("T@U!val!0")
    assert not is_internal_verifier_symbol("|len2#0|")
    assert not is_internal_verifier_symbol("x")

    assert demangle_symbol("|a#0|") == "a"
    assert demangle_symbol("|len2#0@1|") == "len2"
    assert demangle_symbol("x@3") == "x"
    assert demangle_symbol("idx~2") == "idx"
    assert demangle_symbol("res@") == "res"
    assert demangle_symbol("plain_var") == "plain_var"


def test_backmap_valuation_collision_safety_and_fallback() -> None:
    # Distinct values across SSA versions must NOT collide and silently drop a binding
    val_distinct = {"x@0": const(1), "x@1": const(2), "$Heap": const(99)}
    cleaned, mapping = backmap_valuation(val_distinct)
    assert cleaned == {"x@0": const(1), "x@1": const(2)}
    assert "$Heap" not in cleaned
    assert mapping == {}

    # Identical values across SSA versions collapse cleanly to the source name
    val_same = {"|a#0|": const(5), "|a#0@1|": const(5), "ControlFlow": const(-1)}
    cleaned_same, mapping_same = backmap_valuation(val_same)
    assert cleaned_same == {"a": const(5)}
    assert mapping_same == {"|a#0|": "a", "|a#0@1|": "a"}

    # All-internal valuation falls back to unquoted raw keys so witness is never emptied
    only_internal = {"$Heap": const(0), "|fuel%1|": const(1)}
    fallback, _ = backmap_valuation(only_internal)
    assert fallback == {"$Heap": const(0), "fuel%1": const(1)}


def test_cex_parses_quoted_symbols_and_backmaps_raw_obligations() -> None:
    model_text = """
(model
  (define-fun |len2#0| () Int 5)
  (define-fun |cap#0| () Int 4)
  (define-fun $FunctionContextHeight () Int 0)
  (define-fun ControlFlow () Int (- 1))
)
"""
    raw_parsed = parse_model_valuation(model_text)
    assert raw_parsed["|len2#0|"] == const(5)
    assert raw_parsed["|cap#0|"] == const(4)

    smt = (
        "(declare-const |len2#0| Int)\n"
        "(declare-const |cap#0| Int)\n"
        "(assert (not (<= |len2#0| |cap#0|)))\n"
    )
    imp = import_smt2_session(smt, "step.smt2")
    assert imp.ok
    cex = build_counterexample(imp.obligations[0], model_text)
    assert cex.valuation == {"len2": const(5), "cap": const(4)}
    assert cex.backend_witness is not None
    assert "|len2#0|" in cex.backend_witness.payload

    # Plain core-AST obligation with clean names stays untouched
    core_obl = make_obligation()
    core_cex = build_counterexample(core_obl, "(model (define-fun x () Int 3))")
    assert core_cex.valuation == {"x": const(3)}


def test_parse_dafny_diagnostics_mv_and_smt2_hints() -> None:
    cli_out = "foo.dfy(14,10): Error: assertion might not hold\nDafny program verifier finished\n"
    diags = parse_dafny_diagnostics(cli_out)
    assert len(diags) == 1
    assert (diags[0].file, diags[0].line, diags[0].col) == ("foo.dfy", 14, 10)
    assert "assertion might not hold" in diags[0].message

    mv_text = """*** MODEL
$Heap -> T@U!val!1
$FunctionContextHeight -> 0
a#0 -> (- 2)
b#0 -> 7
flag#0 -> true
*** END_MODEL
"""
    mv = parse_dafny_mv(mv_text)
    assert mv == {"a": const(-2), "b": const(7), "flag": const(True)}

    verus_smt = "; Function-Def clamp_pos\n; src/lib.rs:42\n(declare-const x~0 Int)\n"
    hints = extract_smt2_source_hints(verus_smt)
    assert hints.procedure == "clamp_pos"
    assert hints.file == "src/lib.rs"
    assert hints.line == 42


@pytest.mark.skipif(not DAFNY_ON_PATH, reason="Dafny not installed (skip-if-absent)")
def test_dafny_prover_log_with_hints_preserves_source_names_and_line() -> None:
    frontend = DafnyFrontend()
    assert frontend.version() == PINNED_DAFNY

    smt2_text, errors, mv = frontend.dump_prover_log_with_hints(DAFNY_DIR / "refutable_bound.dfy")
    assert "|a#0|" in smt2_text
    assert "|b#0|" in smt2_text
    assert errors and errors[0].line == 4
    assert mv == {"a": const(0), "b": const(0)}
