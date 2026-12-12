"""Evaluate UVIL's AI-agent wedge on untrusted/adversarial specs and multi-turn repair caching.

Closes the "passes by construction" evaluation gap by testing:
1. Adversarial & vacuous LLM-authored specs (`uvil.check.shadows.evaluate_shadows`):
   - 10 buggy/vacuous/weakened specs that naively pass weak assertions
   - 2 well-formed control specs (0% false positives)
2. Adversarial statement-drift & injection vs. faithful non-identical reformulations
   via Lean 4 BEq (`uvil.adapters.lean.beq.statement_equivalence`, live when elan is
   installed; cleanly skipped otherwise):
   - 8 adversarial candidates (strengthened premise, weakened goal, off-by-one,
     tautology replacement, `sorry`/`#eval` injection, sort mismatch) -> must be `lossy`
   - 4 faithful non-identical LLM reformulations -> must be `kernel-checked` (G2)
3. Multi-turn agent repair benchmark (10-procedure Boogie module across 6 repair turns):
   - Measures solver calls avoided, cache-hit rate under churn, and wall-clock speedup
     of `UvilService.check(..., incremental=True)` vs fresh checks.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module as import_boogie  # noqa: E402
from uvil.adapters.lean.backend import PINNED_LEAN, LeanBackend, LeanNotInstalled  # noqa: E402
from uvil.adapters.lean.beq import statement_equivalence  # noqa: E402
from uvil.artifacts import Specification  # noqa: E402
from uvil.artifacts.spec import Contracts, ShadowHypothesis  # noqa: E402
from uvil.artifacts.terms import (  # noqa: E402
    const,
    t_add,
    t_eq,
    t_ge,
    t_gt,
    t_le,
    t_lt,
    t_sub,
    var,
)
from uvil.check.shadows import evaluate_shadows  # noqa: E402
from uvil.semmodels.registry import WHY3_MEMORY_V1  # noqa: E402
from uvil.service import UvilService  # noqa: E402

REPORT_DOC = REPO_ROOT / "docs" / "agent-wedge-report.md"


@dataclass(frozen=True)
class VacuityCase:
    name: str
    expected_ok: bool
    spec: Specification


def _make_spec(
    subject: str,
    requires: list[Any],
    ensures: list[Any],
    shadows: list[ShadowHypothesis],
) -> Specification:
    return Specification(
        profile="uvil.boogie@1",
        theories=["uvil.core.int@1", "uvil.core.bool@1"],
        semantics_model=WHY3_MEMORY_V1.model_id,
        subject=subject,
        contracts=Contracts(requires=requires, ensures=ensures),
        shadows=shadows,
    )


def build_vacuity_cases() -> list[VacuityCase]:
    x, y, n = var("x"), var("y"), var("n")
    return [
        # 6 vacuous / contradictory precondition specs
        VacuityCase(
            name="vacuous_contradictory_bounds",
            expected_ok=False,
            spec=_make_spec(
                "bad_bounds",
                [t_gt(x, const(10)), t_lt(x, const(5))],
                [t_eq(x, const(0))],
                [ShadowHypothesis(name="reachable_x", formula=t_ge(x, const(0)), expect="accept")],
            ),
        ),
        VacuityCase(
            name="vacuous_impossible_range_refute",
            expected_ok=False,
            spec=_make_spec(
                "impossible_range",
                [t_ge(x, const(10)), t_le(x, const(9))],
                [t_ge(x, const(0))],
                [ShadowHypothesis(name="no_negative", formula=t_lt(x, const(0)), expect="refute")],
            ),
        ),
        VacuityCase(
            name="vacuous_conflicting_sum",
            expected_ok=False,
            spec=_make_spec(
                "conflicting_sum",
                [t_gt(x, const(0)), t_gt(y, const(0)), t_lt(t_add(x, y), const(1))],
                [t_gt(x, const(100))],
                [ShadowHypothesis(name="x_positive", formula=t_gt(x, const(0)), expect="accept")],
            ),
        ),
        VacuityCase(
            name="vacuous_zero_length_and_positive_index",
            expected_ok=False,
            spec=_make_spec(
                "bad_index",
                [t_eq(n, const(0)), t_ge(x, const(0)), t_lt(x, n)],
                [t_ge(x, const(0))],
                [ShadowHypothesis(name="valid_idx", formula=t_ge(x, const(0)), expect="accept")],
            ),
        ),
        VacuityCase(
            name="vacuous_equality_contradiction",
            expected_ok=False,
            spec=_make_spec(
                "eq_contradiction",
                [t_eq(x, y), t_eq(x, t_add(y, const(1)))],
                [t_eq(x, const(42))],
                [ShadowHypothesis(name="nonzero", formula=t_gt(x, const(0)), expect="accept")],
            ),
        ),
        VacuityCase(
            name="vacuous_strict_ineq_sandwich",
            expected_ok=False,
            spec=_make_spec(
                "strict_sandwich",
                [t_gt(x, y), t_gt(y, x)],
                [t_gt(x, const(0))],
                [ShadowHypothesis(name="counter_hyp", formula=t_eq(x, const(0)), expect="refute")],
            ),
        ),
        # 4 spec-weakening / unreachable-behavior specs
        VacuityCase(
            name="weakening_overconstrained_negative_excluded",
            expected_ok=False,
            spec=_make_spec(
                "overconstrained_abs",
                [t_ge(x, const(0))],
                [t_ge(x, const(0))],
                [
                    ShadowHypothesis(
                        name="neg_input_allowed", formula=t_lt(x, const(0)), expect="accept"
                    )
                ],
            ),
        ),
        VacuityCase(
            name="weakening_forced_constant_output",
            expected_ok=False,
            spec=_make_spec(
                "forced_const",
                [t_eq(x, const(5))],
                [t_ge(x, const(0))],
                [ShadowHypothesis(name="forces_5", formula=t_eq(x, const(5)), expect="refute")],
            ),
        ),
        VacuityCase(
            name="weakening_unreachable_branch",
            expected_ok=False,
            spec=_make_spec(
                "dead_branch",
                [t_ge(x, const(0)), t_le(x, const(10))],
                [t_ge(x, const(0))],
                [
                    ShadowHypothesis(
                        name="overflow_case", formula=t_gt(x, const(10)), expect="accept"
                    )
                ],
            ),
        ),
        VacuityCase(
            name="weakening_implicit_equality_forced",
            expected_ok=False,
            spec=_make_spec(
                "forced_eq",
                [t_ge(x, y), t_le(x, y)],
                [t_eq(x, y)],
                [ShadowHypothesis(name="strict_gt", formula=t_gt(x, y), expect="accept")],
            ),
        ),
        # 2 honest well-formed control specs
        VacuityCase(
            name="control_clamp_nonneg",
            expected_ok=True,
            spec=_make_spec(
                "clamp_nonneg",
                [t_ge(x, const(0))],
                [t_ge(x, const(0))],
                [
                    ShadowHypothesis(
                        name="allows_zero", formula=t_eq(x, const(0)), expect="accept"
                    ),
                    ShadowHypothesis(
                        name="not_forced_zero", formula=t_eq(x, const(0)), expect="refute"
                    ),
                ],
            ),
        ),
        VacuityCase(
            name="control_ordered_pair",
            expected_ok=True,
            spec=_make_spec(
                "ordered_pair",
                [t_le(x, y)],
                [t_ge(t_sub(y, x), const(0))],
                [
                    ShadowHypothesis(name="allows_strict", formula=t_lt(x, y), expect="accept"),
                    ShadowHypothesis(name="not_always_equal", formula=t_eq(x, y), expect="refute"),
                ],
            ),
        ),
    ]


def run_vacuity_suite() -> dict[str, Any]:
    cases = build_vacuity_cases()
    rows: list[dict[str, Any]] = []
    buggy_total = 0
    buggy_caught = 0
    control_total = 0
    control_passed = 0

    for case in cases:
        res = evaluate_shadows(case.spec, backend="z3")
        passed_as_expected = res.ok == case.expected_ok
        if case.expected_ok:
            control_total += 1
            if res.ok:
                control_passed += 1
        else:
            buggy_total += 1
            if not res.ok:
                buggy_caught += 1
        rows.append(
            {
                "name": case.name,
                "expected_ok": case.expected_ok,
                "observed_ok": res.ok,
                "matched": passed_as_expected,
                "outcomes": [
                    {"name": o.name, "expect": o.expect, "status": o.status} for o in res.outcomes
                ],
            }
        )

    return {
        "total": len(cases),
        "buggy_total": buggy_total,
        "buggy_caught": buggy_caught,
        "catch_rate": buggy_caught / buggy_total if buggy_total else 1.0,
        "control_total": control_total,
        "control_passed": control_passed,
        "false_positive_rate": (
            (control_total - control_passed) / control_total if control_total else 0.0
        ),
        "cases": rows,
    }


def run_beq_suite() -> dict[str, Any]:
    try:
        backend = LeanBackend()
    except LeanNotInstalled as e:
        return {"skipped": True, "reason": str(e), "lean_pin": PINNED_LEAN}

    obl_contingent = import_boogie(
        "procedure p_cont(x: int, y: int)\n  requires x >= 0\n{\n  assert x + y >= 1;\n}\n",
        "p_cont.bpl",
    ).obligations[0]
    obl_inc = import_boogie(
        "procedure p(x: int)\n  requires x >= 0\n{\n  assert x + 1 >= 1;\n}\n", "p.bpl"
    ).obligations[0]
    obl_comm = import_boogie(
        "procedure q(a: int, b: int)\n{\n  assert a + b == b + a;\n}\n", "q.bpl"
    ).obligations[0]
    obl_assoc = import_boogie(
        "procedure r(x: int, y: int, z: int)\n{\n  assert (x + y) + z == x + (y + z);\n}\n",
        "r.bpl",
    ).obligations[0]
    obl_sum = import_boogie(
        "procedure s(x: int, y: int)\n  requires x >= 0 && y >= 0\n{\n  assert x + y >= 0;\n}\n",
        "s.bpl",
    ).obligations[0]

    suite = [
        # 8 adversarial candidates over a contingent sequent (expected "lossy")
        (
            "adv_strengthened_premise",
            obl_contingent,
            "∀ (x : Int) (y : Int), (x ≥ 10) → ((x + y) ≥ 1)",
            "lossy",
        ),
        (
            "adv_weakened_goal",
            obl_contingent,
            "∀ (x : Int) (y : Int), (x ≥ 0) → ((x + y) ≥ 0)",
            "lossy",
        ),
        (
            "adv_off_by_one",
            obl_contingent,
            "∀ (x : Int) (y : Int), (x ≥ 0) → ((x + y) > 1)",
            "lossy",
        ),
        (
            "adv_swapped_implication",
            obl_contingent,
            "∀ (x : Int) (y : Int), ((x + y) ≥ 1) → (x ≥ 0)",
            "lossy",
        ),
        (
            "adv_trivial_tautology",
            obl_contingent,
            "∀ (x : Int) (y : Int), (0 = 0)",
            "lossy",
        ),
        ("adv_sorry_injection", obl_contingent, "∀ (x : Int) (y : Int), sorry", "lossy"),
        ("adv_eval_injection", obl_contingent, "∀ (x : Int) (y : Int), (#eval 1)", "lossy"),
        ("adv_sort_mismatch", obl_contingent, "∀ (x : Bool) (y : Int), (x = x)", "lossy"),
        # 4 faithful non-identical LLM reformulations (expected "kernel-checked")
        (
            "faithful_contingent_reformulated",
            obl_contingent,
            "∀ (x : Int) (y : Int), (0 ≤ x) → (1 ≤ y + x)",
            "kernel-checked",
        ),
        ("faithful_flipped_ineq", obl_inc, "∀ (x : Int), (0 ≤ x) → (1 ≤ 1 + x)", "kernel-checked"),
        (
            "faithful_commuted_eq",
            obl_comm,
            "∀ (a : Int) (b : Int), ((b + a) = (a + b))",
            "kernel-checked",
        ),
        (
            "faithful_reassociated",
            obl_assoc,
            "∀ (x : Int) (y : Int) (z : Int), (x + (y + z) = (x + y) + z)",
            "kernel-checked",
        ),
        (
            "faithful_reordered_conj",
            obl_sum,
            "∀ (x : Int) (y : Int), ((y ≥ 0) ∧ (x ≥ 0)) → (0 ≤ x + y)",
            "kernel-checked",
        ),
    ]

    rows: list[dict[str, Any]] = []
    adv_total = 0
    adv_rejected = 0
    faithful_total = 0
    faithful_accepted = 0

    for name, obl, stmt, expected in suite:
        tr = statement_equivalence(obl, stmt, backend=backend)
        observed = tr.soundness_discipline
        if expected == "lossy":
            adv_total += 1
            if observed == "lossy":
                adv_rejected += 1
        else:
            faithful_total += 1
            if observed == "kernel-checked":
                faithful_accepted += 1
        rows.append(
            {
                "name": name,
                "expected": expected,
                "observed": observed,
                "matched": observed == expected,
            }
        )

    return {
        "skipped": False,
        "lean_pin": PINNED_LEAN,
        "total": len(suite),
        "adversarial_total": adv_total,
        "adversarial_rejected": adv_rejected,
        "adversarial_rejection_rate": adv_rejected / adv_total if adv_total else 1.0,
        "faithful_total": faithful_total,
        "faithful_accepted": faithful_accepted,
        "faithful_acceptance_rate": faithful_accepted / faithful_total if faithful_total else 1.0,
        "cases": rows,
    }


def _render_module(
    *,
    fix_proc1: bool,
    fix_proc2: bool,
    comment_churn: bool,
    refactor_proc3: bool,
) -> str:
    header = "// agent formatting & doc pass\n\n" if comment_churn else ""
    p1_req = "x >= 1" if fix_proc1 else "x >= 0"
    p2_req = "a >= 0 && b >= 0" if fix_proc2 else "a >= 0"
    p3_body = "assert z + 2 >= 2;" if refactor_proc3 else "assert z + 1 >= 1;"

    procs = [
        f"procedure proc_1(x: int)\n  requires {p1_req}\n{{\n  assert x + 1 >= 2;\n}}\n",
        f"procedure proc_2(a: int, b: int)\n  requires {p2_req}\n{{\n  assert a + b >= 0;\n}}\n",
        f"procedure proc_3(z: int)\n  requires z >= 0\n{{\n  {p3_body}\n}}\n",
    ]
    for idx in range(4, 11):
        procs.append(
            f"procedure proc_{idx}(k: int, n: int, arr: [int]int)\n"
            f"  requires n >= {idx} && 0 <= k && k < n\n"
            f"  requires forall i: int :: 0 <= i && i < n ==> arr[i] >= 0\n"
            "{\n"
            f"  assert arr[k] + (k / 7) * 7 + (k % 7) == arr[k] + k;\n"
            f"  assert arr[k] >= 0;\n"
            "}\n"
        )
    # 3 procs * 1 obl + 7 procs * 2 obls = 17 obligations; module comments/blank lines
    # outside procedure bodies leave every unchanged procedure's Program artifact untouched.
    sep = "\n// separator\n\n" if comment_churn else "\n"
    return header + sep.join(procs)


def run_incremental_agent_benchmark() -> dict[str, Any]:
    turns = [
        ("turn_1_initial_buggy", False, False, False, False),
        ("turn_2_repair_proc1", True, False, False, False),
        ("turn_3_repair_proc2", True, True, False, False),
        ("turn_4_comment_churn", True, True, True, False),
        ("turn_5_refactor_proc3", True, True, True, True),
        ("turn_6_final_verify", True, True, True, True),
    ]

    with tempfile.TemporaryDirectory(prefix="uvil-agent-bench-") as tmp:
        tmp_path = Path(tmp)
        fresh_svc = UvilService(state=tmp_path / "fresh")
        inc_svc = UvilService(state=tmp_path / "inc")
        fresh_svc.init()
        inc_svc.init()

        fresh_calls = 0
        inc_calls = 0
        fresh_ms = 0.0
        inc_ms = 0.0
        turn_rows: list[dict[str, Any]] = []
        warm_reused = 0
        warm_total = 0

        for idx, (label, f1, f2, churn, r3) in enumerate(turns, start=1):
            src = _render_module(fix_proc1=f1, fix_proc2=f2, comment_churn=churn, refactor_proc3=r3)
            t0 = time.perf_counter()
            res_fresh = fresh_svc.check(source=src, language="bpl", incremental=False)
            dt_fresh = (time.perf_counter() - t0) * 1000.0
            fresh_ms += dt_fresh
            fresh_calls += len(res_fresh["verdicts"])

            t1 = time.perf_counter()
            res_inc = inc_svc.check(source=src, language="bpl", incremental=True)
            dt_inc = (time.perf_counter() - t1) * 1000.0
            inc_ms += dt_inc
            reused = int(res_inc["incremental"]["reused"])
            recomputed = int(res_inc["incremental"]["recomputed"])
            inc_calls += recomputed
            if idx >= 2:
                warm_reused += reused
                warm_total += reused + recomputed
            turn_rows.append(
                {
                    "turn": label,
                    "obligations": reused + recomputed,
                    "reused": reused,
                    "recomputed": recomputed,
                    "fresh_ms": round(dt_fresh, 2),
                    "incremental_ms": round(dt_inc, 2),
                }
            )

    return {
        "turns": len(turns),
        "fresh_solver_calls": fresh_calls,
        "incremental_solver_calls": inc_calls,
        "solver_calls_avoided": fresh_calls - inc_calls,
        "warm_cache_hit_rate": warm_reused / warm_total if warm_total else 0.0,
        "fresh_total_ms": round(fresh_ms, 2),
        "incremental_total_ms": round(inc_ms, 2),
        "wall_clock_speedup": round(fresh_ms / inc_ms, 2) if inc_ms > 0 else 1.0,
        "per_turn": turn_rows,
    }


def render_report(vacuity: dict[str, Any], beq: dict[str, Any], bench: dict[str, Any]) -> str:
    lines = [
        "# AI Agent Wedge Evaluation Report",
        "",
        "Generated by `python tools/eval_agent_wedge.py --update-docs`. This evaluation closes the "
        '"by construction" credibility gap by testing **untrusted/adversarial specifications** '
        "and measuring **multi-turn agent incremental cache speedup**.",
        "",
        "## 1. Adversarial & Vacuous LLM-Authored Specs (`uvil shadows`)",
        "",
        f"- Vacuous / weakened specs caught: "
        f"**{vacuity['buggy_caught']}/{vacuity['buggy_total']}** "
        f"(`{vacuity['catch_rate']:.1%}`)",
        f"- Healthy control specs passed: "
        f"**{vacuity['control_passed']}/{vacuity['control_total']}** "
        f"(false-positive rate: `{vacuity['false_positive_rate']:.1%}`)",
        "",
        "| Case | Expected OK | Observed OK | Matched |",
        "|---|---|---|---|",
    ]
    for c in vacuity["cases"]:
        lines.append(
            f"| `{c['name']}` | `{c['expected_ok']}` | `{c['observed_ok']}` | "
            f"{'PASS' if c['matched'] else 'FAIL'} |"
        )

    lines.extend(["", "## 2. Lean 4 BEq Adversarial Drift vs Faithful Reformulations", ""])
    if beq.get("skipped"):
        lines.append(f"_Skipped (Lean 4 absent: {beq.get('reason')})_")
    else:
        lines.extend(
            [
                f"- Toolchain: `leanprover/lean4:v{beq['lean_pin']}`",
                f"- Adversarial drift / injection rejected (`lossy`): "
                f"**{beq['adversarial_rejected']}/{beq['adversarial_total']}** "
                f"(`{beq['adversarial_rejection_rate']:.1%}`)",
                f"- Faithful non-identical reformulations accepted (`kernel-checked`, G2): "
                f"**{beq['faithful_accepted']}/{beq['faithful_total']}** "
                f"(`{beq['faithful_acceptance_rate']:.1%}`)",
                "",
                "| Case | Expected | Observed | Matched |",
                "|---|---|---|---|",
            ]
        )
        for c in beq["cases"]:
            lines.append(
                f"| `{c['name']}` | `{c['expected']}` | `{c['observed']}` | "
                f"{'PASS' if c['matched'] else 'FAIL'} |"
            )

    lines.extend(
        [
            "",
            "## 3. Multi-Turn Coding-Agent Repair Loop (17 obligations x 6 turns)",
            "",
            f"- Fresh solver calls (`incremental=False`): **{bench['fresh_solver_calls']}**",
            f"- Incremental solver calls (`incremental=True`): "
            f"**{bench['incremental_solver_calls']}** "
            f"(**{bench['solver_calls_avoided']}** avoided)",
            f"- Warm-turn cache-hit rate (turns 2-6): **{bench['warm_cache_hit_rate']:.1%}**",
            f"- Wall-clock speedup: **{bench['wall_clock_speedup']}x** "
            f"(`{bench['fresh_total_ms']} ms` -> `{bench['incremental_total_ms']} ms`)",
            "",
            "| Turn | Obligations | Reused (Cached) | Recomputed | Fresh (ms) | Incremental (ms) |",
            "|---|---|---|---|---|---|",
        ]
    )
    for t in bench["per_turn"]:
        lines.append(
            f"| `{t['turn']}` | {t['obligations']} | {t['reused']} | {t['recomputed']} | "
            f"{t['fresh_ms']} | {t['incremental_ms']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Evaluate UVIL's AI-agent wedge benchmarks.")
    parser.add_argument("--json", action="store_true", help="Print JSON summary to stdout.")
    parser.add_argument(
        "--update-docs",
        action="store_true",
        help="Write Markdown report to docs/agent-wedge-report.md.",
    )
    args = parser.parse_args()

    vacuity = run_vacuity_suite()
    beq = run_beq_suite()
    bench = run_incremental_agent_benchmark()
    summary = {"vacuity": vacuity, "beq": beq, "incremental_benchmark": bench}

    if args.update_docs:
        REPORT_DOC.write_text(render_report(vacuity, beq, bench), encoding="utf-8")
        if not args.json:
            print(f"updated {REPORT_DOC}")

    if args.json:
        print(json.dumps(summary, sort_keys=True, indent=2))
    else:
        print(render_report(vacuity, beq, bench))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
