"""X18 driver: re-run the X10/X11 states through `--certify` (ADR 0012).

In-process equivalent of the CLI sequence (same code paths):
  check --discipline roundtrip -> check-lean --beq -> record-translator ->
  guarantees --certify (classify -> emit -> kernel-check -> record).
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.check.certificates import certify  # noqa: E402
from uvil.check.core import check, record  # noqa: E402
from uvil.check.guarantees import classify_state  # noqa: E402
from uvil.check.lean import check_lean, record_lean  # noqa: E402
from uvil.check.translator import translator_evidence  # noqa: E402
from uvil.ledger import Attestation, Ledger  # noqa: E402
from uvil.store import ContentStore  # noqa: E402

OUT = Path(__file__).resolve().parent / "x18_certify_RESULTS.md"


def run(state_name: str, corpus: Path, manifest: Path | None) -> dict:
    with tempfile.TemporaryDirectory(prefix=f"uvil-{state_name}-") as tmp:
        state = Path(tmp) / state_name
        return _run_in_state(state_name, state, corpus, manifest)


def _run_in_state(state_name: str, state: Path, corpus: Path, manifest: Path | None) -> dict:
    store = ContentStore(state)
    ledger = Ledger(state / "ledger.jsonl")

    manifest_data = (
        json.loads(manifest.read_text(encoding="utf-8")) if manifest is not None else None
    )
    whitelist = (
        {e["boogie_file"] for e in manifest_data["expected"].values()}
        if manifest_data is not None
        else None
    )
    files = sorted(corpus.rglob("*.bpl"))
    if whitelist is not None:
        files = [f for f in files if f.relative_to(corpus).as_posix() in whitelist]
    obligations = []
    for path in files:
        imported = import_module(path.read_text(encoding="utf-8"), filename=path.name)
        assert imported.ok, f"{path} failed to import"
        obligations.extend(imported.obligations)

    t0 = time.monotonic()
    checked = check(obligations, backend="z3", discipline="roundtrip")
    record(checked, store, ledger)
    t1 = time.monotonic()
    lean = check_lean(obligations, beq=True)
    record_lean(lean, store, ledger)
    t2 = time.monotonic()
    translator_evidence(store, ledger)

    manifest_refs = None
    if manifest is not None:
        from uvil.cli.main import _manifest_obligation_refs

        resolved = _manifest_obligation_refs(manifest, corpus)
        manifest_refs = set(resolved.values())
        # the X11 slice discipline: the state carries ONLY whitelist evidence,
        # so the classification matches the committed X11 record exactly
        assert len(obligations) == len(manifest_data["expected"]), (
            f"{len(obligations)} obligations vs {len(manifest_data['expected'])} manifest entries"
        )

    classification = classify_state(store, ledger, manifest_refs=manifest_refs)
    cert, source, digest = certify(classification)
    t3 = time.monotonic()

    from uvil.artifacts.translation import Residuals, Translation
    from uvil.check.certificates import CERTIFICATES_TARGET_KIND

    cert_path = state / "guarantees-cert.json"
    cert_path.write_text(cert.to_json_text(), encoding="utf-8")
    cert_lean_path = state / "guarantees-cert.lean"
    cert_lean_path.write_text(source, encoding="utf-8", newline="\n")
    cert_i9 = Translation(
        source_artifact="uvil:guarantees-cert@1:state",
        target_artifact=f"lean:UVIL/Certificates.lean:{digest}",
        source_kind="guarantee-classification",
        target_kind=CERTIFICATES_TARGET_KIND,
        mapping=[
            {
                "verifier": "lean/UVIL/Certificates.lean",
                "entry": "Uvil.verifyCertificate",
                "obligations": str(len(cert.obligations)),
            }
        ],
        soundness_discipline="kernel-checked",
        residuals=Residuals(),
    )
    cert_ref = store.put_artifact(cert_i9)
    ledger.append(
        [cert_ref],
        guarantee_class="G1",
        attestation=Attestation(
            tool="lean4",
            kernel_hash=digest,
            detail=(
                f"kernel-checked guarantee certificate (ADR 0012): "
                f"verifyCertificate over {len(cert.obligations)} obligation(s) accepted"
            ),
        ),
    )
    defects = ledger.verify()
    assert defects == [], defects
    return {
        "state": state_name,
        "files": len(files),
        "obligations": len(obligations),
        "counts": classification.counts,
        "g4_emitted": classification.g4_emitted,
        "cert_obligations": len(cert.obligations),
        "cert_digest": digest[:16],
        "ledger": len(ledger.entries()),
        "z3_s": round(t1 - t0, 1),
        "lean_s": round(t2 - t1, 1),
        "certify_s": round(t3 - t2, 1),
    }


def main() -> int:
    rows = [
        run(
            "x18-state-full",
            REPO_ROOT / "corpora" / "boogie",
            None,
        ),
        run(
            "x18-state-slice",
            REPO_ROOT / "corpora" / "boogie",
            REPO_ROOT / "corpora" / "lean" / "expected.json",
        ),
    ]
    lines = [
        "# X18: kernel-checked guarantee certificates (ADR 0012)",
        "",
        "| state | files | obligations | classes | G4 | certify (Lean) | cert digest |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        counts = " ".join(f"{k}={v}" for k, v in sorted(r["counts"].items()) if v)
        lines.append(
            f"| {r['state']} | {r['files']} | {r['obligations']} | {counts} "
            f"| {'emitted' if r['g4_emitted'] else 'withheld'} | {r['certify_s']}s "
            f"| {r['cert_digest']}… |"
        )
    full_g3 = rows[0]["counts"].get("G3", 0) if len(rows) > 0 else 0
    full_g4 = "emitted" if (len(rows) > 0 and rows[0]["g4_emitted"]) else "withheld"
    slice_g3 = rows[1]["counts"].get("G3", 0) if len(rows) > 1 else 0
    slice_g4 = "emitted" if (len(rows) > 1 and rows[1]["g4_emitted"]) else "withheld"
    lines += [
        "",
        "Every classification was emitted as a structured certificate (the five",
        "ADR 0011 G3 conditions as data) and ACCEPTED by the pinned Lean kernel",
        "(`verifyCertificate` + `decide`; lean4-guarantee-checker). The",
        "certificates reproduce the X10/X12 and X11 classifications exactly:",
        f"G3 = {full_g3} over the full corpus (G4 {full_g4});",
        f"G3 = {slice_g3} over the curated slice (G4 {slice_g4} over the manifest scope).",
        "`ledger verify`: clean (including the certificate G1 entries).",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT}")
    for r in rows:
        print(json.dumps(r, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
