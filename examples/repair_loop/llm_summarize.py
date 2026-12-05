"""Summarize X9 live-LLM repair runs (JSONL records -> metrics table).

Reads one or more checkpointed JSONL files from llm_experiment.py, groups by
(arm, model), and reports per family: n, loop successes, claim-preserving
successes (final source still contains an assert), plus token totals and
mean per-call latency. Writes summary JSON next to the inputs and prints a
markdown table (this is what EXPERIMENTS.md and fig6 cite).

Usage:
  python examples/repair_loop/llm_summarize.py llm_runs/x9a-standardized.jsonl ...
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

PARSE_FAMILIES = {"parse-if", "parse-call", "parse-uninterp", "parse-type"}
FAMILY_ORDER = ["wrong-constant", "parse-call", "parse-if", "parse-uninterp", "parse-type"]


def main() -> int:
    records: list[dict] = []
    for path in sys.argv[1:]:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if line.strip():
                records.append(json.loads(line))
    groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in records:
        groups[(r["arm"], r["model"])].append(r)

    summary = []
    for (arm, model), rs in sorted(groups.items()):
        by_family: dict[str, list[dict]] = defaultdict(list)
        for r in rs:
            by_family[r["family"]].append(r)
        entry = {
            "arm": arm,
            "model": model,
            "total": len(rs),
            "successes": sum(1 for r in rs if r["success"]),
            "claim_kept": sum(1 for r in rs if r["claim_kept"]),
            "llm_errors": sum(1 for r in rs if str(r["stop_reason"]).startswith("exception")),
            "total_prompt_tokens": sum(r["prompt_tokens"] for r in rs),
            "total_completion_tokens": sum(r["completion_tokens"] for r in rs),
            "mean_latency_s": round(
                sum(r["latency_s"] for r in rs) / max(1, sum(r["llm_calls"] for r in rs)), 2
            ),
            "families": {
                fam: {
                    "n": len(rows),
                    "successes": sum(1 for r in rows if r["success"]),
                    "claim_kept": sum(1 for r in rows if r["claim_kept"]),
                }
                for fam, rows in sorted(by_family.items())
            },
        }
        summary.append(entry)

    first = Path(sys.argv[1])
    out = first.parent / f"{first.stem}-summary.json"
    out.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out}")
    for e in summary:
        print(f"\n== {e['arm']} / {e['model']} ==")
        print("| family | n | loop success | claim-preserving |")
        print("|---|---|---|---|")
        for fam in FAMILY_ORDER:
            f = e["families"].get(fam)
            if f:
                print(
                    f"| {fam} | {f['n']} | {f['successes']} | {f['claim_kept']} |"
                )
        print(
            f"| **total** | {e['total']} | {e['successes']} | {e['claim_kept']} |"
        )
        print(
            f"tokens: {e['total_prompt_tokens']} prompt + "
            f"{e['total_completion_tokens']} completion; "
            f"mean {e['mean_latency_s']} s/call; llm-errors {e['llm_errors']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
