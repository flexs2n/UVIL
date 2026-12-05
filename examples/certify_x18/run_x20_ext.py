"""X20 end-to-end verification on `corpora/boogie_ext` bounded quantifiers.

Runs the 30 new `bounded-quant` obligations (`gen_bquant_*.bpl`) through:
1. `check(..., backend="z3", discipline="roundtrip")`
2. `check_lean(..., beq=True)`
3. `check_isabelle(...)` (skip-if-absent if UVIL_ISABELLE not set)
4. `translator_evidence` + `classify_state` + `certify(classification)`
   (`Certificates.lean` kernel check)

Uses a TemporaryDirectory so no raw CAS blob trees pollute the repository.
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.isabelle.backend import IsabelleNotInstalled  # noqa: E402
from uvil.check.certificates import certify  # noqa: E402
from uvil.check.core import check, record  # noqa: E402
from uvil.check.guarantees import classify_state  # noqa: E402
from uvil.check.isabelle import check_isabelle, record_isabelle  # noqa: E402
from uvil.check.lean import check_lean, record_lean  # noqa: E402
from uvil.check.translator import translator_evidence  # noqa: E402
from uvil.ledger import Ledger  # noqa: E402
from uvil.store import ContentStore  # noqa: E402

CORPUS_EXT = REPO_ROOT / "corpora" / "boogie_ext" / "generated"
OUT = Path(__file__).resolve().parent / "x20_ext_RESULTS.md"


def main() -> int:
    bquant_files = sorted(CORPUS_EXT.glob("gen_bquant_*.bpl"))
    if not bquant_files:
        raise SystemExit(f"no gen_bquant_*.bpl files under {CORPUS_EXT}")

    obligations = []
    for path in bquant_files:
        imported = import_module(path.read_text(encoding="utf-8"), filename=path.name)
        assert imported.ok, f"{path} failed import"
        obligations.extend(imported.obligations)

    with tempfile.TemporaryDirectory(prefix="uvil-x20-") as tmp:
        state = Path(tmp) / "state"
        store = ContentStore(state)
        ledger = Ledger(state / "ledger.jsonl")

        t0 = time.monotonic()
        z3_res = check(obligations, backend="z3", discipline="roundtrip")
        record(z3_res, store, ledger)
        t_z3 = round(time.monotonic() - t0, 2)

        assert z3_res.run is not None
        z3_counts: dict[str, int] = {}
        for v in z3_res.run.verdicts:
            z3_counts[v.status] = z3_counts.get(v.status, 0) + 1

        t0 = time.monotonic()
        lean_res = check_lean(obligations, beq=True)
        record_lean(lean_res, store, ledger)
        t_lean = round(time.monotonic() - t0, 2)
        beq_checked = sum(
            1 for e in lean_res.evidence if e.soundness_discipline == "kernel-checked"
        )
        lean_mismatch = sum(
            1 for d in lean_res.diagnostics if d.kind == "semantic-mismatch"
        )
        lean_unproved = sum(1 for d in lean_res.diagnostics if d.kind == "unproved")

        isa_summary: str
        try:
            t0 = time.monotonic()
            isa_res = check_isabelle(obligations)
            record_isabelle(isa_res, store, ledger)
            t_isa = round(time.monotonic() - t0, 2)
            isa_attested = len(isa_res.proofs)
            isa_mismatch = sum(
                1 for d in isa_res.diagnostics if d.kind == "semantic-mismatch"
            )
            isa_unproved = sum(1 for d in isa_res.diagnostics if d.kind == "unproved")
            isa_summary = (
                f"{isa_attested} attested / {isa_mismatch} semantic-mismatch / "
                f"{isa_unproved} unproved ({t_isa}s)"
            )
        except IsabelleNotInstalled:
            isa_summary = "skipped (Isabelle not configured)"

        translator_evidence(store, ledger)
        classification = classify_state(store, ledger)
        t0 = time.monotonic()
        cert, _src, digest = certify(classification)
        t_cert = round(time.monotonic() - t0, 2)

    lines = [
        "# X20 end-to-end: `bounded-quant` family (`corpora/boogie_ext`)",
        "",
        f"- files: {len(bquant_files)}, obligations: {len(obligations)}",
        f"- Z3 (`--discipline roundtrip`): {z3_counts} ({t_z3}s)",
        f"- Lean 4 (`--beq`): {len(lean_res.proofs)} kernel-attested, "
        f"{beq_checked} BEq kernel-checked, {lean_mismatch} semantic-mismatch, "
        f"{lean_unproved} unproved (incl. 10 refutable + hyp if omega-incomplete) ({t_lean}s)",
        f"- Isabelle2025: {isa_summary}",
        f"- Guarantee classification: counts={classification.counts}, "
        f"scope=|S|={len(classification.scope_ids)}, g4_emitted={classification.g4_emitted}, "
        f"g4_blockers={len(classification.g4_blockers)}",
        f"- `Certificates.lean` kernel check: accepted {len(cert.obligations)} obligations "
        f"({t_cert}s, digest `{digest[:16]}...`)",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    if "UVIL_ISABELLE" not in os.environ and Path(r"C:\Isabelle2025\isabelle.cmd").exists():
        os.environ["UVIL_ISABELLE"] = r"C:\Isabelle2025\isabelle.cmd"
    raise SystemExit(main())
