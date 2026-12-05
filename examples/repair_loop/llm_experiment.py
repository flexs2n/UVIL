"""X9: live LLM repair agents over the two-arm harness (Fireworks AI et al).

X4a's two-arm experiment re-run with a LIVE LLM agent instead of
deterministic stubs. Same 105-entry subset as the stub run (30 generated
wrong-constant z3 refutations + 75 parse-corpus entries), same harness
(`run_loop`), same two feedback arms:

- standardized: ONE agent over common-JSON feedback (I7 diagnostics + I6
  counterexamples);
- native: the same agent code over raw backend text (raw parser errors,
  verbatim z3 model).

Connection resolution is `../agent_loop`'s `make_live_agent()` (Fireworks AI
preset: FIREWORKS_API_KEY + UVIL_AGENT_MODEL; OpenAI; Anthropic; Ollama;
generic). temperature 0; max 3 loop iterations = at most 3 LLM calls per
entry. Token usage and per-call latency are recorded per entry.

Metrics per entry: loop success (the harness's mechanical criterion),
claim-preserving success (the final source still contains an assert - the
loop also accepts claim-deleting rewrites as "de-scoped" successes, so the
 distinction is reported), iterations, stop reason, tokens. Raw records go
to a checkpointed JSONL (a re-run resumes); the summary is a JSON file.

X9c multi-seed protocol (PLAN_A_BREADTH.md A2): `--runs k` writes one
JSONL per run (`-run<k>` suffix), `--seed` fixes each run's deterministic
entry order, `--temperature` passes the sampling temperature through to the
live client (default 0). Pool the runs with `llm_stats.py` (Wilson 95%
CIs + per-entry flip counts).

Usage:
  python examples/repair_loop/llm_experiment.py --arm standardized \
      --out llm_runs/x9a-standardized [--limit-refuted N] [--parse-per-family N]
  python examples/repair_loop/llm_experiment.py --arm standardized \
      --out llm_runs/x9c --runs 5 --seed 20260914 --temperature 0.7
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from experiment import build_subsets  # noqa: E402
from harness import COMMON_FORM, NATIVE_FORM, run_loop  # noqa: E402
from llm_agents import LLMRepairer  # noqa: E402

from uvil.adapters.boogie.parser import BoogieParseError  # noqa: E402

FAILURES_DIR = REPO_ROOT / "corpora" / "failures"
MAX_ITERATIONS = 3
PARSE_FAMILIES = {"parse-if", "parse-call", "parse-uninterp", "parse-type"}


def family_of(entry_id: str, family_map: dict[str, str]) -> str:
    if entry_id in family_map:
        return family_map[entry_id]
    if entry_id.startswith("refuted/"):
        return "wrong-constant"
    return entry_id


def load_family_map() -> dict[str, str]:
    manifest = json.loads((FAILURES_DIR / "expected.json").read_text(encoding="utf-8"))
    return {eid: e["family"] for eid, e in manifest["expected"].items()}


def subsample(
    entries: list[tuple[str, str, str]],
    family_map: dict[str, str],
    limit_refuted: int,
    parse_per_family: int,
) -> list[tuple[str, str, str, str]]:
    """Deterministic subsample: the first N wrong-constant instances, then M
    per parse family. Returns (uid, entry_id, backend, source) - wrong-
    constant entries share one entry_id, so instance indexes uniquify them
    for checkpoint/resume."""
    counts: dict[str, int] = defaultdict(int)
    instances: dict[str, int] = defaultdict(int)
    out: list[tuple[str, str, str, str]] = []
    for entry_id, entry_backend, source in entries:
        fam = family_of(entry_id, family_map)
        uid = entry_id
        if entry_id not in family_map:
            instances[entry_id] += 1
            uid = f"{entry_id}#{instances[entry_id]}"
        eligible = (fam == "wrong-constant" and counts[fam] < limit_refuted) or (
            fam in PARSE_FAMILIES and counts[fam] < parse_per_family
        )
        if eligible:
            out.append((uid, entry_id, entry_backend, source))
            counts[fam] += 1
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="X9: live LLM two-arm repair")
    parser.add_argument("--arm", choices=["standardized", "native"], required=True)
    parser.add_argument("--out", type=Path, required=True, help="JSONL records file")
    parser.add_argument("--limit-refuted", type=int, default=30)
    parser.add_argument("--parse-per-family", type=int, default=75)
    parser.add_argument(
        "--temperature",
        type=float,
        default=0.0,
        help="Sampling temperature passed to the live client (default 0; "
        "temperature 0 is not a determinism guarantee - X9c measures that).",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=1,
        help="Number of independent runs (X9c protocol): writes one JSONL per "
        "run, suffixed -run<k> before the extension.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=0,
        help="Base seed for the per-run deterministic entry order "
        "(run k uses seed+k); recorded in every record.",
    )
    parser.add_argument(
        "--quality",
        action="store_true",
        help="Post-pass mode: run the X9d fix-quality classification "
        "(fix_quality.py) over the --out JSONL(s) instead of the live loop.",
    )
    args = parser.parse_args()
    if args.runs < 1:
        parser.error("--runs must be >= 1")

    if args.quality:
        import fix_quality

        paths = (
            [args.out]
            if args.runs == 1
            else [
                args.out.with_name(f"{args.out.stem}-run{k + 1}{args.out.suffix}")
                for k in range(args.runs)
            ]
        )
        missing = [p for p in paths if not p.exists()]
        if missing:
            parser.error(f"--quality run file(s) not found: {missing}")
        report = fix_quality.quality_pass(paths)
        for run, counts in sorted(report["runs"].items()):
            print(f"{run}: {counts}")
        return 0

    model = os.environ.get("UVIL_AGENT_MODEL", "(unset)")
    form = COMMON_FORM if args.arm == "standardized" else NATIVE_FORM
    family_map = load_family_map()
    entries = subsample(build_subsets(), family_map, args.limit_refuted, args.parse_per_family)

    for run_index in range(args.runs):
        run_no = run_index + 1
        if args.runs == 1:
            out = args.out
        else:
            out = args.out.with_name(f"{args.out.stem}-run{run_no}{args.out.suffix}")
        order = list(entries)
        if args.seed:
            rng = random.Random(args.seed + run_index)
            rng.shuffle(order)
        _run_once(
            out=out,
            entries=order,
            arm=args.arm,
            form=form,
            model=model,
            temperature=args.temperature,
            run_no=run_no if args.runs > 1 else None,
            seed=args.seed,
            family_map=family_map,
        )
    return 0


def _run_once(
    out: Path,
    entries: list[tuple[str, str, str, str]],
    arm: str,
    form: str,
    model: str,
    temperature: float,
    run_no: int | None,
    seed: int,
    family_map: dict[str, str],
) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    done: set[str] = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            if line.strip():
                done.add(json.loads(line)["uid"])
    print(f"arm={arm} model={model} entries={len(entries)} resume={len(done)} -> {out}")

    with out.open("a", encoding="utf-8") as sink:
        for uid, entry_id, entry_backend, source in entries:
            if uid in done:
                continue
            fam = family_of(entry_id, family_map)
            agent = LLMRepairer(temperature=temperature)
            started = time.monotonic()
            error = None
            try:
                outcome = run_loop(source, agent, max_iterations=MAX_ITERATIONS, feedback_form=form)
                success, iterations, stop = outcome.success, outcome.iterations, outcome.stop_reason
                final_source = outcome.final_source
            except (BoogieParseError, Exception) as exc:
                success, iterations, stop = False, 0, f"exception: {type(exc).__name__}"
                final_source, error = None, str(exc)[:400]
            record = {
                "uid": uid,
                "entry_id": entry_id,
                "family": fam,
                "backend": entry_backend,
                "arm": arm,
                "model": model,
                "temperature": temperature,
                "run": run_no,
                "seed": seed,
                "max_tokens": getattr(agent.client, "max_tokens", None),
                "success": success,
                "claim_kept": bool(
                    success and final_source is not None and "assert" in final_source
                ),
                "iterations": iterations,
                "stop_reason": stop,
                "error": error,
                "llm_calls": agent.calls,
                "prompt_tokens": agent.prompt_tokens,
                "completion_tokens": agent.completion_tokens,
                "latency_s": round(agent.latency_s, 3),
                "wall_s": round(time.monotonic() - started, 3),
                "final_source": final_source,
            }
            sink.write(json.dumps(record, sort_keys=True) + "\n")
            sink.flush()
            print(
                f"{'ok ' if success else 'FAIL'} {entry_id} it={iterations} stop={stop}"
                f" tok={record['prompt_tokens']}+{record['completion_tokens']}"
            )
    print(f"done: {out}")


if __name__ == "__main__":
    raise SystemExit(main())
