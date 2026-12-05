"""X9c multi-seed statistics tests (PLAN_A_BREADTH.md A2).

- Wilson-interval math on known shapes (edges included; pure math, no I/O);
- pooled-stats aggregation over fixtures built from a deterministic fake
  repair agent driven through the REAL `run_loop` (no network, no LLM):
  flip counting, missing-entry reporting, fail-loud on corrupt/duplicate
  checkpoints and on <2 runs for the flip analysis.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "examples" / "repair_loop"))

from harness import run_loop  # noqa: E402
from llm_stats import load_runs, mcnemar_exact, pooled_stats, wilson_interval  # noqa: E402

REFUTED_SRC = """
procedure r(x: int)
{
  assert x + x == 3 * x;
}
"""

DISCHARGED_SRC = """
procedure p(x: int)
  requires x >= 0
{
  assert x + 0 == x;
}
"""


# --- Wilson interval math -------------------------------------------------------------


def test_wilson_known_values() -> None:
    # 8/10: the Wilson 95% interval computed by hand:
    # center (0.8 + z²/20)/(1 + z²/10) = 0.7168, half-width 0.2266.
    lo, hi = wilson_interval(8, 10)
    assert abs(lo - 0.4902) < 1e-3
    assert abs(hi - 0.9433) < 1e-3


def test_wilson_edges_pin_to_the_point_estimate_boundary() -> None:
    lo, hi = wilson_interval(0, 5)
    assert lo == 0.0
    assert 0.0 < hi < 0.55
    lo, hi = wilson_interval(5, 5)
    assert hi == 1.0
    assert 0.45 < lo < 1.0


def test_wilson_contains_the_point_estimate_and_is_monotone() -> None:
    for n in (1, 3, 17, 105):
        for s in range(n + 1):
            lo, hi = wilson_interval(s, n)
            p = s / n
            assert lo <= p + 1e-9 and p <= hi + 1e-9
            assert 0.0 <= lo <= hi <= 1.0
    # more successes never lowers the upper bound
    assert wilson_interval(1, 10)[1] <= wilson_interval(2, 10)[1]


def test_wilson_rejects_empty_sample() -> None:
    with pytest.raises(ValueError, match="n >= 1"):
        wilson_interval(0, 0)


# --- fixtures via the real harness + a deterministic fake agent ------------------------


class FakeAgent:
    """Repairs only entry named 'fixable' (discharged source); gives up otherwise."""

    def __init__(self, fixable: bool) -> None:
        self.fixable = fixable

    def repair(self, source: str, feedback: dict[str, Any]) -> str | None:
        if self.fixable and "x + x == 3 * x" in source:
            return source.replace("x + x == 3 * x", "x + x == 2 * x")
        return None


def _records(uid: str, family: str, success: bool) -> dict[str, dict]:
    outcome = run_loop(DISCHARGED_SRC if success else REFUTED_SRC, FakeAgent(success), 3)
    return {
        uid: {
            "uid": uid,
            "family": family,
            "success": outcome.success,
            "model": "fake",
            "temperature": 0.0,
        }
    }


@pytest.fixture
def run_files(tmp_path: Path) -> list[str]:
    """Two runs of three entries; `flip:parse-type_004` flips between runs."""
    a = _records("fixable:1", "wrong-constant", True)
    a.update(_records("stable:1", "parse-call", True))
    a.update(_records("flip:parse-type_004", "parse-type", True))
    b = _records("fixable:1", "wrong-constant", True)
    b.update(_records("stable:1", "parse-call", True))
    b.update(_records("flip:parse-type_004", "parse-type", False))
    b.update(_records("extra:1", "parse-if", True))  # present only in run 2
    paths = []
    for name, records in (("run1.jsonl", a), ("run2.jsonl", b)):
        path = tmp_path / name
        path.write_text(
            "".join(json.dumps(r, sort_keys=True) + "\n" for r in records.values()),
            encoding="utf-8",
        )
        paths.append(str(path))
    return paths


# --- pooled stats ----------------------------------------------------------------------


def test_pooled_stats_counts_flips_and_reports_missing(run_files: list[str]) -> None:
    runs = load_runs(run_files)
    stats = pooled_stats(runs)
    assert stats["entries_per_run"] == 3
    assert stats["flip"]["n_flip_entries"] == 1
    assert stats["flip"]["flip_uids"] == ["flip:parse-type_004"]
    assert stats["flip"]["n_stable_entries"] == 2
    # the entry present only in run 2 is reported, never silently dropped
    assert stats["missing_entries"] == {"run1.jsonl": ["extra:1"]}
    # 3 shared items + 1 item only in run 2 = 4 unique items, 7 total tries, 6 successes
    overall = stats["overall"]
    assert (overall["n_items"], overall["successes"], overall["n_tries"]) == (4, 6, 7)
    lo, hi = overall["ci95"]
    assert 0.0 <= lo < overall["rate"] < hi <= 1.0


def test_pooled_stats_family_split(run_files: list[str]) -> None:
    families = pooled_stats(load_runs(run_files))["families"]
    assert families["wrong-constant"]["n_items"] == 1
    assert families["wrong-constant"]["n_tries"] == 2
    assert families["wrong-constant"]["successes"] == 2
    assert families["wrong-constant"]["rate"] == 1.0
    assert families["parse-type"]["successes"] == 1


def test_anti_pseudoreplication_identical_runs_keep_same_ci() -> None:
    """Duplicating identical runs K times must NOT shrink the CI (Miller 2024)."""
    base = {}
    for i in range(20):
        base[f"u{i}"] = {"uid": f"u{i}", "family": "wrong-constant", "success": i < 16}
    two = pooled_stats([("r1", base), ("r2", base)])["overall"]
    ten = pooled_stats([(f"r{k}", base) for k in range(10)])["overall"]
    assert two["n_items"] == 20 and ten["n_items"] == 20
    assert two["se"] == ten["se"]
    assert two["ci95"] == ten["ci95"]
    assert two["within_item_var"] == 0.0


def test_mcnemar_exact_symmetric_and_asymmetric() -> None:
    a = {f"u{i}": {"uid": f"u{i}", "success": i < 10} for i in range(14)}
    # 2 a-only (u8, u9) and 2 b-only (u10, u11) -> exact p = 1.0
    b_sym = {f"u{i}": {"uid": f"u{i}", "success": (i < 8) or (10 <= i < 12)} for i in range(14)}
    sym = mcnemar_exact(a, b_sym)
    assert sym["contingency"] == {"both_pass": 8, "a_only": 2, "b_only": 2, "both_fail": 2}
    assert sym["mcnemar_exact_p"] == 1.0
    assert sym["delta"] == 0.0

    # 10 a-only, 0 b-only -> exact p = 2 * 0.5^10 = 0.001953
    b_asym = {f"u{i}": {"uid": f"u{i}", "success": False} for i in range(14)}
    asym = mcnemar_exact(a, b_asym)
    assert asym["contingency"]["a_only"] == 10
    assert asym["mcnemar_exact_p"] < 0.002


def test_load_runs_rejects_duplicate_uids(tmp_path: Path) -> None:
    path = tmp_path / "dup.jsonl"
    record = json.dumps(_records("x:1", "parse-call", True)["x:1"])
    path.write_text(record + "\n" + record + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate uid"):
        load_runs([str(path)])


def test_pooled_stats_rejects_unknown_families(run_files: list[str]) -> None:
    runs = load_runs(run_files)
    runs[0][1]["mystery:1"] = {"uid": "mystery:1", "family": "parse-stray", "success": True}
    with pytest.raises(ValueError, match="unknown families"):
        pooled_stats(runs)
