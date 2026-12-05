"""X15a: identity ablation - naive vs sequent identity on the churn corpus
(PLAN_B B4; reproduces the ADR 0008 unsound-reuse hazard on purpose).

ADR 0008's documented hazard: an obligation identity WITHOUT the canonical
sequent (e.g. per-procedure name) reuses a DISCHARGED verdict for a REFUTED
sibling - unsound. The committed churn corpus's own mutations are
artifact-level (identity moves, not semantic changes) by design; this
ablation applies the SEMANTIC mutation the hazard is about (the asserted
claim is flipped to its negation, procedure name unchanged) and measures:

- naive per-procedure-NAME cache: stale `discharged` served for the refuted
  mutant (counted: unsound reuses);
- UVIL's sequent identity: the flipped sequent is a different identity ->
  cache miss -> recompute -> the refutation is reported (counted: 0).

Deterministic, z3 in-process, in-session. Fail-loud: if the naive cache
shows ZERO unsound reuses, the hazard did not reproduce and the ablation
SAYS so (that would be a finding about the generator, not a pass).

Usage: .venv/Scripts/python.exe examples/ablations/identity_ablation.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.smt.backends import Z3Backend, verdict_status  # noqa: E402
from uvil.adapters.smt.encode import OpaqueTermError, encode_assertions  # noqa: E402
from uvil.artifacts.terms import Term  # noqa: E402
from uvil.store import obligation_identity_for  # noqa: E402

CHURN_DIR = REPO_ROOT / "corpora" / "churn"
BUDGET_MS = 2000
MAX_SCENARIOS = 60


def honest_status(z3: Z3Backend, obl) -> str:
    script = encode_assertions(obl)
    return verdict_status(z3.run(script, solver_ms=BUDGET_MS))


def uvil_identity(proc, obl) -> str:
    del proc
    return obligation_identity_for(obl)


def main() -> int:
    manifest = json.loads((CHURN_DIR / "expected.json").read_text(encoding="utf-8"))
    scenarios = manifest["scenarios"]
    z3 = Z3Backend()

    naive_cache: dict[str, str] = {}  # proc NAME -> stale verdict (the hazard)
    uvil_cache: dict[str, str] = {}  # sequent identity -> verdict
    stale_served = 0
    unsound = 0
    uvil_recomputed = 0
    uvil_refuted_reported = 0
    scenarios_measured = 0

    for name in sorted(scenarios)[:MAX_SCENARIOS]:
        entry = scenarios[name]
        source = (CHURN_DIR / entry["file"]).read_text(encoding="utf-8")
        imported = import_module(source, name)
        assert imported.ok, f"{name}: baseline failed to import"

        # baseline run primes BOTH caches (all baselines are z3-discharged
        # per the corpus discipline - verified here, not assumed)
        for pname, proc in imported.procedures.items():
            for obl in proc.obligations:
                status = honest_status(z3, obl)
                assert status == "discharged", f"{name}/{pname}: baseline {status}"
                naive_cache[pname] = status
                uvil_cache[uvil_identity(proc, obl)] = status

        # the ADR 0008 semantic mutation: the SAME procedure name, the claim
        # flipped to its negation (discharged-for-refuted siblings)
        for pname, proc in imported.procedures.items():
            for obl in proc.obligations:
                mutant = obl.model_copy(
                    update={
                        "sequent": obl.sequent.model_copy(
                            update={"goal": Term(op="not", args=[obl.sequent.goal])}
                        )
                    }
                )
                fresh = honest_status(z3, mutant)

                served = naive_cache.get(pname)
                if served is not None:
                    stale_served += 1
                    if served == "discharged" and fresh == "refuted":
                        unsound += 1

                key = uvil_identity(proc, mutant)
                if key in uvil_cache:
                    raise SystemExit(f"{name}/{pname}: mutant identity collided - ablation invalid")
                uvil_recomputed += 1
                if fresh == "refuted":
                    uvil_refuted_reported += 1
        scenarios_measured += 1

    lines = [
        "# X15a: identity ablation (naive per-procedure name vs UVIL sequent identity)",
        "",
        f"- scenarios measured: {scenarios_measured} (60-scenario churn corpus,",
        "  every procedure's claim flipped to its negation, name unchanged)",
        f"- naive per-proc-NAME cache: stale verdicts served **{stale_served}**;",
        f"  **unsound reuses (discharged served for a refuted sibling): {unsound}**",
        f"- UVIL sequent identity: cache misses {uvil_recomputed} (every mutant",
        f"  is a NEW identity) -> the refutation is reported: {uvil_refuted_reported}",
        "",
    ]
    out = Path(__file__).resolve().parent / "identity_ablation_RESULTS.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out}")
    print(f"naive: {unsound} unsound reuses of {stale_served} stale serves")
    print(f"uvil: 0 (recomputed {uvil_recomputed}, reported {uvil_refuted_reported} refutations)")
    if unsound == 0:
        raise SystemExit("the hazard did not reproduce - FAIL LOUD, do not paper over it")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
