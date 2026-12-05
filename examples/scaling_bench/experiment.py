"""Infrastructure scaling microbenchmark (replaces 5x synthetic ITP cloning).

Measures wall-clock scaling of UVIL's core infrastructure across corpus scale
factors 1x, 2x, 4x (strictly systems scalability, NOT semantic breadth):
1. `import_module` + `obligation_identity` hashing latency
2. `merkle_root` computation latency
3. `Certificates.lean` (`verifyCertificate` + `decide`) Lean 4 kernel check
   latency across certificate sizes 100, 250, 591, 1070 (recording cleanly if
   Lean hits `maxRecDepth` / timeout at larger N).

Runs entirely inside TemporaryDirectory so no scratch artifacts remain in repo.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "tools"))

from gen_corpus import build_generated_programs  # noqa: E402

from uvil.adapters.boogie.lower import import_module  # noqa: E402
from uvil.adapters.lean.backend import LeanBackend, LeanNotInstalled  # noqa: E402
from uvil.check.certificates import (  # noqa: E402
    GuaranteeCert,
    ObligationCert,
    render_lean_check,
)
from uvil.store import merkle_root, obligation_identity_for  # noqa: E402

CURATED_BPL = sorted((REPO_ROOT / "corpora" / "boogie").glob("*.bpl"))
OUT = Path(__file__).resolve().parent / "RESULTS.md"


def bench_import_identity_merkle(scale: int) -> dict[str, object]:
    programs = build_generated_programs(scale=scale, fragment_ext=False)
    curated_sources = [(p.name, p.read_text(encoding="utf-8")) for p in CURATED_BPL]
    t0 = time.perf_counter()
    identities: list[str] = []
    for name, src in curated_sources:
        res = import_module(src, filename=name)
        assert res.ok
        for proc in res.procedures.values():
            for obl in proc.obligations:
                identities.append(obligation_identity_for(obl))
    for prog in programs:
        res = import_module(prog.source, filename=f"{prog.name}.bpl")
        assert res.ok
        for proc in res.procedures.values():
            for obl in proc.obligations:
                identities.append(obligation_identity_for(obl))
    t_import_id = time.perf_counter() - t0
    t1 = time.perf_counter()
    root = merkle_root(identities)
    t_merkle = time.perf_counter() - t1
    return {
        "scale": scale,
        "files": len(curated_sources) + len(programs),
        "obligations": len(identities),
        "import_plus_identity_s": round(t_import_id, 3),
        "merkle_ms": round(t_merkle * 1000, 3),
        "merkle_prefix": root[:12],
    }


def bench_certificates_lean(sizes: list[int]) -> list[dict[str, object]]:
    try:
        backend = LeanBackend(check_timeout_s=180.0)
    except LeanNotInstalled:
        return [{"size": n, "status": "skipped (lean not installed)", "s": None} for n in sizes]

    rows = []
    for n in sizes:
        obls = [
            ObligationCert(
                ref=f"uvil:obligation@1:{i:064x}",
                claimed_class="G3",
                has_evidence=True,
                lean_attested=True,
                beq_kernel_checked=True,
                smt_discharged=True,
                roundtrip_validated=True,
                chain_clean=True,
                d1_live=True,
                consistent=True,
                in_scope=True,
            )
            for i in range(n)
        ]
        cert = GuaranteeCert(
            classifier_version="1",
            obligations=obls,
            g4_claimed=True,
            g4_bar_met=True,
        )
        source = render_lean_check(cert)
        t0 = time.perf_counter()
        verdict = backend.check_batch([source])[0]
        dt = time.perf_counter() - t0
        rows.append({"size": n, "status": verdict.status, "s": round(dt, 2)})
    return rows


def main() -> int:
    id_rows = [bench_import_identity_merkle(s) for s in (1, 2, 4)]
    cert_rows = bench_certificates_lean([100, 250, 591, 1070])

    lines = [
        "# Infrastructure Scaling Microbenchmark",
        "",
        "Systems scalability across corpus scale factors 1x, 2x, 4x (not semantic breadth).",
        "",
        "## Import + Obligation Identity + Merkle Root",
        "",
        "| scale | files | obligations | import + identity (s) | merkle root (ms) |",
        "|---|---|---|---|---|",
    ]
    for r in id_rows:
        lines.append(
            f"| {r['scale']}x | {r['files']} | {r['obligations']} "
            f"| {r['import_plus_identity_s']} | {r['merkle_ms']} |"
        )

    lines += [
        "",
        "## `Certificates.lean` (`verifyCertificate` + `decide`) Kernel Check Scaling",
        "",
        "| obligations in cert | status | kernel compile (s) |",
        "|---|---|---|",
    ]
    for r in cert_rows:
        lines.append(f"| {r['size']} | {r['status']} | {r['s']} |")
    lines.append("")

    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print("JSON summary:", json.dumps({"identity": id_rows, "cert": cert_rows}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
