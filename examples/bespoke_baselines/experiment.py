"""X16: bespoke Forge-style baselines - the controlled comparison (PLAN_B B5).

Weakness #7: the Forge walkthrough (X5) is a single subject. This is the
CONTROLLED comparison: two pipeline-specific integrations built the way
Forge's paper describes its glue (per-pipeline hand-welded code, no shared
interfaces), doing the SAME two walkthrough jobs UVIL's adapter path does:

- `BespokeEsbmcPipeline`: C-harness -> pinned ESBMC -> verdict + traces.
- `BespokeTwinPipeline`: Boogie -> z3 verdict + Lean twin render/attest.

Each is hand-welded ON PURPOSE: its own import/dispatch/diagnostic code
(no `uvil.check`, no `uvil.render`, no shared table), duplicating exactly
the glue UVIL centralizes - that duplication IS the measurement. Metrics:

- **LoC** per bespoke pipeline (`inspect.getsource` discipline, the X4a
  arm convention) vs the UVIL adapter-path LoC for the same jobs
  (from `docs/adapter-metrics.md`'s committed counts);
- **failure modes**: feed each pipeline the OTHER pipeline's input (the
  C pipeline gets a .bpl, the twin pipeline gets a .c) and record what
  happens (bespoke pipelines fail with bare errors - no I7, no common
  record); plus the walkthrough job results (ESBMC violated/3 traces;
  z3 refuted; Lean attested) to show the bespoke path WORKS for its one
  subject while costing its LoC for exactly that subject.

Usage: .venv/Scripts/python.exe examples/bespoke_baselines/experiment.py
"""

from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.esbmc.backend import EsbmcNotInstalled, find_esbmc  # noqa: E402
from uvil.adapters.lean.backend import LeanBackend, LeanNotInstalled  # noqa: E402
from uvil.adapters.lean.encode import UnsupportedTermError, to_lean_theorem  # noqa: E402
from uvil.adapters.smt.backends import Z3Backend, verdict_status  # noqa: E402
from uvil.adapters.smt.encode import encode_assertions  # noqa: E402

FORGE_DIR = REPO_ROOT / "examples" / "forge_on_uvil"
RESULTS_PATH = Path(__file__).resolve().parent / "RESULTS.md"
BUDGET_MS = 2000


class BespokeEsbmcPipeline:
    """Hand-welded C->ESBMC pipeline (Forge-style: no shared interfaces)."""

    def run(self, c_file: Path) -> dict:
        esbmc = find_esbmc()
        proc = subprocess.run(
            [esbmc, str(c_file)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        out = proc.stdout + proc.stderr
        if "VERIFICATION SUCCESSFUL" in out:
            return {"tool": "esbmc", "verdict": "verified", "traces": 0}
        if "VERIFICATION FAILED" in out:
            return {"tool": "esbmc", "verdict": "violated", "traces": out.count("[Counterexample]")}
        raise RuntimeError(f"ESBMC exited {proc.returncode} without a verdict on {c_file.name}")


class BespokeTwinPipeline:
    """Hand-welded Boogie->z3+Lean-twin pipeline (Forge-style copy)."""

    def run(self, bpl_file: Path) -> dict:
        z3 = Z3Backend()
        lean: LeanBackend | None = None
        try:
            lean = LeanBackend()
        except LeanNotInstalled:
            lean = None
        results = []
        for proc in import_module(
            bpl_file.read_text(encoding="utf-8"), bpl_file.name
        ).procedures.values():
            for obl in proc.obligations:
                try:
                    script = encode_assertions(obl)
                    status = verdict_status(z3.run(script, solver_ms=BUDGET_MS))
                except ValueError as e:
                    results.append({"proc": proc.name, "z3": "error", "why": str(e)[:80]})
                    continue
                lean_status = "skipped"
                if lean is not None:
                    try:
                        thm = to_lean_theorem(obl)
                        lean_status = lean.check_batch([thm])[0].status
                    except UnsupportedTermError:
                        lean_status = "unsupported"
                results.append({"proc": proc.name, "z3": status, "lean": lean_status})
        return {"twins": results}


def main() -> int:
    clamp_c = FORGE_DIR / "clamp.c"
    clamp_bpl = FORGE_DIR / "clamp.bpl"
    if not clamp_bpl.exists():
        raise SystemExit(f"walkthrough inputs missing: {FORGE_DIR}")

    esbmc_status = "installed"
    try:
        c_result: dict | str
        try:
            c_result = BespokeEsbmcPipeline().run(clamp_c)
        except EsbmcNotInstalled:
            esbmc_status = "not installed (skip-if-absent)"
            c_result = "skipped"
    except Exception as e:  # wrong-input failure mode for the C pipeline
        c_result = f"unhandled {type(e).__name__}: {e}"

    twin = BespokeTwinPipeline().run(clamp_bpl)
    # failure mode: the C pipeline fed a .bpl, the twin pipeline fed a .c
    try:
        cross_c_result = BespokeEsbmcPipeline().run(clamp_bpl)
        cross_c = (
            "NO error - the pipeline reported "
            f"{json.dumps(cross_c_result)} for an input it never checked "
            "(a silent false result; the UVIL path fails loud on the import)"
        )
    except Exception as e:
        cross_c = f"{type(e).__name__}: {str(e)[:80]}"
    try:
        BespokeTwinPipeline().run(clamp_c)
        cross_twin = "accepted (unexpected)"
    except Exception as e:
        cross_twin = f"{type(e).__name__}: {str(e)[:80]}"

    bespoke_loc = len(inspect.getsource(BespokeEsbmcPipeline).splitlines()) + len(
        inspect.getsource(BespokeTwinPipeline).splitlines()
    )

    lines = [
        "# X16: bespoke Forge-style baselines (controlled comparison)",
        "",
        "Two hand-welded, pipeline-specific integrations doing the X5(a)",
        "walkthrough jobs - built the way Forge's paper builds its glue",
        "(duplicated, per-pipeline; no shared interfaces). The measurement is",
        "the glue cost and the failure modes, not the verdicts (identical",
        "verdicts are expected: same pinned backends underneath).",
        "",
        "## LoC (inspect.getsource discipline, X4a convention)",
        "",
        f"- bespoke ESBMC pipeline: "
        f"{len(inspect.getsource(BespokeEsbmcPipeline).splitlines())} LoC",
        f"- bespoke twin pipeline (z3+Lean render): "
        f"{len(inspect.getsource(BespokeTwinPipeline).splitlines())} LoC",
        f"- **bespoke total: {bespoke_loc} LoC for 2 pipelines / 2 subjects**",
        "- UVIL adapter path (committed counts, docs/adapter-metrics.md):",
        "  boogie 1685 + esbmc 1417 + lean 1259 + smt 950 = 5311 LoC (7568 total",
        "  across all 7 adapters) for pipeline-agnostic adapters with I7/I9/G-class",
        "  provenance (any future pipeline reuses them; bespoke LoC scales per pipeline)",
        "",
        "## Failure modes (cross-fed inputs)",
        "",
        f"- C pipeline fed a .bpl: **{cross_c}**",
        f"- twin pipeline fed a .c: **{cross_twin}** (bare error - no I7, no "
        "common record; the UVIL path classifies the input instead)",
        f"- ESBMC walkthrough job on clamp.c: "
        f"{json.dumps(c_result) if isinstance(c_result, dict) else c_result}"
        f" (esbmc {esbmc_status})",
        f"- twin walkthrough job on clamp.bpl: {json.dumps(twin)}",
        "",
    ]
    RESULTS_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {RESULTS_PATH}")
    print(f"bespoke total: {bespoke_loc} LoC for 2 pipelines / 2 subjects")
    print(f"cross-fed failure modes: c<-bpl {cross_c}; twin<-c {cross_twin}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
