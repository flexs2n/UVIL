"""X9d: semantic fix-quality over the committed live-LLM runs (PLAN_B B2).

The X9 loop criterion (weakness #2's complaint) is mechanical: the repaired
program parses and every obligation discharges. Repairs are repair-shaped
REWRITES (weakened claims, subset re-encodings), not semantic bug fixes -
this post-pass makes that distinction MEASURED, per repaired entry, offline
over the committed JSONLs (`llm_runs/*.jsonl` carry `final_source`):

- **wrong-constant family** (the original program parses; its claim is
  refuted by construction): re-verify the ORIGINAL claim against the
  repaired program's context with the pinned z3 ->
  `true-fix`   - the original claim is provable under the repaired
                preconditions (the repair fixed the CONTEXT, kept the claim),
  `claim-weakened` - the repaired program verifies but the original claim
                does not follow from it (the honest outcome for a wrong
                constant),
  `invalid`   - the repaired program does not verify / does not parse
                (the loop only accepted these as failures, so a non-failure
                here would be a harness bug - fail loud).
- **parse families** (the original does not parse, so there is no sequent
  to re-verify): mechanical claim-text comparison (the documented proxy) ->
  `equivalent re-encoding` - every original `assert` body appears verbatim
  in the repaired program (type/syntax moved, claim text untouched),
  `weakened`   - some original assert body is gone or altered,
  `invalid`    - no assert survives at all.

Usage:
  python examples/repair_loop/fix_quality.py  (default: the committed X9a/X9b runs)
  python examples/repair_loop/llm_experiment.py --quality <jsonl>   (same pass)
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.smt.backends import Z3Backend  # noqa: E402
from uvil.artifacts.terms import to_smt  # noqa: E402

LLM_RUNS = REPO_ROOT / "examples" / "repair_loop" / "llm_runs"
BUDGET_MS = 2000

DEFAULT_RUNS = [
    LLM_RUNS / "x9a-standardized.jsonl",
    LLM_RUNS / "x9a-native.jsonl",
    LLM_RUNS / "x9b-glm5p3-flash.jsonl",
    LLM_RUNS / "x9b-deepseek-v4-flash.jsonl",
    LLM_RUNS / "x9b-gpt-oss-120b.jsonl",
]

ASSERT_RE = re.compile(r"^\s*assert\s+(.+?);\s*$", re.MULTILINE)


def wrong_constant_original(uid: str) -> str:
    """The original source of a `refuted/wrong-constant#N` entry (the
    deterministic generator of examples/repair_loop/experiment.py)."""
    n = int(uid.rsplit("#", 1)[-1])
    k = 2 * n + 1
    return f"procedure p_fix_{n}(a: int)\n  requires a == {n}\n{{\n  assert a + a == {k};\n}}\n"


def _context_satisfiable(z3: Z3Backend, var_sorts: dict[str, str], context: list) -> bool:
    """Return True iff the repaired preconditions are satisfiable (not vacuous)."""
    from uvil.artifacts.terms import term_vars

    names = sorted({v for c in context for v in term_vars(c)})
    decls = [f"(declare-const {n} {var_sorts.get(n, 'Int')})" for n in names]
    lines = [f"(assert {to_smt(c)})" for c in context]
    script = "(set-logic ALL)\n" + "\n".join(decls + lines) + "\n(check-sat)\n"
    try:
        return z3.run(script, solver_ms=BUDGET_MS).status == "sat"
    except Exception:
        return False


def _claim_provable(z3: Z3Backend, var_sorts: dict[str, str], context: list, claim) -> bool:
    """z3 the sequent `context => claim` (discharged iff the negation is unsat)."""
    from uvil.artifacts.terms import term_vars

    names = sorted({v for c in context for v in term_vars(c)} | term_vars(claim))
    decls = [f"(declare-const {n} {var_sorts.get(n, 'Int')})" for n in names]
    lines = [f"(assert {to_smt(c)})" for c in context]
    lines.append(f"(assert (not {to_smt(claim)}))")
    script = "(set-logic ALL)\n" + "\n".join(decls + lines) + "\n(check-sat)\n"
    try:
        return z3.run(script, solver_ms=BUDGET_MS).status == "unsat"
    except Exception:
        return False


def classify_wrong_constant(original: str, final_source: str | None) -> str:
    if final_source is None:
        return "invalid"
    orig = import_module(original, "original.bpl")
    assert orig.ok
    (proc,) = orig.procedures.values()
    (obl,) = proc.obligations  # one assert per wrong-constant instance
    repaired = import_module(final_source, "repaired.bpl")
    if not repaired.ok or not repaired.obligations:
        return "invalid"
    # the original claim, checked under EACH repaired procedure's context
    z3 = Z3Backend()
    for rep_proc in repaired.procedures.values():
        for rep_obl in rep_proc.obligations:
            if not _context_satisfiable(z3, rep_obl.sequent.var_sorts, rep_obl.sequent.context):
                return "vacuous-invalid"
            if _claim_provable(
                z3, rep_obl.sequent.var_sorts, rep_obl.sequent.context, obl.sequent.goal
            ):
                return "true-fix"
    return "claim-weakened"


def classify_parse_family(original: str, final_source: str | None) -> str:
    if final_source is None:
        return "invalid"
    original_claims = sorted(ASSERT_RE.findall(original))
    final_claims = sorted(ASSERT_RE.findall(final_source))
    if not final_claims:
        return "invalid"
    if original_claims and all(c in final_claims for c in original_claims):
        return "equivalent re-encoding"
    return "weakened"


def classify(record: dict) -> str:
    if not record["success"] or record["final_source"] is None:
        return "invalid" if record["success"] else "loop-failure"
    if record["family"] == "wrong-constant":
        orig = wrong_constant_original(record["uid"])
        return classify_wrong_constant(orig, record["final_source"])
    source = (REPO_ROOT / "corpora" / "failures" / record["entry_id"]).read_text(encoding="utf-8")
    return classify_parse_family(source, record["final_source"])


def quality_pass(paths: list[Path]) -> dict:
    by_run: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    details: list[dict] = []
    for path in paths:
        rows = [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        for r in rows:
            label = classify(r)
            by_run[path.name][label] += 1
            details.append({"run": path.name, "uid": r["uid"], "quality": label})
    return {"runs": {k: dict(v) for k, v in sorted(by_run.items())}, "details": details}


def main() -> int:
    paths = [p for p in DEFAULT_RUNS if p.exists()]
    if not paths:
        raise SystemExit(f"no committed run files under {LLM_RUNS}")
    report = quality_pass(paths)
    out = LLM_RUNS / "x9d-fix-quality.json"
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    print(
        "| run | true-fix | claim-weakened | equiv re-encoding | weakened | invalid | loop-fail |"
    )
    print("|---|---|---|---|---|---|---|")
    for run, counts in report["runs"].items():
        print(
            f"| {run} | {counts.get('true-fix', 0)} | {counts.get('claim-weakened', 0)} "
            f"| {counts.get('equivalent re-encoding', 0)} | {counts.get('weakened', 0)} "
            f"| {counts.get('invalid', 0)} | {counts.get('loop-failure', 0)} |"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
