"""LLM repair statistics: item-level Wilson CIs, Miller (2024) clustered variance,
and exact paired McNemar comparison.

Pure-stdlib post-pass over the checkpointed JSONLs written by `llm_experiment.py`.
Avoids pseudoreplication: when K repeated runs cover the SAME N items, treating
K*N correlated outcomes as independent i.i.d. binomial trials shrinks confidence
intervals artificially by ~sqrt(K). Instead:

- Single run (K = 1): item-level Wilson 95% score interval over N unique items.
- Multi-run (K >= 2): Evan Miller (2024, arXiv:2411.00640) Law of Total Variance
  clustered over unique items (`SE = sqrt(s2_between_item_means / N)`), plus
  explicit within-item vs between-item variance decomposition and per-entry
  flip counts across runs.
- Paired arms (`--paired RUN_A.jsonl RUN_B.jsonl`): exact two-sided McNemar test
  on discordant pairs (b, c) over shared items, plus paired difference and
  per-arm item-level Wilson 95% intervals.

Usage:
  python examples/repair_loop/llm_stats.py RUN1.jsonl [RUN2.jsonl ...]
  python examples/repair_loop/llm_stats.py --paired ARM_A.jsonl ARM_B.jsonl [--out OUT.json]
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path

FAMILY_ORDER = ["wrong-constant", "parse-call", "parse-if", "parse-uninterp", "parse-type"]

Z_95 = 1.959963984540054  # two-sided 95% normal quantile


def wilson_interval(successes: int, n: int, z: float = Z_95) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion (n=0 is a hard error:
    there is no proportion to bound)."""
    if n <= 0:
        raise ValueError(f"wilson_interval requires n >= 1, got {n}")
    p = successes / n
    denom = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denom
    half = (z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def load_runs(paths: list[str]) -> list[tuple[str, dict[str, dict]]]:
    """(source label, uid -> record) per run file; duplicate uids in one file
    are a checkpoint corruption - fail loud."""
    runs: list[tuple[str, dict[str, dict]]] = []
    for raw in paths:
        path = Path(raw)
        records: dict[str, dict] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            if r["uid"] in records:
                raise ValueError(f"{path}: duplicate uid {r['uid']!r} (corrupt checkpoint)")
            records[r["uid"]] = r
        runs.append((path.name, records))
    return runs


def _item_clustered_rate(by_uid: dict[str, list[dict]]) -> dict[str, object]:
    """Item-clustered rate & confidence interval (prevents pseudoreplication)."""
    if not by_uid:
        raise ValueError("cannot compute rate over empty item set")
    n_items = len(by_uid)
    n_tries = sum(len(rows) for rows in by_uid.values())
    successes = sum(1 for rows in by_uid.values() for r in rows if r["success"])

    item_means: list[float] = []
    within_vars: list[float] = []
    k_values: list[int] = []
    for rows in by_uid.values():
        ys = [1.0 if r["success"] else 0.0 for r in rows]
        k_i = len(ys)
        mean_i = sum(ys) / k_i
        item_means.append(mean_i)
        k_values.append(k_i)
        if k_i > 1:
            within_vars.append(sum((y - mean_i) ** 2 for y in ys) / (k_i - 1))

    mean_rate = sum(item_means) / n_items
    if n_items > 1:
        s2_total = sum((m - mean_rate) ** 2 for m in item_means) / (n_items - 1)
        se = math.sqrt(s2_total / n_items)
    else:
        s2_total = 0.0
        se = 0.0

    within_var = sum(within_vars) / len(within_vars) if within_vars else 0.0
    mean_k = sum(k_values) / n_items
    between_var = max(0.0, s2_total - (within_var / mean_k if mean_k > 0 else 0.0))

    if all(k == 1 for k in k_values):
        lo, hi = wilson_interval(successes, n_items)
        method = "item-wilson95"
    else:
        lo = max(0.0, mean_rate - Z_95 * se)
        hi = min(1.0, mean_rate + Z_95 * se)
        method = "miller-clustered95"

    # Item-level Wilson interval uses N = n_items (not K*N), rounded item successes
    item_lo, item_hi = wilson_interval(round(mean_rate * n_items), n_items)
    return {
        "n_items": n_items,
        "n_tries": n_tries,
        "successes": successes,
        "rate": round(mean_rate, 4),
        "se": round(se, 4),
        "ci95": [round(lo, 4), round(hi, 4)],
        "ci_method": method,
        "wilson95": [round(lo, 4), round(hi, 4)],
        "item_wilson95": [round(item_lo, 4), round(item_hi, 4)],
        "between_item_var": round(between_var, 5),
        "within_item_var": round(within_var, 5),
    }


def pooled_stats(runs: list[tuple[str, dict[str, dict]]]) -> dict[str, object]:
    """Per-family and overall item-clustered rates + flip counts across runs."""
    by_family_uid: dict[str, dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    all_by_uid: dict[str, list[dict]] = defaultdict(list)
    for _, records in runs:
        for uid, r in records.items():
            by_family_uid[r["family"]][uid].append(r)
            all_by_uid[uid].append(r)

    families = {
        f: _item_clustered_rate(by_family_uid[f]) for f in FAMILY_ORDER if f in by_family_uid
    }
    extra = sorted(set(by_family_uid) - set(FAMILY_ORDER))
    if extra:
        raise ValueError(f"unknown families outside {FAMILY_ORDER}: {extra} (update FAMILY_ORDER)")

    uids = sorted(set.intersection(*(set(records) for _, records in runs))) if runs else []
    all_uids = sorted({uid for _, records in runs for uid in records})
    missing = {name: sorted(set(all_uids) - set(records)) for name, records in runs}
    missing = {name: uids_ for name, uids_ in missing.items() if uids_}
    flippers = []
    stable = 0
    for uid in uids:
        outcomes = {records[uid]["success"] for _, records in runs if uid in records}
        if len(outcomes) > 1:
            flippers.append(uid)
        else:
            stable += 1

    return {
        "runs": [name for name, _ in runs],
        "n_runs": len(runs),
        "entries_per_run": len(uids),
        "missing_entries": missing,
        "families": families,
        "overall": _item_clustered_rate(all_by_uid),
        "flip": {
            "n_flip_entries": len(flippers),
            "n_stable_entries": stable,
            "flip_uids": flippers,
        },
    }


def mcnemar_exact(run_a: dict[str, dict], run_b: dict[str, dict]) -> dict[str, object]:
    """Exact two-sided McNemar test over shared items between two paired arms."""
    shared = sorted(set(run_a) & set(run_b))
    if not shared:
        raise ValueError("paired comparison requires at least one shared uid")
    n11 = 0
    n00 = 0
    a_only = 0
    b_only = 0
    discordant_uids: dict[str, list[str]] = {"a_only": [], "b_only": []}
    for uid in shared:
        sa = bool(run_a[uid]["success"])
        sb = bool(run_b[uid]["success"])
        if sa and sb:
            n11 += 1
        elif (not sa) and (not sb):
            n00 += 1
        elif sa and not sb:
            a_only += 1
            discordant_uids["a_only"].append(uid)
        else:
            b_only += 1
            discordant_uids["b_only"].append(uid)

    n_disc = a_only + b_only
    if n_disc == 0:
        p_value = 1.0
    else:
        m = min(a_only, b_only)
        p_one = sum(math.comb(n_disc, j) for j in range(m + 1)) * (0.5**n_disc)
        p_value = min(1.0, 2.0 * p_one)

    n = len(shared)
    a_succ = n11 + a_only
    b_succ = n11 + b_only
    delta = (a_succ - b_succ) / n
    # Matched-pair difference SE: sqrt((a_only + b_only - (a_only - b_only)^2 / n)) / n
    var_num = max(0.0, n_disc - ((a_only - b_only) ** 2) / n)
    delta_se = math.sqrt(var_num) / n
    a_lo, a_hi = wilson_interval(a_succ, n)
    b_lo, b_hi = wilson_interval(b_succ, n)

    return {
        "n_shared": n,
        "arm_a": {
            "successes": a_succ,
            "rate": round(a_succ / n, 4),
            "wilson95": [round(a_lo, 4), round(a_hi, 4)],
        },
        "arm_b": {
            "successes": b_succ,
            "rate": round(b_succ / n, 4),
            "wilson95": [round(b_lo, 4), round(b_hi, 4)],
        },
        "contingency": {"both_pass": n11, "a_only": a_only, "b_only": b_only, "both_fail": n00},
        "discordant_uids": discordant_uids,
        "delta": round(delta, 4),
        "delta_se": round(delta_se, 4),
        "delta_ci95": [round(delta - Z_95 * delta_se, 4), round(delta + Z_95 * delta_se, 4)],
        "mcnemar_exact_p": round(p_value, 6),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="X9c/X9 paired and item-clustered LLM stats")
    parser.add_argument("files", nargs="+", help="One or more checkpointed JSONL run files")
    parser.add_argument(
        "--paired",
        action="store_true",
        help="Compare exactly two paired run files via exact McNemar test",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional output JSON path")
    args = parser.parse_args()

    if args.paired:
        if len(args.files) != 2:
            parser.error("--paired requires exactly 2 run files")
        (name_a, run_a), (name_b, run_b) = load_runs(args.files)
        report = {"arm_a_file": name_a, "arm_b_file": name_b, **mcnemar_exact(run_a, run_b)}
        out = args.out or (Path(args.files[0]).parent / "paired-stats.json")
        out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"wrote {out}")
        print(
            f"paired (n={report['n_shared']}): {name_a} {report['arm_a']['successes']}/"
            f"{report['n_shared']} "
            f"({report['arm_a']['rate']:.3f}, Wilson95 {report['arm_a']['wilson95']}) vs "
            f"{name_b} {report['arm_b']['successes']}/{report['n_shared']} "
            f"({report['arm_b']['rate']:.3f}, Wilson95 {report['arm_b']['wilson95']})"
        )
        c = report["contingency"]
        print(
            f"discordant: a_only={c['a_only']} b_only={c['b_only']} "
            f"(both_pass={c['both_pass']}, both_fail={c['both_fail']}), "
            f"delta={report['delta']:+.4f} CI95={report['delta_ci95']}, "
            f"McNemar exact p={report['mcnemar_exact_p']}"
        )
        return 0

    runs = load_runs(args.files)
    sizes = {len(records) for _, records in runs}
    if len(sizes) > 1:
        print(f"warning: run files differ in entry count {sorted(sizes)}", file=sys.stderr)
    stats = pooled_stats(runs)
    out = args.out or (Path(args.files[0]).parent / (Path(args.files[0]).stem + "-stats.json"))
    out.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out}")

    overall = stats["overall"]
    lo, hi = overall["ci95"]
    print(
        f"\n== {len(runs)} run(s), {overall['n_items']} unique items, "
        f"{overall['n_tries']} total tries ({overall['ci_method']}) =="
    )
    print(
        f"item mean {overall['rate']:.3f} ({overall['successes']}/{overall['n_tries']} tries) "
        f"SE={overall['se']:.4f} [95% CI {lo:.3f}, {hi:.3f}]"
    )
    print("\n| family | items | tries | successes | rate | 95% CI |")
    print("|---|---|---|---|---|---|")
    for fam, f in stats["families"].items():
        print(
            f"| {fam} | {f['n_items']} | {f['n_tries']} | {f['successes']} | "
            f"{f['rate']:.3f} | {f['ci95']} |"
        )
    if len(runs) >= 2:
        flip = stats["flip"]
        print(
            f"\nflips: {flip['n_flip_entries']} unstable / "
            f"{flip['n_stable_entries']} stable entries across runs"
        )
        if flip["flip_uids"]:
            print("flip uids: " + ", ".join(flip["flip_uids"]))
    if stats["missing_entries"]:
        print(f"missing entries (reported, not dropped): {stats['missing_entries']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
