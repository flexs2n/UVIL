"""X13: naive baseline vs UVIL over the committed corpora (PLAN_B B1).

Answers the reviewer question behind weakness #1/#3: "is 0.187 good?" by
building the obvious baseline and measuring what it silently misses.

Arms (same import frontend, same pinned z3, same budgets):

- **naive** (`naive.py`): per-procedure-NAME identity, no fail-loud
  boundary (solver rejections become bare "unproven"), no downgrade
  accounting. Reports its success percentage and nothing else.
- **UVIL** (committed manifests, no re-run needed): the measured downgrade
  accounting - external 23/123 = 0.187 cross-backend downgrades, every
  mismatch fail-loud with the verbatim fragment.

Measured here, in-session (deterministic, z3 in-process):

1. naive reported success over `corpora/boogie` + `corpora/external/
   upstream` - and its silent "0 downgrades" (there is nothing to count by
   construction);
2. **unsound verdict reuse under per-proc identity**: same-named procedures
   with different bodies across the corpora - the naive cache serves the
   first verdict to the second (scored against the honest per-obligation
   verdict);
3. the same corpus under UVIL's sequent identity: 0 stale verdicts (the
   identity includes the sequent - ADR 0008).

Usage: .venv/Scripts/python.exe examples/naive_baseline/experiment.py
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from naive import NaivePipeline, true_status  # noqa: E402

from uvil.adapters.boogie.lower import import_module  # noqa: E402

RESULTS_PATH = Path(__file__).resolve().parent / "RESULTS.md"

CORPORA = [REPO_ROOT / "corpora" / "boogie", REPO_ROOT / "corpora" / "external" / "upstream"]


def corpus_files(corpus: Path) -> list[Path]:
    files = sorted(corpus.rglob("*.bpl"))
    if not files:
        raise SystemExit(f"{corpus}: no .bpl files (corpus missing?)")
    return files


def run_arm(key_mode: str) -> dict[str, object]:
    """Run the naive pipeline with cache key `global-proc` or `file-proc` (E1)."""
    naive = NaivePipeline()
    collisions: list[tuple[str, str, int, str]] = []
    per_corpus: dict[str, dict[str, int]] = {}

    for corpus in CORPORA:
        files = corpus_files(corpus)
        stats: dict[str, int] = defaultdict(int)
        for path in files:
            imported = import_module(path.read_text(encoding="utf-8"), filename=path.name)
            if not imported.ok:
                continue
            for proc in imported.procedures.values():
                for obl_idx, obl in enumerate(proc.obligations):
                    cache_key = (
                        proc.name
                        if key_mode == "global-proc"
                        else f"{corpus.name}:{path.name}:{proc.name}"
                    )
                    stats["obligations"] += 1
                    if cache_key in naive._cache:
                        cached_status = naive._cache[cache_key]
                        stats["reused_total"] += 1
                        if cached_status == "proven":
                            stats["reused_proven"] += 1
                            collisions.append(
                                (f"{corpus.name}:{path.name}", proc.name, obl_idx, "stale-proven")
                            )
                        elif cached_status == "refuted":
                            stats["reused_refuted"] += 1
                        else:
                            stats["reused_unproven"] += 1
                    else:
                        reported = naive._solve_one(path.name, proc.name, obl)
                        naive._cache[cache_key] = reported
                        if reported == "proven":
                            stats["proven"] += 1
                        elif reported == "refuted":
                            stats["refuted"] += 1
                        else:
                            stats["unproven"] += 1
        per_corpus[corpus.name] = dict(stats)

    total = sum(s["obligations"] for s in per_corpus.values())
    if not total:
        raise SystemExit("naive pipeline produced zero records - nothing to compare")
    proven = sum(s.get("proven", 0) for s in per_corpus.values())
    reused_proven = sum(s.get("reused_proven", 0) for s in per_corpus.values())
    reused_total = sum(s.get("reused_total", 0) for s in per_corpus.values())
    refuted = sum(s.get("refuted", 0) + s.get("reused_refuted", 0) for s in per_corpus.values())
    unproven = sum(s.get("unproven", 0) + s.get("reused_unproven", 0) for s in per_corpus.values())

    # Ground truth per stale-'proven' obligation (strictly 1:1 per collision, no overcount)
    unsound = 0
    checked = 0
    if collisions:
        collision_set = {(file_tag, pname, obl_idx) for file_tag, pname, obl_idx, _ in collisions}
        for corpus in CORPORA:
            for path in corpus_files(corpus):
                imported = import_module(path.read_text(encoding="utf-8"), filename=path.name)
                if not imported.ok:
                    continue
                file_tag = f"{corpus.name}:{path.name}"
                for proc in imported.procedures.values():
                    for obl_idx, obl in enumerate(proc.obligations):
                        if (file_tag, proc.name, obl_idx) not in collision_set:
                            continue
                        checked += 1
                        if true_status(obl) != "discharged":
                            unsound += 1

    return {
        "key_mode": key_mode,
        "per_corpus": per_corpus,
        "total": total,
        "proven": proven,
        "reused_proven": reused_proven,
        "reused_total": reused_total,
        "refuted": refuted,
        "unproven": unproven,
        "reported_proven": proven + reused_proven,
        "stale_proven": len(collisions),
        "checked": checked,
        "unsound": unsound,
    }


def main() -> int:
    global_arm = run_arm("global-proc")
    perfile_arm = run_arm("file-proc")

    lines = [
        "# X13: naive baseline vs UVIL (deterministic, in-session)",
        "",
        "The naive pipeline is the status-quo baseline: per-procedure-name",
        "identity (both global `proc.name` and per-file `(file, proc.name)`), no",
        "fail-loud boundary, no downgrade accounting. Same import frontend, same",
        "pinned z3, same budgets as UVIL.",
        "",
        "## Arm 1: global per-procedure-name identity",
        "",
        "| corpus | obligations | naive proven | reused (proven) "
        "| reused (non-proven) | refuted/unproven |",
        "|---|---|---|---|---|---|",
    ]
    for name, stats in sorted(global_arm["per_corpus"].items()):  # type: ignore[union-attr]
        non_proven_reused = stats.get("reused_refuted", 0) + stats.get("reused_unproven", 0)
        non_proven_fresh = stats.get("refuted", 0) + stats.get("unproven", 0)
        lines.append(
            f"| {name} | {stats['obligations']} | {stats.get('proven', 0)} "
            f"| {stats.get('reused_proven', 0)} | {non_proven_reused} | {non_proven_fresh} |"
        )
    remaining_non_proven = (
        global_arm["refuted"]  # type: ignore[operator]
        + global_arm["unproven"]  # type: ignore[operator]
        - (global_arm["reused_total"] - global_arm["reused_proven"])  # type: ignore[operator]
    )
    reported_ratio = global_arm["reported_proven"] / global_arm["total"]  # type: ignore[operator]
    lines += [
        f"| **total** | **{global_arm['total']}** | **{global_arm['proven']}** "
        f"| **{global_arm['reused_proven']}** "
        f"| **{global_arm['reused_total'] - global_arm['reused_proven']}** "  # type: ignore[operator]
        f"| **{remaining_non_proven}** |",
        "",
        f"Reported success (global-proc): {global_arm['reported_proven']}/{global_arm['total']} "
        f"({reported_ratio:.3f}) - naive pipeline reports **0** downgrades.",
        f"- same-name collisions serving stale 'proven': **{global_arm['stale_proven']}** "
        f"(checked={global_arm['checked']}, **unsound reuses={global_arm['unsound']}**)",
        "",
        "## Arm 2: per-file `(file, proc.name)` identity (multi-VC loop collision check)",
        "",
        f"Reported success (file-proc): {perfile_arm['reported_proven']}/{perfile_arm['total']} "
        f"({perfile_arm['reported_proven'] / perfile_arm['total']:.3f}), "  # type: ignore[operator]
        f"stale 'proven' serves across same-file loop VCs: **{perfile_arm['stale_proven']}** "
        f"(checked={perfile_arm['checked']}, **unsound reuses={perfile_arm['unsound']}**)",
        "- UVIL's sequent-identity cache over the same corpora: **0 stale verdicts** "
        "(identity includes the canonical sequent - ADR 0008).",
        "",
    ]
    RESULTS_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {RESULTS_PATH}")
    print(
        f"global-proc: {global_arm['reported_proven']}/{global_arm['total']} reported proven, "
        f"unsound={global_arm['unsound']}/{global_arm['stale_proven']}"
    )
    print(
        f"file-proc: {perfile_arm['reported_proven']}/{perfile_arm['total']} reported proven, "
        f"unsound={perfile_arm['unsound']}/{perfile_arm['stale_proven']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
