"""Source-level counterexample back-mapping and verifier symbol/location recovery.

Raw VC logs from real verifiers (Dafny `/proverLog`, Boogie, Verus `--log smt`)
use mangled SMT-LIB2 identifiers (`|a#0|`, `|len2#0@1|`, `x~0`, `res@`) and
memory-model/control-flow boilerplate (`$Heap`, `$IsGoodHeap`, `ControlFlow`,
`alloc`, `fuel%...`). This module deterministically demangles user variables,
filters verifier-internal symbols, and parses Dafny source error locations and
`/mv` model dumps while leaving core-AST variables untouched.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from ...artifacts.terms import Term

_INTERNAL_PREFIXES = (
    "$",
    "%",
    "T@",
    "fuel%",
    "check%",
    "snap%",
    "tmp%",
    "anon",
    "PreconditionGeneratedEntry",
    "bool_2_",
    "int_2_",
    "U_2_",
    "Lit",
    "Seq#",
    "Map#",
    "Set#",
    "Mul#",
    "Div#",
    "lambda#",
)

_INTERNAL_EXACT = frozenset(
    {
        "ControlFlow",
        "alloc",
        "null",
        "else",
        "true",
        "false",
        "boolType",
        "intType",
        "realType",
        "refType",
        "BoxType",
        "FieldType",
        "Ctor",
        "has_type",
        "Poly",
        "I",
        "B",
        "FDim",
        "TypeTuple",
        "ClassName",
    }
)

_DAFNY_HASH_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_']*)#\d+(?:@\d+)?$")
_BOOGIE_AT_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_']*)@\d+$")
_VERUS_SSA_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_']*)(?:~\d+|@)$")
_DAFNY_ERR_RE = re.compile(
    r"^(?P<file>.+?)\((?P<line>\d+)(?:,(?P<col>\d+))?\):\s*Error:\s*(?P<msg>.+)$"
)
_MV_SCALAR_RE = re.compile(r"^(?P<name>\S+)\s*->\s*(?P<val>.+?)\s*$")
_VERUS_FN_RE = re.compile(r"^;\s*Function-Def\s+(?P<name>.+?)\s*$", re.MULTILINE)
_SOURCE_LOC_RE = re.compile(r"^;[ \t]*(?P<file>[^\s:\n][^\n:]*\.\w+):(?P<line>\d+)\b", re.MULTILINE)


@dataclass(frozen=True)
class DafnySourceError:
    file: str
    line: int
    col: int | None
    message: str


@dataclass(frozen=True)
class SourceHints:
    procedure: str | None = None
    file: str | None = None
    line: int | None = None


def unquote_smt_symbol(name: str) -> str:
    """Strip outer SMT-LIB2 `|...|` quoting if present."""
    if len(name) >= 2 and name.startswith("|") and name.endswith("|"):
        return name[1:-1]
    return name


def is_internal_verifier_symbol(name: str) -> bool:
    """Return True if `name` is verifier-internal boilerplate rather than a user symbol."""
    clean = unquote_smt_symbol(name).strip()
    if not clean:
        return True
    if clean in _INTERNAL_EXACT:
        return True
    return any(clean.startswith(prefix) for prefix in _INTERNAL_PREFIXES)


def demangle_symbol(name: str) -> str:
    """Recover the user-facing identifier from a Dafny/Boogie/Verus SMT symbol."""
    clean = unquote_smt_symbol(name).strip()
    for pattern in (_DAFNY_HASH_RE, _BOOGIE_AT_RE, _VERUS_SSA_RE):
        m = pattern.match(clean)
        if m is not None:
            return m.group(1)
    return clean


def needs_source_backmap(valuation: Mapping[str, Term]) -> bool:
    """Return True when `valuation` contains quoted, SSA-mangled, or internal symbols."""
    for key in valuation:
        if key.startswith("|") and key.endswith("|"):
            return True
        if is_internal_verifier_symbol(key):
            return True
        if demangle_symbol(key) != key:
            return True
    return False


def backmap_valuation(
    valuation: Mapping[str, Term],
    *,
    filter_internal: bool = True,
) -> tuple[dict[str, Term], dict[str, str]]:
    """Demangle and optionally filter verifier-internal symbols in a valuation map.

    Collision-safe: if two SSA versions of the same variable hold distinct values
    (e.g., `x@0 = 1` and `x@1 = 2`), both unquoted SSA names are preserved rather
    than silently dropping one. If filtering internal symbols would empty a
    non-empty valuation, unquoted original bindings are returned instead.
    """
    if not valuation:
        return {}, {}

    unquoted = [(unquote_smt_symbol(k), k, v) for k, v in valuation.items()]
    kept = [
        (clean, raw, val)
        for clean, raw, val in unquoted
        if not (filter_internal and is_internal_verifier_symbol(clean))
    ]
    if not kept:
        fallback = {clean: val for clean, _raw, val in unquoted}
        fb_mapping = {raw: clean for clean, raw, _val in unquoted if raw != clean}
        return fallback, fb_mapping

    groups: dict[str, list[tuple[str, str, Term]]] = {}
    for clean, raw, val in kept:
        demangled = demangle_symbol(clean)
        groups.setdefault(demangled, []).append((clean, raw, val))

    out: dict[str, Term] = {}
    mapping: dict[str, str] = {}
    for demangled, entries in groups.items():
        distinct_vals = {repr(val.model_dump(mode="json")) for _clean, _raw, val in entries}
        if len(distinct_vals) == 1:
            out[demangled] = entries[0][2]
            for _clean, raw, _val in entries:
                if raw != demangled:
                    mapping[raw] = demangled
        else:
            for clean, raw, val in entries:
                out[clean] = val
                if raw != clean:
                    mapping[raw] = clean
    return out, mapping


def parse_dafny_diagnostics(output: str, fallback_file: str = "") -> list[DafnySourceError]:
    """Extract `file(line,col): Error: message` diagnostics from Dafny CLI output."""
    errors: list[DafnySourceError] = []
    for line in output.splitlines():
        m = _DAFNY_ERR_RE.match(line.strip())
        if m is None:
            continue
        errors.append(
            DafnySourceError(
                file=m.group("file").strip() or fallback_file,
                line=int(m.group("line")),
                col=int(m.group("col")) if m.group("col") else None,
                message=m.group("msg").strip(),
            )
        )
    return errors


def _parse_mv_scalar(raw_val: str) -> Term | None:
    s = raw_val.strip()
    if not s or s.startswith("{") or "T@" in s:
        return None
    if s == "true":
        return Term(op="const", args=[True])
    if s == "false":
        return Term(op="const", args=[False])
    if s.startswith("(- ") and s.endswith(")"):
        inner = _parse_mv_scalar(s[3:-1])
        if inner is not None and inner.op == "const" and isinstance(inner.args[0], (int, float)):
            return Term(op="const", args=[-inner.args[0]])
        return None
    try:
        return Term(op="const", args=[int(s)])
    except ValueError:
        pass
    try:
        return Term(op="const", args=[float(s)])
    except ValueError:
        return None


def parse_dafny_mv(mv_text: str) -> dict[str, Term]:
    """Parse scalar variable assignments from a Dafny `/mv` model file."""
    raw_map: dict[str, Term] = {}
    in_block = False
    in_table = False
    for raw_line in mv_text.splitlines():
        stripped = raw_line.strip()
        if stripped == "*** MODEL":
            in_block = True
            in_table = False
            continue
        if stripped == "*** END_MODEL":
            break
        if not in_block or not stripped:
            continue
        if stripped.endswith("{"):
            in_table = True
            continue
        if in_table:
            if stripped == "}":
                in_table = False
            continue
        m = _MV_SCALAR_RE.match(stripped)
        if m is None:
            continue
        name = m.group("name")
        term = _parse_mv_scalar(m.group("val"))
        if term is not None:
            raw_map[name] = term
    cleaned, _mapping = backmap_valuation(raw_map, filter_internal=True)
    return cleaned


def extract_smt2_source_hints(smt2_text: str) -> SourceHints:
    """Recover procedure/function and file/line hints from Verus/Boogie/Dafny SMT2 comments."""
    proc: str | None = None
    file_name: str | None = None
    line_no: int | None = None

    fn_m = _VERUS_FN_RE.search(smt2_text)
    if fn_m is not None:
        proc = fn_m.group("name").strip()
    else:
        echo_m = re.search(r'\(echo\s+"([^"]+)"\)', smt2_text)
        if echo_m is not None:
            proc = echo_m.group(1).strip()

    loc_m = _SOURCE_LOC_RE.search(smt2_text)
    if loc_m is not None:
        file_name = loc_m.group("file").strip()
        line_no = int(loc_m.group("line"))

    return SourceHints(procedure=proc, file=file_name, line=line_no)
