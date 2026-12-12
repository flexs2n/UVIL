"""Multi-query SMT-LIB v2 session slicer and raw VC passthrough (`import_smt2_session`).

Real-world verifiers (Dafny `/proverLog`, Boogie `/proverLog`, Verus `--log smt`,
ESBMC `--smt-formula-only`) emit SMT-LIB2 logs containing:
- stateful session commands (`push`, `pop`, `reset`, `reset-assertions`, multiple
  `check-sat` / `check-sat-assuming`), and
- rich theories outside UVIL's core Term AST (`declare-sort`, `declare-fun`,
  `define-fun`, `declare-datatypes`, bitvectors, uninterpreted functions).

`import_smt2_session` slices stateful command streams into self-contained,
stateless single-VC scripts at each `(check-sat)` / `(check-sat-assuming ...)`:
1. Each VC snapshot is first lowered through `_import_smt2_inner` (`SMTLIB2_V1`),
   producing core-AST `Obligation`s compatible with Lean/Isabelle/roundtrip/SMT.
2. When a VC uses constructs outside the core AST (`semantic-mismatch`) and
   `allow_raw=True`, the snapshot is syntax-checked with Z3 and stored as an
   `SMTLIB2_RAW_V1` passthrough `Obligation` whose `goal` pins the exact
   SHA-256 digest of `Program.fragment` (`opaque("smt2-script", sha256)`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from ...artifacts import Obligation, Program, Specification, artifact_id, sha256_hex
from ...artifacts.diagnostic import Diagnostic, DiagnosticKind, Loc
from ...artifacts.obligation import CostBudget, Sequent
from ...artifacts.spec import Contracts
from ...artifacts.terms import opaque
from ...semmodels.registry import SMTLIB2_RAW_V1
from .._common import ImportResult, ProcedureImport
from .import_smt2 import DEFAULT_SOLVER_MS, Smt2ImportError, _import_smt2_inner

if TYPE_CHECKING:
    from ...store import ContentStore

SMT2_RAW_TARGET_PROFILE = "uvil.smtlib2-raw@1"
RAW_SCRIPT_OPAQUE_TY = "smt2-script"

_DECLARATION_HEADS = frozenset(
    {
        "declare-sort",
        "define-sort",
        "declare-const",
        "declare-fun",
        "define-fun",
        "define-fun-rec",
        "define-funs-rec",
        "declare-datatype",
        "declare-datatypes",
    }
)
_IGNORED_HEADS = frozenset(
    {
        "get-model",
        "get-info",
        "get-value",
        "get-unsat-core",
        "get-proof",
        "get-assertions",
        "get-assignment",
        "exit",
    }
)
_BLOCKED_SET_OPTIONS = frozenset(
    {
        ":print-success",
        ":timeout",
        ":rlimit",
        ":produce-models",
        ":produce-proofs",
        ":produce-unsat-cores",
    }
)


@dataclass(frozen=True)
class _TopForm:
    head: str
    raw: str
    subtokens: tuple[str, ...]
    start_line: int


@dataclass
class _FrameItem:
    kind: str  # "decl" | "assert"
    raw: str


def _parse_top_level_forms(source: str) -> list[_TopForm]:
    """Parse all top-level SMT-LIB2 s-expressions with exact line numbers."""
    forms: list[_TopForm] = []
    i = 0
    n = len(source)
    line = 1
    while i < n:
        ch = source[i]
        if ch in " \t\r":
            i += 1
            continue
        if ch == "\n":
            line += 1
            i += 1
            continue
        if ch == ";":
            while i < n and source[i] != "\n":
                i += 1
            continue
        if ch != "(":
            raise Smt2ImportError(
                "parse", f"unexpected top-level token {ch!r} outside s-expression", line
            )
        start_idx = i
        start_line = line
        depth = 1
        i += 1
        top_atoms: list[str] = []
        current_atom: list[str] = []
        while i < n and depth > 0:
            c = source[i]
            if c == "\n":
                line += 1
            if c == ";":
                if depth == 1 and current_atom:
                    top_atoms.append("".join(current_atom))
                    current_atom.clear()
                while i < n and source[i] != "\n":
                    i += 1
                continue
            if c == '"':
                if depth == 1 and current_atom:
                    top_atoms.append("".join(current_atom))
                    current_atom.clear()
                str_start = i
                i += 1
                closed = False
                while i < n:
                    if source[i] == "\n":
                        line += 1
                    if source[i] == '"' and i + 1 < n and source[i + 1] == '"':
                        i += 2
                        continue
                    if source[i] == '"':
                        i += 1
                        closed = True
                        break
                    i += 1
                if not closed:
                    raise Smt2ImportError(
                        "parse", "unterminated SMT-LIB2 string literal", start_line
                    )
                if depth == 1:
                    top_atoms.append(source[str_start:i])
                continue
            if c == "|":
                if depth == 1 and current_atom:
                    top_atoms.append("".join(current_atom))
                    current_atom.clear()
                sym_start = i
                i += 1
                while i < n and source[i] != "|":
                    if source[i] == "\n":
                        line += 1
                    i += 1
                if i >= n:
                    raise Smt2ImportError("parse", "unterminated |quoted| symbol", start_line)
                i += 1
                if depth == 1:
                    top_atoms.append(source[sym_start:i])
                continue
            if c == "(":
                if depth == 1:
                    if current_atom:
                        top_atoms.append("".join(current_atom))
                        current_atom.clear()
                    sub_start = i
                    sub_depth = 1
                    i += 1
                    while i < n and sub_depth > 0:
                        sc = source[i]
                        if sc == "\n":
                            line += 1
                        if sc == ";":
                            while i < n and source[i] != "\n":
                                i += 1
                            continue
                        if sc == '"':
                            i += 1
                            while i < n:
                                if source[i] == "\n":
                                    line += 1
                                if source[i] == '"' and i + 1 < n and source[i + 1] == '"':
                                    i += 2
                                    continue
                                if source[i] == '"':
                                    i += 1
                                    break
                                i += 1
                            continue
                        if sc == "|":
                            i += 1
                            while i < n and source[i] != "|":
                                if source[i] == "\n":
                                    line += 1
                                i += 1
                            if i >= n:
                                raise Smt2ImportError(
                                    "parse", "unterminated |quoted| symbol", start_line
                                )
                            i += 1
                            continue
                        if sc == "(":
                            sub_depth += 1
                        elif sc == ")":
                            sub_depth -= 1
                        i += 1
                    if sub_depth != 0:
                        raise Smt2ImportError(
                            "parse", "unterminated SMT-LIB2 s-expression", start_line
                        )
                    top_atoms.append(source[sub_start:i])
                    continue
                depth += 1
                i += 1
                continue
            if c == ")":
                if depth == 1 and current_atom:
                    top_atoms.append("".join(current_atom))
                    current_atom.clear()
                depth -= 1
                i += 1
                continue
            if c in " \t\r\n":
                if depth == 1 and current_atom:
                    top_atoms.append("".join(current_atom))
                    current_atom.clear()
                i += 1
                continue
            if depth == 1:
                current_atom.append(c)
            i += 1
        if depth != 0:
            raise Smt2ImportError("parse", "unterminated SMT-LIB2 s-expression", start_line)
        if not top_atoms:
            raise Smt2ImportError("parse", "empty top-level s-expression ()", start_line)
        forms.append(
            _TopForm(
                head=top_atoms[0],
                raw=source[start_idx:i],
                subtokens=tuple(top_atoms[1:]),
                start_line=start_line,
            )
        )
    return forms


def _unquote_smt_string(tok: str) -> str:
    if len(tok) >= 2 and tok[0] == '"' and tok[-1] == '"':
        return tok[1:-1].replace('""', '"')
    if len(tok) >= 2 and tok[0] == "|" and tok[-1] == "|":
        return tok[1:-1]
    return tok


def _sanitize_label(raw_label: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_label.strip()).strip("_.-")
    return cleaned[:64] if cleaned else fallback


def _split_assuming_literals(arg: str) -> list[str]:
    """Parse `(a1 a2 ...)` argument of `(check-sat-assuming (...))` into literal forms."""
    inner = arg.strip()
    if not (inner.startswith("(") and inner.endswith(")")):
        raise Smt2ImportError("parse", f"invalid check-sat-assuming list: {arg!r}")
    body = inner[1:-1].strip()
    if not body:
        return []
    forms = _parse_top_level_forms(f"({body})")
    del forms
    # Re-parse elements directly at top level of `body`
    out: list[str] = []
    i = 0
    n = len(body)
    while i < n:
        if body[i] in " \t\r\n":
            i += 1
            continue
        if body[i] == "(":
            start = i
            depth = 1
            i += 1
            while i < n and depth > 0:
                if body[i] == "(":
                    depth += 1
                elif body[i] == ")":
                    depth -= 1
                i += 1
            if depth != 0:
                raise Smt2ImportError("parse", "unterminated literal in check-sat-assuming")
            out.append(body[start:i])
        else:
            start = i
            while i < n and body[i] not in " \t\r\n()":
                i += 1
            out.append(body[start:i])
    return out


def _parse_stack_count(form: _TopForm) -> int:
    if not form.subtokens:
        return 1
    if len(form.subtokens) > 1:
        raise Smt2ImportError(
            "parse", f"{form.head} expects at most 1 integer argument", form.start_line
        )
    try:
        count = int(form.subtokens[0])
    except ValueError as e:
        raise Smt2ImportError(
            "parse",
            f"{form.head} count must be an integer, got {form.subtokens[0]!r}",
            form.start_line,
        ) from e
    if count < 0:
        raise Smt2ImportError(
            "parse", f"{form.head} count must be non-negative, got {count}", form.start_line
        )
    return count


def _slice_session_queries(source: str, base_name: str) -> list[tuple[str, str, int]]:
    """Slice an SMT-LIB2 session into `[(vc_name, stateless_script, line_no), ...]`."""
    forms = _parse_top_level_forms(source)
    if not forms:
        raise Smt2ImportError("parse", "SMT-LIB2 script is empty", 1)

    frames: list[list[_FrameItem]] = [[]]
    set_logic: str | None = None
    set_options: dict[str, str] = {}
    pending_label: str | None = None
    queries: list[tuple[str, str, int]] = []
    used_names: dict[str, int] = {}
    has_check_sat = False

    def unique_name(candidate: str) -> str:
        count = used_names.get(candidate, 0) + 1
        used_names[candidate] = count
        return candidate if count == 1 else f"{candidate}_{count}"

    def emit_snapshot(extra_asserts: list[str], line_no: int) -> None:
        items = [item for frame in frames for item in frame]
        assert_count = sum(1 for item in items if item.kind == "assert") + len(extra_asserts)
        if assert_count == 0:
            raise Smt2ImportError("parse", "check-sat with no active assertions", line_no)
        lines: list[str] = []
        if set_logic is not None:
            lines.append(set_logic)
        lines.extend(set_options.values())
        lines.extend(item.raw for item in items)
        lines.extend(f"(assert {lit})" for lit in extra_asserts)
        default_label = f"{base_name}_vc_{len(queries) + 1}"
        vc_label = _sanitize_label(pending_label or default_label, default_label)
        queries.append((unique_name(vc_label), "\n".join(lines) + "\n", line_no))

    for form in forms:
        head = form.head
        if head == "set-logic":
            set_logic = form.raw
        elif head == "set-option":
            if form.subtokens:
                opt_key = form.subtokens[0]
                if opt_key not in _BLOCKED_SET_OPTIONS:
                    set_options[opt_key] = form.raw
        elif head == "push":
            n = _parse_stack_count(form)
            for _ in range(n):
                frames.append([])
        elif head == "pop":
            n = _parse_stack_count(form)
            if n >= len(frames):
                raise Smt2ImportError(
                    "parse",
                    f"(pop {n}) exceeds current assertion stack depth ({len(frames) - 1})",
                    form.start_line,
                )
            for _ in range(n):
                frames.pop()
        elif head == "reset":
            frames = [[]]
            set_logic = None
            set_options.clear()
            pending_label = None
        elif head == "reset-assertions":
            kept = [item for item in frames[0] if item.kind == "decl"]
            frames = [kept]
        elif head == "echo":
            if form.subtokens:
                pending_label = _unquote_smt_string(form.subtokens[0])
        elif head == "set-info":
            if len(form.subtokens) >= 2 and form.subtokens[0] in (":name", ":vc-name"):
                pending_label = _unquote_smt_string(form.subtokens[1])
        elif head in _DECLARATION_HEADS:
            frames[-1].append(_FrameItem("decl", form.raw))
        elif head == "assert":
            frames[-1].append(_FrameItem("assert", form.raw))
        elif head == "check-sat":
            has_check_sat = True
            emit_snapshot([], form.start_line)
            pending_label = None
        elif head == "check-sat-assuming":
            has_check_sat = True
            if len(form.subtokens) != 1:
                raise Smt2ImportError(
                    "parse", "check-sat-assuming expects a single literal list", form.start_line
                )
            extra = _split_assuming_literals(form.subtokens[0])
            emit_snapshot(extra, form.start_line)
            pending_label = None
        elif head in _IGNORED_HEADS:
            continue
        else:
            raise Smt2ImportError(
                "parse", f"unsupported top-level SMT-LIB2 command {head!r}", form.start_line
            )

    if not has_check_sat:
        emit_snapshot([], forms[-1].start_line)
    return queries


def _build_raw_procedure(
    vc_name: str, snapshot: str, source_filename: str, line_no: int
) -> ProcedureImport:
    import z3  # type: ignore[import-untyped]

    solver = z3.Solver()
    try:
        solver.from_string(snapshot)
    except z3.Z3Exception as e:
        raise Smt2ImportError("parse", f"z3 failed to parse SMT-LIB2 VC: {e}", line_no) from e

    canonical_snapshot = snapshot.strip() + "\n"
    digest = sha256_hex(canonical_snapshot.encode("utf-8"))
    goal_marker = opaque(RAW_SCRIPT_OPAQUE_TY, digest)

    program = Program(
        language="smt2",
        source_ref=source_filename,
        symbol=vc_name,
        fragment=canonical_snapshot,
        semantics_model=SMTLIB2_RAW_V1.model_id,
        notes="imported by uvil.adapters.smt.session (raw SMT-LIB2 VC passthrough)",
    )
    spec = Specification(
        profile=SMT2_RAW_TARGET_PROFILE,
        theories=["uvil.core.bool@1"],
        semantics_model=SMTLIB2_RAW_V1.model_id,
        subject=vc_name,
        contracts=Contracts(ensures=[goal_marker]),
    )
    obligation = Obligation(
        spec_ref=artifact_id(spec),
        program_ref=artifact_id(program),
        semantics_model=SMTLIB2_RAW_V1.model_id,
        sequent=Sequent(context=[], goal=goal_marker, var_sorts={}),
        theories=["uvil.core.bool@1"],
        target_profile=SMT2_RAW_TARGET_PROFILE,
        status="open",
        cost_budget=CostBudget(solver_ms=DEFAULT_SOLVER_MS),
        origin_backend="smt2-session",
    )
    return ProcedureImport(name=vc_name, program=program, spec=spec, obligations=[obligation])


def import_smt2_session(
    source: str, filename: str = "session.smt2", *, allow_raw: bool = True
) -> ImportResult:
    """Slice a single- or multi-query SMT-LIB2 session into UVIL artifacts."""
    result = ImportResult(filename=filename)
    base_name = Path(filename).stem or "query"
    try:
        queries = _slice_session_queries(source, base_name)
    except Smt2ImportError as e:
        result.diagnostics.append(
            Diagnostic(
                obligation_ref=None,
                kind="parse",
                loc=Loc(file=filename, line=e.line_no),
                native_message=str(e),
            )
        )
        return result

    for vc_name, snapshot, line_no in queries:
        try:
            proc = _import_smt2_inner(snapshot, filename=vc_name)
            # Preserve the originating source file in Program.source_ref.
            prog = proc.program.model_copy(update={"source_ref": filename, "symbol": vc_name})
            spec = proc.spec.model_copy(update={"subject": vc_name})
            prog_id = artifact_id(prog)
            spec_id = artifact_id(spec)
            obls = [
                obl.model_copy(update={"program_ref": prog_id, "spec_ref": spec_id})
                for obl in proc.obligations
            ]
            result.procedures[vc_name] = ProcedureImport(
                name=vc_name, program=prog, spec=spec, obligations=obls
            )
        except Smt2ImportError as e:
            if e.kind == "semantic-mismatch" and allow_raw:
                try:
                    raw_proc = _build_raw_procedure(vc_name, snapshot, filename, line_no)
                    result.procedures[vc_name] = raw_proc
                except Smt2ImportError as raw_err:
                    result.diagnostics.append(
                        Diagnostic(
                            obligation_ref=None,
                            kind="parse",
                            loc=Loc(file=filename, line=raw_err.line_no or line_no),
                            native_message=str(raw_err),
                        )
                    )
            else:
                kind: DiagnosticKind = (
                    "semantic-mismatch" if e.kind == "semantic-mismatch" else "parse"
                )
                result.diagnostics.append(
                    Diagnostic(
                        obligation_ref=None,
                        kind=kind,
                        loc=Loc(file=filename, line=e.line_no or line_no),
                        native_message=str(e),
                    )
                )
    return result


def is_raw_smt2_obligation(obl: Obligation) -> bool:
    """Return True when `obl` is an `SMTLIB2_RAW_V1` opaque-script passthrough."""
    goal = obl.sequent.goal
    return (
        obl.semantics_model == SMTLIB2_RAW_V1.model_id
        and goal.op == "opaque"
        and len(goal.args) == 2
        and goal.args[0] == RAW_SCRIPT_OPAQUE_TY
        and isinstance(goal.args[1], str)
    )


def collect_raw_scripts(imported: ImportResult) -> dict[str, str]:
    """Extract `{program_ref: raw_smt2_script}` for all raw passthrough obligations."""
    scripts: dict[str, str] = {}
    for proc in imported.procedures.values():
        if proc.program.fragment is None:
            continue
        if any(is_raw_smt2_obligation(obl) for obl in proc.obligations):
            scripts[artifact_id(proc.program)] = proc.program.fragment
    return scripts


def resolve_raw_smt2_script(
    obl: Obligation,
    *,
    store: ContentStore | None = None,
    raw_scripts: Mapping[str, str] | None = None,
) -> str:
    """Resolve and SHA-256 verify the raw SMT-LIB2 script for `obl`."""
    if not is_raw_smt2_obligation(obl):
        raise ValueError("obligation is not a raw SMT-LIB2 passthrough")
    expected_digest = str(obl.sequent.goal.args[1])

    script: str | None = None
    if raw_scripts is not None:
        script = (
            raw_scripts.get(obl.program_ref)
            or raw_scripts.get(expected_digest)
            or raw_scripts.get(artifact_id(obl))
        )
    if script is None and store is not None:
        try:
            prog = store.get_artifact(obl.program_ref)
        except (KeyError, ValueError):
            prog = None
        if isinstance(prog, Program) and prog.fragment is not None:
            script = prog.fragment
    if script is None:
        raise ValueError(
            f"raw SMT-LIB2 script for {obl.program_ref} not found in CAS or raw_scripts"
        )
    actual_digest = sha256_hex(script.encode("utf-8"))
    if actual_digest != expected_digest:
        raise ValueError(
            f"raw SMT-LIB2 script hash mismatch for {obl.program_ref}: "
            f"expected {expected_digest}, got {actual_digest}"
        )
    return script
