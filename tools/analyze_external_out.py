"""Analyze the 50 committed out-of-subset Boogie files in `corpora/external/upstream_out/`.

Records ONLY what is directly observed on disk across the 50 deterministic
out-of-subset sample files (first sorted 50 of 637 out-of-subset files in
`PROVENANCE.json`): exact `import_module` diagnostic kinds, parser failure
reasons, and source-construct frequencies.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))

from uvil.adapters.boogie.lower import import_module  # noqa: E402

OUT_DIR = REPO_ROOT / "corpora" / "external" / "upstream_out"
PROVENANCE_PATH = REPO_ROOT / "corpora" / "external" / "PROVENANCE.json"
OUT_MD = REPO_ROOT / "corpora" / "external" / "OUT_OF_SUBSET_BREAKDOWN.md"

CONSTRUCT_PATTERNS: dict[str, re.Pattern[str]] = {
    "procedure_call_or_yield": re.compile(r"\b(?:call|async|yield)\b"),
    "if_branch": re.compile(r"\bif\s*\("),
    "while_loop": re.compile(r"\bwhile\s*\("),
    "goto_or_label": re.compile(r"\bgoto\b"),
    "axiom_or_function_decl": re.compile(r"^\s*(?:axiom|function)\b", re.MULTILINE),
    "type_or_const_decl": re.compile(r"^\s*(?:type|const)\b", re.MULTILINE),
    "global_var_decl": re.compile(r"^\s*var\b", re.MULTILINE),
    "bitvector_type_or_lit": re.compile(r"\bbv\d+\b|\d+bv\d+"),
    "quantifier_forall_exists": re.compile(r"\b(?:forall|exists)\b"),
    "map_or_array_syntax": re.compile(r"\[[^\]]+\]\s*(?:int|bool|ref|\w+)"),
}


def _classify_diag(msg: str) -> str:
    low = msg.lower()
    if "outside the accepted subset" in low:
        if "type " in low:
            return "unsupported type (e.g., bv32, name, custom types)"
        if "expression token" in low:
            return "unsupported expression operator (e.g., *, bitvec/map ops)"
        return "unsupported construct/character outside accepted subset"
    if "unexpected character" in low or "unexpected token" in low:
        return "unsupported lexical token / syntax"
    if "expected" in low:
        return (
            "unsupported Boogie declaration/statement grammar (var/type/const/axiom/call/goto/if)"
        )
    return "other parse/import diagnostic"


def main() -> int:
    files = sorted(OUT_DIR.glob("*.bpl"))
    if not files:
        raise SystemExit(f"no .bpl files found in {OUT_DIR}")

    prov = json.loads(PROVENANCE_PATH.read_text(encoding="utf-8"))
    diag_kinds: Counter[str] = Counter()
    diag_buckets: Counter[str] = Counter()
    constructs: Counter[str] = Counter()
    per_file_sample: list[tuple[str, str, str]] = []

    for path in files:
        src = path.read_text(encoding="utf-8")
        for cname, pat in CONSTRUCT_PATTERNS.items():
            if pat.search(src):
                constructs[cname] += 1
        res = import_module(src, filename=path.name)
        assert not (res.ok and res.obligations), f"{path.name} unexpectedly imported!"
        for d in res.diagnostics:
            diag_kinds[d.kind] += 1
            diag_buckets[_classify_diag(d.native_message)] += 1
        first_msg = (
            res.diagnostics[0].native_message.splitlines()[0][:90] if res.diagnostics else ""
        )
        per_file_sample.append(
            (path.name, res.diagnostics[0].kind if res.diagnostics else "-", first_msg)
        )

    lines = [
        "# Upstream Boogie Out-of-Subset Diagnostic Breakdown",
        "",
        f"- Upstream scan (`PROVENANCE.json`, commit `{prov['upstream_commit'][:8]}`): "
        f"**{prov['scan']['files_scanned']}** scanned (`Test/**/*.bpl`) → "
        f"**{prov['scan']['in_subset_files']}** in-subset (all committed) / "
        f"**{prov['scan']['out_of_subset_files']}** out-of-subset.",
        f"- Analyzed sample on disk: **{len(files)}** deterministic sorted files in "
        "`upstream_out/`.",
        "",
        "## Source constructs present in the 50 committed out-of-subset files",
        "",
        "| construct | files (/50) |",
        "|---|---|",
    ]
    for cname, cnt in constructs.most_common():
        lines.append(f"| `{cname}` | {cnt} |")

    lines += [
        "",
        "## Importer fail-loud I7 diagnostics",
        "",
        "| diagnostic kind / bucket | count |",
        "|---|---|",
    ]
    for kind, cnt in diag_kinds.most_common():
        lines.append(f"| kind `{kind}` | {cnt} |")
    for bucket, cnt in diag_buckets.most_common():
        lines.append(f"| {bucket} | {cnt} |")

    lines += ["", "## Sample first-diagnostic lines (first 15 files)", ""]
    for fname, kind, msg in per_file_sample[:15]:
        lines.append(f"- `{fname}` (`{kind}`): `{msg}`")
    lines.append("")

    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"wrote {OUT_MD} ({len(files)} files analyzed)")
    print("constructs:", dict(constructs))
    print("diag_kinds:", dict(diag_kinds))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
