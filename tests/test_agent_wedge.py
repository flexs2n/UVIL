"""Tests for the Phase 1 AI-agent wedge evaluation (untrusted specs & incremental speedup)."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

import eval_agent_wedge  # noqa: E402

LEAN_AVAILABLE = (
    shutil.which("lean") is not None
    or (
        Path.home() / ".elan" / "bin" / ("lean.exe" if sys.platform == "win32" else "lean")
    ).exists()
)


def test_untrusted_spec_vacuity_catch_and_control_false_positives() -> None:
    vac = eval_agent_wedge.run_vacuity_suite()
    assert vac["buggy_total"] == 10
    assert vac["buggy_caught"] == 10
    assert vac["catch_rate"] == 1.0
    assert vac["control_total"] == 2
    assert vac["control_passed"] == 2
    assert vac["false_positive_rate"] == 0.0


def test_lean_beq_adversarial_drift_and_faithful_reformulations() -> None:
    beq = eval_agent_wedge.run_beq_suite()
    if not LEAN_AVAILABLE:
        assert beq["skipped"] is True
        return
    assert beq["skipped"] is False
    assert beq["adversarial_total"] == 8
    assert beq["adversarial_rejected"] == 8
    assert beq["faithful_total"] == 5
    assert beq["faithful_accepted"] == 5


def test_multi_turn_agent_incremental_cache_speedup() -> None:
    bench = eval_agent_wedge.run_incremental_agent_benchmark()
    assert bench["fresh_solver_calls"] == 102
    assert bench["incremental_solver_calls"] < bench["fresh_solver_calls"]
    assert bench["warm_cache_hit_rate"] >= 0.90
    assert bench["per_turn"][-1]["reused"] == 17
    assert bench["per_turn"][-1]["recomputed"] == 0
