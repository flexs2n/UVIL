"""The naive Boogie->z3 pipeline: the status-quo baseline (X13, PLAN_B).

Deliberately naive, in the three design dimensions UVIL's soundness
discipline adds (everything else is shared - same import frontend, same
pinned z3, same budgets), so the comparison isolates exactly those choices:

1. **No sequent-identity hashing** - the cache key is the procedure NAME
   (per-procedure identity, ADR 0008's documented hazard): two procedures
   with the same name but different bodies share one verdict slot.
2. **No fail-loud boundary** - an obligation whose encoding the solver
   rejects (ill-sorted script / opaque terms) is reported as bare
   "unproven"; no I7, no semantic-mismatch classification, no diagnostic.
3. **No downgrade accounting** - nothing is measured, counted, or recorded:
   the pipeline's whole output is a success percentage.

The result is the baseline number the 0.187 downgrade rate must be read
against: the naive pipeline reports MORE success (no downgrades!) while
silently missing exactly what the discipline surfaces.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.smt.backends import Z3Backend, verdict_status  # noqa: E402
from uvil.adapters.smt.encode import OpaqueTermError, encode_assertions  # noqa: E402

DEFAULT_BUDGET_MS = 2000


@dataclass
class NaiveRecord:
    """One obligation's naive-pipeline outcome (per-proc identity)."""

    file: str
    proc: str
    reported: str  # "proven" | "unproven" | "reused:<reported>"
    cached: bool = False


@dataclass
class NaiveResult:
    records: list[NaiveRecord] = field(default_factory=list)
    name_collisions: list[tuple[str, str, str]] = field(default_factory=list)

    @property
    def proven(self) -> int:
        return sum(1 for r in self.records if r.reported == "proven")

    @property
    def reuses(self) -> int:
        return sum(1 for r in self.records if r.cached)


class NaivePipeline:
    """Verify Boogie files with per-procedure-name identity and no accounting.

    The cache (proc name -> reported verdict) persists across files within
    one run - that is the hazard: nothing distinguishes two same-named
    procedures, so the second one is never solved."""

    def __init__(self, budget_ms: int = DEFAULT_BUDGET_MS) -> None:
        self._z3 = Z3Backend()
        self._budget_ms = budget_ms
        self._cache: dict[str, str] = {}

    def run_file(self, path: Path) -> NaiveResult:
        result = NaiveResult()
        imported = import_module(path.read_text(encoding="utf-8"), filename=path.name)
        if not imported.ok:
            return result  # naive parse failures vanish: no files, no records
        for proc in imported.procedures.values():
            for obl in proc.obligations:
                if proc.name in self._cache:
                    reported = self._cache[proc.name]
                    if reported == "proven":
                        # the hazard, live: a stale proven verdict is served
                        # for a body this pipeline never solved
                        result.name_collisions.append((path.name, proc.name, "stale-proven"))
                    result.records.append(
                        NaiveRecord(
                            file=path.name,
                            proc=proc.name,
                            reported=f"reused:{reported}",
                            cached=True,
                        )
                    )
                    continue
                reported = self._solve_one(path.name, proc.name, obl)
                self._cache[proc.name] = reported
                result.records.append(
                    NaiveRecord(file=path.name, proc=proc.name, reported=reported)
                )
        return result

    def _solve_one(self, file: str, proc: str, obl) -> str:
        try:
            script = encode_assertions(obl)
        except OpaqueTermError:
            return "unproven"  # no I7, no mismatch record - the silent path
        try:
            verdict = self._z3.run(script, solver_ms=self._budget_ms)
        except Exception:
            return "unproven"  # ill-sorted script: swallowed, not reported
        status = verdict_status(verdict)
        if status == "discharged":
            return "proven"
        return "refuted" if status == "refuted" else "unproven"


def true_status(obl) -> str:
    """Ground truth for one obligation: the honest pinned-z3 verdict on the
    obligation AS GIVEN (no cache, no swallow - used to score the naive
    pipeline's silent losses)."""
    z3 = Z3Backend()
    try:
        script = encode_assertions(obl)
    except OpaqueTermError:
        return "mismatch"
    try:
        return verdict_status(z3.run(script, solver_ms=DEFAULT_BUDGET_MS))
    except Exception:
        return "open"
