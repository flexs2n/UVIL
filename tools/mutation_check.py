"""Cross-platform AST mutation testing for UVIL verdict-mapping and soundness core.

Targets the trust-critical functions:
- `verdict_status` (`src/uvil/adapters/smt/backends.py`)
- `esbmc_status` (`src/uvil/adapters/esbmc/backend.py`)
- `lean_status` (`src/uvil/adapters/lean/backend.py`)
- `isabelle_status` (`src/uvil/adapters/isabelle/backend.py`)
- `obligation_identity`, `obligation_identity_for` (`src/uvil/store/identity.py`)
- `substitute` (`src/uvil/adapters/_common.py`)
- `check_spec_strength_semantic` (`src/uvil/adapters/smt/strength.py`)
- `classify_state`, `_classify_one` (`src/uvil/check/guarantees.py`)
- `_iteration_count` (`src/uvil/adapters/esbmc/import_c.py`)

Runs inside an isolated temporary copy of `src/` (`sys.path.insert(0, tmp_src)`)
so the workspace tree is never modified on disk.
"""

from __future__ import annotations

import argparse
import ast
import copy
import datetime as dt
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC_ROOT = REPO_ROOT / "src"
REPORT_PATH = REPO_ROOT / "docs" / "mutation-report.md"


@dataclass(frozen=True)
class TargetSpec:
    rel_path: str
    functions: tuple[str, ...]
    test_paths: tuple[str, ...]


TARGETS: tuple[TargetSpec, ...] = (
    TargetSpec(
        "uvil/adapters/smt/backends.py",
        ("verdict_status",),
        ("tests/test_check.py", "tests/test_phase1_phase2_regressions.py"),
    ),
    TargetSpec(
        "uvil/adapters/esbmc/backend.py",
        ("esbmc_status",),
        ("tests/test_esbmc.py",),
    ),
    TargetSpec(
        "uvil/adapters/lean/backend.py",
        ("lean_status",),
        ("tests/test_lean_check.py",),
    ),
    TargetSpec(
        "uvil/adapters/isabelle/backend.py",
        ("isabelle_status",),
        ("tests/test_isabelle.py",),
    ),
    TargetSpec(
        "uvil/store/identity.py",
        ("obligation_identity", "obligation_identity_for"),
        ("tests/test_store.py", "tests/test_vcgen.py"),
    ),
    TargetSpec(
        "uvil/adapters/_common.py",
        ("substitute",),
        ("tests/test_vcgen.py", "tests/test_strata.py", "tests/test_lean_slice.py"),
    ),
    TargetSpec(
        "uvil/adapters/smt/strength.py",
        ("check_spec_strength_semantic",),
        ("tests/test_strength.py",),
    ),
    TargetSpec(
        "uvil/check/guarantees.py",
        ("_classify_one", "classify_state"),
        ("tests/test_guarantees.py",),
    ),
    TargetSpec(
        "uvil/adapters/esbmc/import_c.py",
        ("_iteration_count",),
        ("tests/test_esbmc.py", "tests/test_phase1_phase2_regressions.py"),
    ),
)

_STR_FLIPS: dict[str, str] = {
    "discharged": "open",
    "refuted": "open",
    "open": "discharged",
    "timeout": "discharged",
    "unsat": "sat",
    "sat": "unsat",
    "attested": "failed",
    "verified": "violated",
    "violated": "verified",
    "uvil.identity@1": "uvil.identity@0",
    "spec": "spec_mut",
    "semantics_model": "semantics_model_mut",
    "program_fragment": "program_fragment_mut",
    "profile_version": "profile_version_mut",
    "theories": "theories_mut",
    "sequent": "sequent_mut",
    "oblid:": "mutid:",
    "lossy": "shadow-validated",
    "shadow-validated": "lossy",
    "G3": "G1",
    "G2": "G1",
    "G1": "G0",
    "forall": "exists",
    "exists": "forall",
    "var": "const",
}


@dataclass
class Mutant:
    func: str
    line: int
    desc: str
    source: str


def _inside_augassign_inc(parent_map: dict[ast.AST, ast.AST], node: ast.AST) -> bool:
    cur = parent_map.get(node)
    while cur is not None:
        if isinstance(cur, ast.AugAssign):
            return True
        cur = parent_map.get(cur)
    return False


def _generate_mutants(src_text: str, func_names: tuple[str, ...]) -> list[Mutant]:
    tree = ast.parse(src_text)
    parent_map: dict[ast.AST, ast.AST] = {}
    for p in ast.walk(tree):
        for ch in ast.iter_child_nodes(p):
            parent_map[ch] = p

    # Collect candidate mutation sites inside target functions.
    sites: list[tuple[str, int, str, list[int], ast.AST]] = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef) or node.name not in func_names:
            continue
        fname = node.name
        for sub in ast.walk(node):
            # Skip docstrings
            if (
                isinstance(sub, ast.Expr)
                and isinstance(sub.value, ast.Constant)
                and isinstance(sub.value.value, str)
            ):
                continue
            if isinstance(sub, ast.Compare) and len(sub.ops) == 1:
                op = sub.ops[0]
                if isinstance(op, (ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Is, ast.IsNot)):
                    sites.append((fname, sub.lineno, f"flip {type(op).__name__}", [], sub))
            elif isinstance(sub, ast.BoolOp) and isinstance(sub.op, (ast.And, ast.Or)):
                sites.append((fname, sub.lineno, f"flip {type(sub.op).__name__}", [], sub))
            elif isinstance(sub, ast.UnaryOp) and isinstance(sub.op, ast.Not):
                sites.append((fname, sub.lineno, "drop unary not", [], sub))
            elif isinstance(sub, ast.Constant):
                if isinstance(sub.value, str) and sub.value in _STR_FLIPS:
                    sites.append(
                        (
                            fname,
                            sub.lineno,
                            f"str {sub.value!r} -> {_STR_FLIPS[sub.value]!r}",
                            [],
                            sub,
                        )
                    )
                elif isinstance(sub.value, bool):
                    sites.append(
                        (fname, sub.lineno, f"bool {sub.value} -> {not sub.value}", [], sub)
                    )
                elif (
                    isinstance(sub.value, int)
                    and sub.value in (0, 1, 2)
                    and not _inside_augassign_inc(parent_map, sub)
                ):
                    # Skip `while` incrementors; mutate index/arity constants.
                    new_v = 1 if sub.value == 0 else 0
                    sites.append((fname, sub.lineno, f"int {sub.value} -> {new_v}", [], sub))

    mutants: list[Mutant] = []
    # Map node index in ast.walk(tree) so we can replay each mutation on a fresh deepcopy.
    walk_nodes = list(ast.walk(tree))
    id_to_idx = {id(n): i for i, n in enumerate(walk_nodes)}

    for fname, lineno, desc, _, target_node in sites:
        idx = id_to_idx[id(target_node)]
        cloned = copy.deepcopy(tree)
        cloned_nodes = list(ast.walk(cloned))
        mnode = cloned_nodes[idx]

        if isinstance(mnode, ast.Compare):
            op = mnode.ops[0]
            if isinstance(op, ast.Eq):
                mnode.ops[0] = ast.NotEq()
            elif isinstance(op, ast.NotEq):
                mnode.ops[0] = ast.Eq()
            elif isinstance(op, ast.In):
                mnode.ops[0] = ast.NotIn()
            elif isinstance(op, ast.NotIn):
                mnode.ops[0] = ast.In()
            elif isinstance(op, ast.Is):
                mnode.ops[0] = ast.IsNot()
            elif isinstance(op, ast.IsNot):
                mnode.ops[0] = ast.Is()
        elif isinstance(mnode, ast.BoolOp):
            mnode.op = ast.Or() if isinstance(mnode.op, ast.And) else ast.And()
        elif isinstance(mnode, ast.UnaryOp) and isinstance(mnode.op, ast.Not):
            # Replace `not X` via parent or BoolOp? Wrap cleanly by inverting truthiness:
            # `bool(X)` via ast.Call? Simpler: `(X) == (not True)`? No, `ast.Compare`!
            # Wait: `ast.UnaryOp` with `op = ast.UAdd()` wouldn't work on bool/None.
            # Instead mutate `not x` -> `bool(x)` (always drops negation).
            call = ast.Call(
                func=ast.Name(id="bool", ctx=ast.Load()), args=[mnode.operand], keywords=[]
            )
            # Replace in-place via AST transformer by matching node id.
            _replace_node(cloned, mnode, call)
        elif isinstance(mnode, ast.Constant):
            if isinstance(mnode.value, str):
                mnode.value = _STR_FLIPS[mnode.value]
            elif isinstance(mnode.value, bool):
                mnode.value = not mnode.value
            elif isinstance(mnode.value, int):
                mnode.value = 1 if mnode.value == 0 else 0

        ast.fix_missing_locations(cloned)
        mutants.append(Mutant(func=fname, line=lineno, desc=desc, source=ast.unparse(cloned)))
    return mutants


def _replace_node(tree: ast.AST, target: ast.AST, replacement: ast.AST) -> None:
    class _Replacer(ast.NodeTransformer):
        def generic_visit(self, node: ast.AST) -> ast.AST:
            if node is target:
                return replacement
            return super().generic_visit(node)

    _Replacer().visit(tree)


def _run_mutant(tmp_src: Path, test_paths: tuple[str, ...]) -> tuple[bool, str]:
    runner = (
        "import sys, pytest; "
        f"sys.path.insert(0, {str(tmp_src)!r}); "
        "import uvil; "
        f"assert uvil.__file__.startswith({str(tmp_src)!r}), uvil.__file__; "
        f"raise SystemExit(pytest.main(['-x', '-q', '--no-header', *sys.argv[1:]]))"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", runner, *test_paths],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=25,
        )
    except subprocess.TimeoutExpired:
        return True, "timeout"
    if proc.returncode != 0:
        return True, "killed"
    return False, "survived"


def run_all() -> list[dict[str, object]]:
    tmp_root = Path(tempfile.mkdtemp(prefix="uvil-mut-"))
    tmp_src = tmp_root / "src"
    results: list[dict[str, object]] = []
    try:
        shutil.copytree(
            SRC_ROOT,
            tmp_src,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
        )
        for spec in TARGETS:
            target_copy = tmp_src / spec.rel_path
            orig_source = (SRC_ROOT / spec.rel_path).read_text(encoding="utf-8")
            baseline_killed, _ = _run_mutant(tmp_src, spec.test_paths)
            if baseline_killed:
                raise RuntimeError(
                    f"baseline tests failed before mutating {spec.rel_path}: {spec.test_paths}"
                )
            mutants = _generate_mutants(orig_source, spec.functions)
            killed = 0
            survived: list[dict[str, object]] = []
            try:
                for m in mutants:
                    target_copy.write_text(m.source + "\n", encoding="utf-8")
                    # Clear stale __pycache__ in tmp_src so Python always loads fresh bytecode
                    cache_dir = target_copy.parent / "__pycache__"
                    if cache_dir.exists():
                        shutil.rmtree(cache_dir, ignore_errors=True)
                    was_killed, outcome = _run_mutant(tmp_src, spec.test_paths)
                    if was_killed:
                        killed += 1
                    else:
                        survived.append({"func": m.func, "line": m.line, "desc": m.desc})
                    print(
                        f"[{outcome:8s}] {spec.rel_path}:{m.line} ({m.func}) {m.desc}",
                        flush=True,
                    )
            finally:
                target_copy.write_text(orig_source, encoding="utf-8")

            total = len(mutants)
            score = (100.0 * killed / total) if total else 100.0
            results.append(
                {
                    "file": spec.rel_path,
                    "functions": ", ".join(spec.functions),
                    "total": total,
                    "killed": killed,
                    "survived_count": len(survived),
                    "score_pct": round(score, 1),
                    "survived": survived,
                }
            )
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
    return results


def write_report(results: list[dict[str, object]], path: Path) -> None:
    total_mut = sum(int(r["total"]) for r in results)  # type: ignore[call-overload]
    total_killed = sum(int(r["killed"]) for r in results)  # type: ignore[call-overload]
    overall = (100.0 * total_killed / total_mut) if total_mut else 100.0
    today = dt.date.today().isoformat()
    lines = [
        "# Mutation Testing Report",
        "",
        f"Generated on **{today}** by `python tools/mutation_check.py --write-report`.",
        "",
        f"- **Overall mutation score:** **{total_killed} / {total_mut} ({overall:.1f}%)**",
        "- Scope: verdict-mapping functions (`verdict_status`, `esbmc_status`, `lean_status`, "
        "`isabelle_status`), obligation identity (`obligation_identity`, "
        "`obligation_identity_for`), and capture-avoiding VC substitution (`substitute`).",
        "",
        "## Per-Module Summary",
        "",
        "| Module | Functions | Mutants | Killed | Survived | Score |",
        "|---|---|---:|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            f"| `{r['file']}` | `{r['functions']}` | {r['total']} | {r['killed']} "
            f"| {r['survived_count']} | {r['score_pct']:.1f}% |"
        )
    lines.append("")
    survivors = [
        (r["file"], s)
        for r in results
        for s in r["survived"]  # type: ignore[attr-defined]
    ]
    if survivors:
        lines.extend(["## Surviving Mutants", ""])
        for fpath, s in survivors:
            lines.append(f"- `{fpath}:{s['line']}` (`{s['func']}`): {s['desc']}")
        lines.append("")
    else:
        lines.extend(["## Surviving Mutants", "", "None (100% killed).", ""])
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run AST mutation checks on UVIL core functions.")
    parser.add_argument("--write-report", action="store_true", help="Write docs/mutation-report.md")
    args = parser.parse_args()
    results = run_all()
    if args.write_report:
        write_report(results, REPORT_PATH)
        print(f"wrote {REPORT_PATH}")
    total_mut = sum(int(r["total"]) for r in results)  # type: ignore[call-overload]
    total_killed = sum(int(r["killed"]) for r in results)  # type: ignore[call-overload]
    print(f"TOTAL: {total_killed}/{total_mut} killed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
