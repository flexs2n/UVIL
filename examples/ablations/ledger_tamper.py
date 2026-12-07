"""X15c: ledger-tamper ablation - `uvil ledger verify` catches tampering
(PLAN_B B4; the trust-ledger claim under attack, deterministically).

Builds a real minimal state (fresh workspace, one z3-checked corpus file -
its verdicts in the CAS, a G1 ledger entry over them), copies the journal,
and applies two tamper modes:

1. **detail tamper**: edit one entry's attestation detail in the copy
   (the recorded claim is silently rewritten);
2. **entry deletion**: drop the LAST entry from the copy (history
   truncation - the case `verify()` alone cannot see, recorded as the
   ablation's finding, closed by the `--expect-head` anchor).

`Ledger.verify()` must catch the detail tamper outright, and the truncation
under the anchor discipline; any UNDETECTED tamper (with the anchor) exits
1 - the ablation exists to try to break the chain, and an undetected break
is a soundness finding, never a pass.

Usage: .venv/Scripts/python.exe examples/ablations/ledger_tamper.py
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.ledger import Ledger  # noqa: E402
from uvil.store import ContentStore  # noqa: E402

CORPUS_FILES = [
    REPO_ROOT / "corpora" / "boogie" / "arith_identities.bpl",
    REPO_ROOT / "corpora" / "boogie" / "min_max_abs.bpl",
]


def build_state(state: Path) -> None:
    from uvil.adapters.boogie.lower import import_module
    from uvil.check.core import check, record

    store = ContentStore(state)
    ledger = Ledger(state / "ledger.jsonl")
    for corpus_file in CORPUS_FILES:
        imported = import_module(corpus_file.read_text(encoding="utf-8"), filename=corpus_file.name)
        assert imported.ok
        checked = check(imported.obligations, backend="z3")
        record(checked, store, ledger)
    if ledger.verify() != []:
        raise SystemExit("fresh state failed its own verify - aborting the ablation")


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="uvil-tamper-") as tmp:
        state = Path(tmp) / "state"
        build_state(state)
        original = (state / "ledger.jsonl").read_text(encoding="utf-8")

        # --- tamper 1: rewrite an attestation detail -------------------------
        copy1 = Path(tmp) / "tampered-detail.jsonl"
        entries = [json.loads(line) for line in original.splitlines() if line.strip()]
        entries[-1]["attestation"]["detail"] = "tampered: verdicts upgraded after the fact"
        copy1.write_text(
            "".join(json.dumps(e, sort_keys=True) + "\n" for e in entries), encoding="utf-8"
        )
        defects_detail = Ledger(copy1).verify()

        # --- tamper 2: delete an entry (history rewrite) ---------------------
        copy2 = Path(tmp) / "tampered-deleted.jsonl"
        lines = [line for line in original.splitlines() if line.strip()]
        if len(lines) < 2:
            raise SystemExit("expected >1 ledger entries in the fresh state")
        copy2.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
        defects_deleted = Ledger(copy2).verify()
        # the anchor discipline (external head hash, e.g. recorded by CI):
        # WITHOUT it, deleting the LAST entry leaves a valid shorter chain -
        # the ablation's recorded finding; WITH it, truncation is caught
        pristine_head = json.loads(lines[-1])["entry_hash"]
        defects_deleted_anchored = Ledger(copy2).verify(expected_head=pristine_head)

        print(f"detail tamper: {len(defects_detail)} defect(s) detected")
        for d in defects_detail:
            print(f"  - {d}")
        print(f"entry deletion (no anchor): {len(defects_deleted)} defect(s) detected")
        for d in defects_deleted:
            print(f"  - {d}")
        print(
            f"entry deletion (with --expect-head anchor): "
            f"{len(defects_deleted_anchored)} defect(s) detected"
        )
        for d in defects_deleted_anchored:
            print(f"  - {d}")

        lines = [
            "# X15c: ledger-tamper ablation (the chain under attack)",
            "",
            f"- fresh state: {len(entries)} entries, `verify()` clean",
            f"- detail tamper (claim rewritten post-hoc): **{len(defects_detail)} "
            "defect(s) caught** (entry_hash mismatch - the tampered entry is named)",
            f"- entry deletion of the TAIL entry, no anchor: **{len(defects_deleted)} "
            "defect(s) caught** - a truncated chain still verifies clean: the "
            "chain requires an EXTERNAL head anchor for truncation evidence",
            f"- entry deletion with the `--expect-head` anchor (the recorded "
            f"pristine head): **{len(defects_deleted_anchored)} defect(s) caught** "
            "(head mismatch)",
            "Finding (recorded, not hidden): `verify()` alone detects mid-chain",
            "tampering but not TAIL TRUNCATION; truncation evidence requires an",
            "external anchor (`ledger verify --expect-head <hash>`, added with",
            "this ablation; journal format unchanged).",
            "",
        ]
        out = Path(__file__).resolve().parent / "ledger_tamper_RESULTS.md"
        out.write_text("\n".join(lines), encoding="utf-8")
        print(f"wrote {out}")

        if not defects_detail:
            raise SystemExit("UNDETECTED mid-chain tamper - fail loud")
        if not defects_deleted_anchored:
            raise SystemExit("UNDETECTED truncation under the anchor - fail loud")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
