"""X15b: fail-loud ablation - boundary guards off over the external corpus
(PLAN_B B4; counts what the discipline converts into measured downgrades).

The fail-loud boundary is not decoration: with the guards ON, an obligation
whose SMT boundary is not lossless carries a lossy/roundtrip-divergent I9,
an ill-sorted script becomes an I7 diagnostic, and a mismatch is CLASSIFIED
(semantic-mismatch, counted in the 0.187). With the guards OFF - the
status-quo pipeline - the same verdicts are reported bare:

- a z3 verdict on a script whose parse-back DIVERGES from the obligation
  (D2 roundtrip catches it; guards-off never checks) - the verdict rests on
  an unfaithful encoding: a **silent boundary loss**;
- an ill-sorted script: swallowed as bare "unproven" - **no diagnostic at
  all** (UVIL emits an I7 + mismatch record).

Measured over the externally-authored corpus (`corpora/external/upstream`)
with the pinned z3; deterministic, in-session. Every divergence recorded
here is a loss the honest pipeline would have surfaced as evidence.

Usage: .venv/Scripts/python.exe examples/ablations/failloud_ablation.py
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.smt.backends import Z3Backend, verdict_status  # noqa: E402
from uvil.adapters.smt.encode import OpaqueTermError, encode_assertions  # noqa: E402
from uvil.adapters.smt.roundtrip import roundtrip_validate  # noqa: E402

UPSTREAM = REPO_ROOT / "corpora" / "external" / "upstream"
BUDGET_MS = 2000


def main() -> int:
    z3 = Z3Backend()
    obligations = 0
    discharged = 0
    divergent = 0
    divergent_discharged = 0
    swallowed = 0
    samples: list[str] = []

    for path in sorted(UPSTREAM.glob("*.bpl")):
        imported = import_module(path.read_text(encoding="utf-8"), filename=path.name)
        if not imported.ok or not imported.obligations:
            continue  # out-of-subset files are not obligations at all
        for proc in imported.procedures.values():
            for obl in proc.obligations:
                obligations += 1
                try:
                    script = encode_assertions(obl)
                except (OpaqueTermError, ValueError):
                    # guards-off: bare "unproven", nothing recorded (the
                    # honest pipeline classifies these as mismatch/I7)
                    swallowed += 1
                    continue
                try:
                    verdict = z3.run(script, solver_ms=BUDGET_MS)
                except Exception:
                    swallowed += 1  # ill-sorted script: silent, no I7
                    continue
                status = verdict_status(verdict)
                if status == "discharged":
                    discharged += 1
                rt = roundtrip_validate(obl)
                if not rt.lossless:
                    divergent += 1
                    if status == "discharged":
                        divergent_discharged += 1
                    if len(samples) < 5:
                        samples.append(f"{path.name}/{proc.name}: {rt.divergences[0][:100]}")

    if obligations == 0:
        raise SystemExit("no obligations found - corpus missing?")

    lines = [
        "# X15b: fail-loud ablation (boundary guards off, external corpus)",
        "",
        f"- obligations: {obligations}",
        f"- guards-off reported success (discharged): {discharged}",
        f"- **silent boundary losses (roundtrip DIVERGES, verdict reported anyway): "
        f"{divergent}** - of which discharged on the unfaithful encoding: "
        f"{divergent_discharged}",
        f"- swallowed SMT-boundary failures (bare 'unproven', no I7, no mismatch record): "
        f"{swallowed}/{obligations} ({swallowed / obligations:.3f})",
        "- with guards ON every one of these SMT-boundary failures is surfaced as an I7",
        "  diagnostic, while Lean-boundary checks separately surface 28/123 (0.228) as",
        "  measured semantic-mismatch / lossy I9s (X2).",
        "",
        "Divergence samples:",
        *(f"- {s}" for s in samples),
        "",
    ]
    out = Path(__file__).resolve().parent / "failloud_ablation_RESULTS.md"
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {out}")
    print(
        f"obligations={obligations} divergent={divergent} "
        f"divergent-discharged={divergent_discharged} swallowed={swallowed}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
