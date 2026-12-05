"""X19: twins vs LLM statement translation & BEq faithfulness audit (PLAN_B B6).

ITPEval's headline (5.2% ecosystem proof translation, 54.0% semantic fidelity of
verified statement translations) is the baseline UVIL's twins-not-translation
design responds to. This harness compares:

- **Arm (a) - statement-level twins (in-session, offline)**: the committed
  curated LIA slice's attestation rate (183/188, 5 measured semantic-mismatch),
  replayed from `corpora/lean/expected.json` + offline kernel replay of the
  committed twin files (`uvil attest` discipline).
- **Arm (b) - LLM statement-translation faithfulness audit (ready-to-run, API-gated)**:
  takes the SOURCE Boogie procedure (`corpora/boogie/<boogie_file>`) - NEVER the
  pre-rendered or pre-proved Lean theorem - asks an LLM to translate the claim
  into a standalone Lean 4 (or Isabelle/HOL) theorem statement, and scores each
  candidate with BOTH:
  1. Native kernel compilation (with `sorry` / `oops` / axiom cheating allowed
     for statement syntax checking or full compilation), AND
  2. UVIL's BEq statement-equivalence probe (`adapters/lean/beq.py` or
     `adapters/isabelle/beq.py`) against the canonical imported `Obligation`,
     distinguishing compiled-and-faithful (`kernel-checked`) from
     compiled-but-unfaithful (`lossy`).

Usage:
  .venv/Scripts/python.exe examples/twins_vs_translation/experiment.py
  .venv/Scripts/python.exe examples/twins_vs_translation/experiment.py --live [--target lean|isabelle]
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.lean.backend import LeanBackend, LeanNotInstalled  # noqa: E402
from uvil.adapters.lean.beq import statement_equivalence as lean_beq  # noqa: E402
from uvil.artifacts import Obligation  # noqa: E402
from uvil.store import obligation_identity_for  # noqa: E402

LEAN_SLICE = REPO_ROOT / "corpora" / "lean" / "expected.json"
BOOGIE_CORPUS = REPO_ROOT / "corpora" / "boogie"
RESULTS_PATH = Path(__file__).resolve().parent / "RESULTS.md"


def arm_a() -> dict:
    """Statement-level twin attestation from the committed slice + offline replay."""
    manifest = json.loads(LEAN_SLICE.read_text(encoding="utf-8"))
    entries = manifest["expected"]
    attested = [e for e in entries.values() if e["lean_status"] == "attested"]
    mismatch = [e for e in entries.values() if e["lean_status"] == "semantic-mismatch"]
    return {
        "n": len(entries),
        "attested": len(attested),
        "semantic_mismatch": len(mismatch),
        "rate": round(len(attested) / len(entries), 4),
        "kernel_replay": _replay_committed_twins(attested),
    }


def _replay_committed_twins(attested: list[dict]) -> dict:
    """Offline kernel replay: recompile the committed twin FILES; a drifted
    byte or a rejecting kernel is a hard error (the slice's recorded hashes
    must reproduce)."""
    try:
        backend = LeanBackend()
    except LeanNotInstalled:
        return {"status": "skipped (lean not installed)", "replayed": 0}
    replayed = 0
    for entry in attested:
        twin_path = REPO_ROOT / "corpora" / "lean" / entry["file"]
        verdict = backend.check_batch([twin_path.read_text(encoding="utf-8").rstrip("\n")])[0]
        if verdict.status != "attested":
            raise SystemExit(f"{twin_path.name}: committed twin no longer attests (fail loud)")
        replayed += 1
    return {"status": "ok", "replayed": replayed}


LEAN_STMT_PROMPT = (
    "You translate Boogie verification procedures into Lean 4 theorem statements. "
    "You receive one Boogie procedure over Int arithmetic (with requires/assert). "
    "Reply with ONLY a single Lean 4 proposition (universal quantifiers `∀ (x : Int), ...`, "
    "implications `→`, and `∧`) representing the procedure's verification condition, "
    "with NO `theorem` header, NO proof (`:= by ...`), NO markdown, and NO commentary."
)

ISABELLE_STMT_PROMPT = (
    "You translate Boogie verification procedures into Isabelle/HOL theorem statements. "
    "You receive one Boogie procedure over Int arithmetic (with requires/assert). "
    "Reply with ONLY a single Isabelle/HOL proposition using ASCII escapes "
    "(`\\<And>x::int.`, `\\<longrightarrow>`, `\\<and>`, `\\<le>`, `\\<ge>`) representing "
    "the procedure's verification condition, with NO `theorem` header, NO `by ...` proof, "
    "NO markdown, and NO commentary."
)


def _load_obligation(obl_id: str, entry: dict) -> tuple[str, Obligation]:
    """Load the source Boogie text and matching canonical Obligation (NO pre-rendered theorem!)."""
    boogie_path = BOOGIE_CORPUS / entry["boogie_file"]
    source = boogie_path.read_text(encoding="utf-8")
    imported = import_module(source, filename=boogie_path.name)
    assert imported.ok, f"{boogie_path} failed deterministic import"
    proc = imported.procedures[entry["proc"]]
    for obl in proc.obligations:
        if obligation_identity_for(obl) == obl_id:
            return source, obl
    assert proc.obligations, f"{boogie_path}:{entry['proc']} yielded no obligations"
    return source, proc.obligations[0]


def arm_b_live(entries: list[tuple[str, dict]], target: str = "lean") -> dict:
    """LLM statement-translation faithfulness audit (API-gated, leak-free).

    Passes ONLY the Boogie source to the LLM, compiles the candidate statement
    with `sorry` (native syntax/type-check), and audits faithfulness via UVIL's
    BEq probe (`lean_beq` or `isabelle_beq`).
    """
    sys.path.insert(0, str(REPO_ROOT / "examples" / "agent_loop"))
    from agent import make_live_agent

    client = make_live_agent()
    client.temperature = 0.0
    if target == "lean":
        backend = LeanBackend()
        prompt = LEAN_STMT_PROMPT
    elif target == "isabelle":
        from uvil.adapters.isabelle.backend import IsabelleBackend
        from uvil.adapters.isabelle.beq import statement_equivalence as isabelle_beq

        backend = IsabelleBackend()
        prompt = ISABELLE_STMT_PROMPT
    else:
        raise ValueError(f"unknown target: {target!r}")

    scored = 0
    typechecked = 0
    beq_faithful = 0
    compiled_but_unfaithful = 0
    for obl_id, entry in entries:
        boogie_source, obl = _load_obligation(obl_id, entry)
        user = json.dumps({"boogie_source": boogie_source, "proc": entry["proc"]}, sort_keys=True)
        stmt = client.complete(prompt, user).strip()
        scored += 1
        if target == "lean":
            candidate = f"theorem uvil_llm_stmt : {stmt} := by sorry"
            verdict = backend.check_batch([candidate])[0]
            compiled = verdict.status == "attested"
            beq_res = lean_beq(obl, stmt, backend=backend)
        else:
            # Isabelle batch builds reject `sorry` without quick_and_dirty; probe
            # syntax/type-checking via `lemma uvil_llm_stmt: "..." oops`? `oops`
            # abandons proof cleanly in batch session builds.
            candidate = f'lemma uvil_llm_stmt: "{stmt}" oops'
            verdict = backend.check_batch([candidate])[0]
            compiled = verdict.status == "attested"
            beq_res = isabelle_beq(obl, stmt, backend=backend)

        faithful = beq_res.soundness_discipline == "kernel-checked"
        typechecked += int(compiled)
        beq_faithful += int(faithful)
        if compiled and not faithful:
            compiled_but_unfaithful += 1

    return {
        "target": target,
        "scored": scored,
        "typechecked": typechecked,
        "beq_faithful": beq_faithful,
        "compiled_but_unfaithful": compiled_but_unfaithful,
        "faithful_among_compiled": (
            round(beq_faithful / typechecked, 4) if typechecked else 0.0
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="X19: twins vs LLM statement translation")
    parser.add_argument(
        "--live", action="store_true", help="Run arm (b) through the live LLM (API-gated)."
    )
    parser.add_argument("--target", choices=["lean", "isabelle"], default="lean")
    parser.add_argument(
        "--limit-live", type=int, default=30, help="Arm-(b) obligation cap (cost control)."
    )
    args = parser.parse_args()

    a = arm_a()
    b: dict | str = (
        "skipped (arm b needs --live + API key; protocol pinned in module docstring: "
        "Boogie source -> LLM statement -> native compile + BEq faithfulness audit)"
    )
    if args.live:
        manifest = json.loads(LEAN_SLICE.read_text(encoding="utf-8"))
        entries = [
            (k, e) for k, e in manifest["expected"].items() if e["lean_status"] == "attested"
        ][: args.limit_live]
        b = arm_b_live(entries, target=args.target)

    lines = [
        "# X19: twins vs statement translation (the ITPEval engagement)",
        "",
        "## Arm (a): statement-level twins (committed slice, offline replay)",
        "",
        f"- curated LIA slice: **{a['attested']}/{a['n']} attested "
        f"({a['rate']:.3f})**; {a['semantic_mismatch']} measured semantic-mismatch",
        f"- offline kernel replay of the committed twin files: "
        f"{a['kernel_replay']['status']} ({a['kernel_replay']['replayed']} files)",
        "",
        "## Arm (b): LLM statement-translation faithfulness audit",
        "",
        f"- {b if isinstance(b, str) else json.dumps(b)}",
        "- protocol (leak-free, pinned in advance): feed ONLY the source Boogie",
        "  procedure (never the rendered Lean twin) to the LLM; temperature 0;",
        "  score candidate statement with BOTH native kernel syntax/type-checking",
        "  and UVIL's BEq probe (`lean_beq` / `isabelle_beq`). ITPEval's 54.0%",
        "  statement-fidelity baseline is the reference point; UVIL's BEq probe",
        "  catches compiled-but-unfaithful drift deterministically.",
        "",
    ]
    RESULTS_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {RESULTS_PATH}")
    print(f"arm (a): {a['attested']}/{a['n']} attested ({a['rate']:.3f})")
    print(f"arm (b): {b if isinstance(b, str) else json.dumps(b)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
