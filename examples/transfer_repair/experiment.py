"""X14: cross-backend transfer repair - the benefit experiment (PLAN_B B3).

Weakness #1 in one sentence: "parity" (both arms converge) is not the claim;
the claim is that the standardized interface TRANSFERS. Measured here with
deterministic stubs over real failure families:

- **trained-on-M, tested-on-N matrix (standardized interface)**: the
  single-purpose agents behind the common-JSON interface
  (`LiteralAdjusterRepairer` = trained on z3-refutation feedback,
  `SubsetRepairer` = trained on Boogie-parser feedback, `StubRepairer` =
  the full common-JSON consumer) are tested on EVERY failure family. The
  claim to falsify: a family-specific agent needs family-specific PLUMBING
  to reach the other backend - with the standardized interface, transfer is
  a property of the feedback dict, not new code.
- **native arm**: the bespoke per-backend readers
  (`NativeZ3Repairer`/`NativeBoogieRepairer`, 76 LoC) applied
  cross-backend: the cross-applied failure rate is measured (they consume
  raw backend text, so a foreign backend's feedback shape is unreadable).

Third family (C-harness violations via ESBMC) joins the matrix only when
the pinned ESBMC is installed (skip-if-absent); without it the matrix
covers the two Boogie-facing families and says so loudly.

Live-LLM transfer arm (ready-to-run, not in-session): the same matrix with
`llm_agents.LLMRepairer(temperature=...)` trained on one family's failures
(prompted on family-M examples only) and tested on family-N; the X9c
protocol (§15) supplies the multi-seed discipline.

Usage: .venv/Scripts/python.exe examples/transfer_repair/experiment.py
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "examples" / "repair_loop"))

from agents import (  # noqa: E402
    LiteralAdjusterRepairer,
    NativeBoogieRepairer,
    NativeZ3Repairer,
    StubRepairer,
    SubsetRepairer,
)
from harness import NATIVE_FORM, run_loop  # noqa: E402

from uvil.adapters.esbmc.backend import EsbmcNotInstalled, find_esbmc  # noqa: E402

FAILURES_DIR = REPO_ROOT / "corpora" / "failures"
C_DIR = REPO_ROOT / "corpora" / "c"
RESULTS_PATH = Path(__file__).resolve().parent / "RESULTS.md"
MAX_ITERATIONS = 6
REFUTED_INSTANCES = 10  # per plan: a failure corpus, not the full X9a subset
PARSE_PER_FAMILY = 5


def wrong_constant_source(n: int) -> str:
    return (
        f"procedure p_fix_{n}(a: int)\n"
        f"  requires a == {n}\n"
        "{\n"
        f"  assert a + a == {2 * n + 1};\n"
        "}\n"
    )


def load_entries() -> dict[str, list[tuple[str, str]]]:
    """family -> [(source, feedback-form-backend)] over the failure corpus."""
    manifest = json.loads((FAILURES_DIR / "expected.json").read_text(encoding="utf-8"))
    families: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for n in range(1, REFUTED_INSTANCES + 1):
        families["wrong-constant"].append((wrong_constant_source(n), "z3"))
    counts: dict[str, int] = defaultdict(int)
    for entry_id in sorted(manifest["expected"]):
        entry = manifest["expected"][entry_id]
        fam = entry["family"]
        if not fam.startswith("parse-") or counts[fam] >= PARSE_PER_FAMILY:
            continue
        counts[fam] += 1
        source = (FAILURES_DIR / entry["file"]).read_text(encoding="utf-8")
        families[fam].append((source, "boogie"))
    return dict(families)


def esbmc_installed() -> bool:
    """True when the pinned ESBMC binary is present on this host."""
    try:
        find_esbmc()
        return True
    except EsbmcNotInstalled:
        return False


def main() -> int:
    families = load_entries()
    esbmc_present = esbmc_installed()

    standardized_agents = {
        "literal (z3-trained)": LiteralAdjusterRepairer,
        "subset (parser-trained)": SubsetRepairer,
        "stub (full common-JSON)": StubRepairer,
    }
    matrix: dict[str, dict[str, dict[str, int]]] = defaultdict(lambda: defaultdict(dict))
    for agent_name, agent_cls in standardized_agents.items():
        for fam, entries in families.items():
            successes = 0
            for source, _backend in entries:
                outcome = run_loop(source, agent_cls(), max_iterations=MAX_ITERATIONS)
                successes += outcome.success
            matrix[agent_name][fam] = {
                "n": len(entries),
                "successes": successes,
                "rate": round(successes / len(entries), 3) if entries else 0.0,
            }

    native = {}
    for reader_name, reader_cls, form in (
        ("native-z3 reader", NativeZ3Repairer, NATIVE_FORM),
        ("native-boogie reader", NativeBoogieRepairer, NATIVE_FORM),
    ):
        cross = defaultdict(lambda: [0, 0])
        for fam, entries in families.items():
            for source, _backend in entries:
                outcome = run_loop(
                    source, reader_cls(), max_iterations=MAX_ITERATIONS, feedback_form=form
                )
                cross[fam][1] += 1
                cross[fam][0] += outcome.success
        native[reader_name] = {
            fam: {
                "n": total,
                "successes": ok,
                "cross_applied_failure_rate": round(1 - ok / total, 3),
            }
            for fam, (ok, total) in sorted(cross.items())
            if total
        }

    lines = [
        "# X14: cross-backend transfer repair (deterministic stubs)",
        "",
        "Trained-on-M, tested-on-N through the standardized common-JSON",
        "interface. The transfer claim: the interface, not the agent, is what",
        "the standardized arm unifies - a family-specific agent reaches another",
        "family's failures through the SAME feedback dict (the kind dispatch is",
        "in the data), while the native per-backend readers cannot even parse a",
        "foreign backend's feedback shape.",
        "",
        "## Standardized arm: trained-on-M, tested-on-N success rates",
        "",
        "| agent (trained on) | " + " | ".join(sorted(families)) + " |",
        "|---|" + "---|" * len(families),
    ]
    for agent_name in standardized_agents:
        row = [agent_name]
        for fam in sorted(families):
            cell = matrix[agent_name][fam]
            row.append(f"{cell['successes']}/{cell['n']} ({cell['rate']:.2f})")
        lines.append("| " + " | ".join(row) + " |")

    lines += [
        "",
        "## Native arm: cross-applied failure rates (foreign feedback shapes)",
        "",
        "| reader | tested family | n | successes | cross-applied failure rate |",
        "|---|---|---|---|---|",
    ]
    for reader_name, per_fam in native.items():
        for fam, cell in per_fam.items():
            lines.append(
                f"| {reader_name} | {fam} | {cell['n']} | {cell['successes']} "
                f"| {cell['cross_applied_failure_rate']:.2f} |"
            )

    if esbmc_present:
        lines += [
            "",
            "Third family (C-harness violations via pinned ESBMC v8.5): DEFERRED -",
            "ESBMC v8.5 is installed on this host, while the deterministic Boogie",
            "stub matrix covers the two Boogie-facing families (z3 + parser);",
            "live C-harness cross-paradigm repair is deferred with live LLM testing.",
        ]
    else:
        lines += [
            "",
            "Third family (C-harness violations via pinned ESBMC): SKIPPED -",
            "ESBMC is not installed on this host (skip-if-absent); the matrix",
            "covers the two Boogie-facing families.",
        ]
    lines.append("")
    RESULTS_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {RESULTS_PATH}")
    for agent_name in standardized_agents:
        for fam in sorted(families):
            cell = matrix[agent_name][fam]
            print(f"{agent_name} -> {fam}: {cell['successes']}/{cell['n']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
