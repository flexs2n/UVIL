"""X22: Dafny 4.9.0 multi-program ingestion & cross-backend lowering corpus.

Exercises UVIL's pinned Dafny 4.9.0 frontend (`adapters/boogie/dafny.py`) over
18 realistic Dafny `.dfy` programs:
- 8 in-subset straight-line integer methods (6 valid + 2 intentional refutable)
  that lower cleanly through `DafnyFrontend.translate` + `subset_slice` into
  UVIL I4 obligations and run across Z3, Lean 4 (`--beq`), Isabelle2025, and
  `Certificates.lean` G3;
- 10 out-of-subset Dafny programs (short-circuit `&&` `if`-lowering,
  Dafny-emitted `if` guard blocks, `LitInt`/divmod wrapper, `array<int>` +
  loop, `seq<int>`, heap `class` + `modifies this`, unbounded array `forall`,
  recursive `function`, `set<int>`) that verify natively in Dafny 4.9.0 but
  fail loud as `I7` parse diagnostics at UVIL's Boogie subset boundary.

Measures:
1. Native `dafny verify` status vs UVIL `DafnyFrontend.translate` + `subset_slice`
   (counting exact dropped memory-model boilerplate lines);
2. Import success vs fail-loud `I7` parse diagnostics (measured Dafny->UVIL
   import downgrade rate);
3. Cross-backend checks on imported obligations: Z3 (`--discipline roundtrip`),
   Lean 4 (`--beq`), Isabelle2025 (if configured), and `Certificates.lean` G3;
4. Agreement between native Dafny verification and UVIL Z3 (zero hard
   disagreements).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.dafny import (  # noqa: E402
    PINNED_DAFNY,
    DafnyFrontend,
    subset_slice,
)
from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.boogie.parser import BoogieParseError  # noqa: E402
from uvil.adapters.isabelle.backend import IsabelleNotInstalled  # noqa: E402
from uvil.artifacts import artifact_id  # noqa: E402
from uvil.check.certificates import certify  # noqa: E402
from uvil.check.core import check, record  # noqa: E402
from uvil.check.guarantees import classify_state  # noqa: E402
from uvil.check.isabelle import check_isabelle, record_isabelle  # noqa: E402
from uvil.check.lean import check_lean, record_lean  # noqa: E402
from uvil.check.translator import translator_evidence  # noqa: E402
from uvil.ledger import Ledger  # noqa: E402
from uvil.store import ContentStore  # noqa: E402

CORPUS_DIR = REPO_ROOT / "corpora" / "dafny"

DAFNY_PROGRAMS: list[tuple[str, str, str, str]] = [
    # (filename, subset_class, expected_native, source)
    # --- 10 in-subset straight-line integer methods (8 verified + 2 refutable) ---
    (
        "vec_push.dfy",
        "in-subset",
        "verified",
        """method VecPush(len: int, cap: int) returns (len2: int)
  requires len < cap
  ensures len2 == len + 1
{
  len2 := len + 1;
  assert len2 <= cap;
}
""",
    ),
    (
        "triangle_bound.dfy",
        "in-subset",
        "verified",
        """method TriangleBound(a: int, b: int, c: int)
  requires a <= b && b <= c
{
  assert a <= c;
}
""",
    ),
    (
        "bounded_step.dfy",
        "out-of-subset",
        "verified",
        """method BoundedStep(pos: int, step: int, limit: int) returns (nextPos: int)
  requires pos + step <= limit
{
  nextPos := pos + step;
  assert nextPos <= limit;
}
""",
    ),
    (
        "swap_assert.dfy",
        "in-subset",
        "verified",
        """method SwapAssert(x: int, y: int) returns (a: int, b: int)
  requires x >= y
{
  a := y;
  b := x;
  assert b >= a;
}
""",
    ),
    (
        "arith_comm.dfy",
        "in-subset",
        "verified",
        """method ArithComm(a: int, b: int)
{
  assert a + b == b + a;
}
""",
    ),
    (
        "arith_assoc.dfy",
        "in-subset",
        "verified",
        """method ArithAssoc(a: int, b: int, c: int)
{
  assert (a + b) + c == a + (b + c);
}
""",
    ),
    (
        "cancel_add.dfy",
        "in-subset",
        "verified",
        """method CancelAdd(x: int, k: int) returns (y: int)
{
  y := x + k;
  assert y - k == x;
}
""",
    ),
    (
        "affine_shift.dfy",
        "out-of-subset",
        "verified",
        """method AffineShift(x: int, lo: int, hi: int) returns (y: int)
  requires lo <= x && x <= hi
{
  y := x + 1;
  assert lo + 1 <= y && y <= hi + 1;
}
""",
    ),
    (
        "refutable_step.dfy",
        "in-subset",
        "failed",
        """method BadStep(len: int, cap: int) returns (len2: int)
  requires len <= cap
{
  len2 := len + 1;
  assert len2 <= cap;
}
""",
    ),
    (
        "refutable_bound.dfy",
        "in-subset",
        "failed",
        """method BadBound(a: int, b: int)
  requires a <= b
{
  assert a + 1 <= b;
}
""",
    ),
    # --- 8 out-of-subset Dafny programs (all native-verified; loud I7 downgrades) ---
    (
        "divmod_const.dfy",
        "out-of-subset",
        "verified",
        """method DivMod3(a: int)
{
  assert (a / 3) * 3 + (a % 3) == a;
}
""",
    ),
    (
        "clamp_if.dfy",
        "out-of-subset",
        "verified",
        """method Clamp(x: int, lo: int, hi: int) returns (r: int)
  requires lo <= hi
  ensures lo <= r && r <= hi
{
  r := if x < lo then lo else if x > hi then hi else x;
  assert lo <= r && r <= hi;
}
""",
    ),
    (
        "array_sum.dfy",
        "out-of-subset",
        "verified",
        """method ArrayPrefixCheck(a: array<int>)
  requires a.Length > 0
  requires a[0] >= 0
{
  var i := 0;
  while i < a.Length
    invariant 0 <= i <= a.Length
  {
    i := i + 1;
  }
  assert i == a.Length;
}
""",
    ),
    (
        "seq_append.dfy",
        "out-of-subset",
        "verified",
        """method SeqAppend(s: seq<int>, x: int) returns (t: seq<int>)
  ensures |t| == |s| + 1
{
  t := s + [x];
  assert |t| == |s| + 1;
}
""",
    ),
    (
        "heap_counter.dfy",
        "out-of-subset",
        "verified",
        """class Counter {
  var value: int
  constructor() ensures value == 0 { value := 0; }
  method Inc() modifies this ensures value == old(value) + 1 {
    value := value + 1;
    assert value == old(value) + 1;
  }
}
""",
    ),
    (
        "forall_array.dfy",
        "out-of-subset",
        "verified",
        """method AllNonNeg(a: array<int>)
  requires forall i :: 0 <= i < a.Length ==> a[i] >= 0
{
  assert a.Length == 0 || a[0] >= 0;
}
""",
    ),
    (
        "recursive_sum.dfy",
        "out-of-subset",
        "verified",
        """function SumTo(n: nat): nat
  decreases n
{
  if n == 0 then 0 else n + SumTo(n - 1)
}

method CheckSum() {
  assert SumTo(3) == 6;
}
""",
    ),
    (
        "set_cardinality.dfy",
        "out-of-subset",
        "verified",
        """method SetGrow(s: set<int>, x: int) returns (t: set<int>)
  ensures |t| <= |s| + 1
{
  t := s + {x};
  assert |t| <= |s| + 1;
}
""",
    ),
]


def native_verify(executable: str, dfy_path: Path) -> str:
    """Run `dafny verify` on a single .dfy file."""
    proc = subprocess.run(
        [executable, "verify", str(dfy_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    out = (proc.stdout + proc.stderr).strip()
    if proc.returncode == 0 and "0 errors" in out:
        return "verified"
    return "failed"


def main() -> int:
    if "UVIL_ISABELLE" not in os.environ:
        import shutil

        found_isa = shutil.which("isabelle")
        if found_isa:
            os.environ["UVIL_ISABELLE"] = found_isa

    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    for stale in CORPUS_DIR.glob("*.dfy"):
        stale.unlink()

    frontend = DafnyFrontend()
    ver = frontend.version()
    assert ver == PINNED_DAFNY, f"expected {PINNED_DAFNY}, got {ver}"

    entries: dict[str, dict[str, object]] = {}
    all_in_subset_obls = []
    per_file_obls: dict[str, list] = {}
    total_dropped_lines = 0
    native_disagreements = 0

    for fname, expected_subset, expected_native, source in DAFNY_PROGRAMS:
        dfy_path = CORPUS_DIR / fname
        dfy_path.write_text(source, encoding="utf-8", newline="\n")

        nat = native_verify(frontend.executable, dfy_path)
        assert nat == expected_native, f"{fname}: native={nat}, expected={expected_native}"

        boogie_text = frontend.translate(dfy_path)
        sliced, dropped = subset_slice(boogie_text)
        total_dropped_lines += dropped
        try:
            imported = import_module(sliced, filename=fname)
            lex_err: str | None = None
        except BoogieParseError as exc:
            imported = None
            lex_err = str(exc)

        if imported is not None and imported.ok and imported.obligations:
            import_outcome = "imported"
            obls = imported.obligations
            per_file_obls[fname] = obls
            all_in_subset_obls.extend(obls)
            diag_kinds: list[str] = []
            diag_note = ""
        else:
            import_outcome = "out-of-subset"
            obls = []
            if lex_err is not None:
                diag_kinds = ["parse"]
                diag_note = lex_err.splitlines()[0]
            elif imported is not None and imported.diagnostics:
                diag_kinds = sorted({d.kind for d in imported.diagnostics})
                diag_note = imported.diagnostics[0].native_message.splitlines()[0]
            else:
                diag_kinds = ["empty"]
                diag_note = "no obligations extracted"

        entries[fname] = {
            "file": fname,
            "expected_subset": expected_subset,
            "native_status": nat,
            "dropped_boilerplate_lines": dropped,
            "import_outcome": import_outcome,
            "obligations": len(obls),
            "diagnostic_kinds": diag_kinds,
            "diagnostic_note": diag_note[:100],
        }

    with tempfile.TemporaryDirectory(prefix="uvil-dafny-x22-") as tmp:
        state = Path(tmp) / "state"
        store = ContentStore(state)
        ledger = Ledger(state / "ledger.jsonl")

        z3_res = check(all_in_subset_obls, backend="z3", discipline="roundtrip")
        record(z3_res, store, ledger)
        lean_res = check_lean(all_in_subset_obls, beq=True)
        record_lean(lean_res, store, ledger)
        try:
            isa_res = check_isabelle(all_in_subset_obls)
            record_isabelle(isa_res, store, ledger)
            isa_attested = len(isa_res.proofs)
            isa_mismatch = sum(1 for d in isa_res.diagnostics if d.kind == "semantic-mismatch")
            isa_unproved = sum(1 for d in isa_res.diagnostics if d.kind == "unproved")
        except IsabelleNotInstalled:
            isa_attested = 0
            isa_mismatch = 0
            isa_unproved = 0

        translator_evidence(store, ledger)
        classification = classify_state(store, ledger)
        cert, _src, digest = certify(classification)

        assert z3_res.run is not None
        verdict_by_ref = {v.obligation_ref: v.status for v in z3_res.run.verdicts}
        for fname, obls in per_file_obls.items():
            statuses = [verdict_by_ref[artifact_id(o)] for o in obls]
            all_discharged = all(s == "discharged" for s in statuses)
            any_refuted = any(s == "refuted" for s in statuses)
            nat = entries[fname]["native_status"]
            if nat == "verified" and any_refuted:
                native_disagreements += 1
            if nat == "failed" and all_discharged:
                native_disagreements += 1
            entries[fname]["z3_statuses"] = statuses

    imported_files = sum(1 for e in entries.values() if e["import_outcome"] == "imported")
    out_files = len(entries) - imported_files
    lean_attested = len(lean_res.proofs)
    lean_beq_checked = sum(
        1 for e in lean_res.evidence if e.soundness_discipline == "kernel-checked"
    )
    lean_mismatch = sum(1 for d in lean_res.diagnostics if d.kind == "semantic-mismatch")

    summary = {
        "meta": {
            "dafny_pin": PINNED_DAFNY,
            "files": len(entries),
            "imported_files": imported_files,
            "out_of_subset_files": out_files,
            "import_downgrade_rate": round(out_files / len(entries), 4),
            "total_dropped_boilerplate_lines": total_dropped_lines,
            "obligations_imported": len(all_in_subset_obls),
            "native_z3_disagreements": native_disagreements,
            "lean_attested": lean_attested,
            "lean_beq_kernel_checked": lean_beq_checked,
            "lean_mismatch": lean_mismatch,
            "isabelle_attested": isa_attested,
            "isabelle_mismatch": isa_mismatch,
            "isabelle_unproved": isa_unproved,
            "classification_counts": classification.counts,
            "cert_digest_prefix": digest[:16],
        },
        "expected": entries,
    }
    (CORPUS_DIR / "expected.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    verified_discharged = sum(
        1
        for e in entries.values()
        if e["import_outcome"] == "imported"
        and e["native_status"] == "verified"
        and all(s == "discharged" for s in e.get("z3_statuses", []))
    )
    failed_refuted = sum(
        1
        for e in entries.values()
        if e["import_outcome"] == "imported"
        and e["native_status"] == "failed"
        and any(s == "refuted" for s in e.get("z3_statuses", []))
    )

    lines = [
        "# X22: Dafny 4.9.0 Multi-Program Ingestion Results",
        "",
        f"- Dafny pin: `{PINNED_DAFNY}`, total `.dfy` files: **{len(entries)}** "
        f"(**{imported_files}** imported cleanly, **{out_files}** failed loud as `I7`)",
        f"- Measured Dafny->UVIL import downgrade rate: **{out_files}/{len(entries)} = "
        f"{out_files / len(entries):.4f}**",
        f"- Total `subset_slice` dropped memory-model boilerplate lines (counted, never hidden): "
        f"**{total_dropped_lines}**",
        f"- Imported obligations: **{len(all_in_subset_obls)}**",
        f"- Native Dafny vs UVIL Z3 disagreements: **{native_disagreements}** "
        f"({verified_discharged} verified/discharged, {failed_refuted} failed/refuted)",
        f"- Lean 4 (`--beq`): **{lean_attested}** kernel-attested, "
        f"**{lean_beq_checked}** BEq kernel-checked, **{lean_mismatch}** semantic-mismatch",
        f"- Isabelle2025: **{isa_attested}** HOL-attested, **{isa_mismatch}** semantic-mismatch, "
        f"**{isa_unproved}** unproved",
        f"- Guarantee classification: `{classification.counts}`, "
        f"`Certificates.lean` kernel-checked ({len(cert.obligations)} obligations, "
        f"digest `{digest[:16]}...`)",
        "",
        "| file | expected subset | native Dafny | dropped lines "
        "| UVIL outcome | obligations | Z3 / diagnostic |",
        "|---|---|---|---|---|---|---|",
    ]
    for fname, e in sorted(entries.items()):
        detail = (
            ", ".join(e["z3_statuses"])
            if "z3_statuses" in e
            else f"{', '.join(e['diagnostic_kinds'])}: `{e['diagnostic_note']}`"
        )
        lines.append(
            f"| `{fname}` | {e['expected_subset']} | {e['native_status']} "
            f"| {e['dropped_boilerplate_lines']} | {e['import_outcome']} "
            f"| {e['obligations']} | {detail} |"
        )
    lines.append("")
    (CORPUS_DIR / "RESULTS.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
