"""Direct SMT-LIB v2 query ingestion (`.smt2` -> I2/I3/I4).

Parses stateless single-query SMT-LIB2 scripts via Z3's parser and
`SmtReconstructor`, converting assertions into canonical UVIL `Program`,
`Specification`, and `Obligation` artifacts:

- If the final assertion is `(not G)`, extracts `context = assertions[:-1]` and
  `goal = G` (losslessly matching `encode_assertions` round-trip semantics).
- Otherwise extracts `context = assertions[:-1]` and `goal = t_not(last)` so
  `unsat` (validity of `context |- goal`) still aligns with contradiction.
- Stateful incremental commands (`push`/`pop`/`reset`/multiple `check-sat`) and
  out-of-core Z3 constructs fail loud with I7 `parse` or `semantic-mismatch`
  diagnostics (never silently approximated).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...artifacts import Obligation, Program, Specification, artifact_id
from ...artifacts.diagnostic import Diagnostic, DiagnosticKind, Loc
from ...artifacts.obligation import CostBudget, Sequent
from ...artifacts.spec import Contracts
from ...artifacts.terms import Term, t_not, term_vars
from ...semmodels.registry import SMTLIB2_V1
from .._common import ImportResult, ProcedureImport
from .roundtrip import SmtReconstructor

SMT2_TARGET_PROFILE = "uvil.smtlib2@1"
DEFAULT_SOLVER_MS = 2000

_STATEFUL_COMMANDS = frozenset({"push", "pop", "reset", "reset-assertions"})


class Smt2ImportError(ValueError):
    """Out-of-subset or unparseable SMT-LIB2 script (fail loud, I7)."""

    def __init__(self, kind: str, message: str, line_no: int | None = None) -> None:
        super().__init__(message)
        self.kind = kind
        self.line_no = line_no


def _scan_top_level_commands(source: str) -> list[tuple[str, int]]:
    """Return `(command_head, start_line)` for each top-level SMT-LIB2 form."""
    cmds: list[tuple[str, int]] = []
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
        start_line = line
        depth = 1
        i += 1
        head: list[str] = []
        reading_head = True
        in_whitespace = True
        while i < n and depth > 0:
            c = source[i]
            if c == "\n":
                line += 1
            if c == ";":
                if head:
                    reading_head = False
                while i < n and source[i] != "\n":
                    i += 1
                continue
            if c == '"':
                reading_head = False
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
            if c == "|":
                if reading_head and not head:
                    pass
                reading_head = False
                i += 1
                while i < n and source[i] != "|":
                    if source[i] == "\n":
                        line += 1
                    i += 1
                if i >= n:
                    raise Smt2ImportError("parse", "unterminated |quoted| symbol", start_line)
                i += 1
                continue
            if c == "(":
                if head:
                    reading_head = False
                depth += 1
                i += 1
                continue
            if c == ")":
                reading_head = False
                depth -= 1
                i += 1
                continue
            if c in " \t\r\n":
                if not in_whitespace and head:
                    reading_head = False
                in_whitespace = True
                i += 1
                continue
            in_whitespace = False
            if reading_head:
                head.append(c)
            i += 1
        if depth != 0:
            raise Smt2ImportError("parse", "unterminated SMT-LIB2 s-expression", start_line)
        cmds.append(("".join(head), start_line))
    return cmds


def _infer_theories(var_sorts: dict[str, str], terms: list[Term]) -> list[str]:
    found: set[str] = set()
    for sort in var_sorts.values():
        if sort == "Int":
            found.add("uvil.core.int@1")
        elif sort == "Real":
            found.add("uvil.core.real@1")
        elif sort == "Bool":
            found.add("uvil.core.bool@1")
        elif sort.startswith("(Array "):
            found.add("uvil.core.array@1")
        elif sort.startswith("(Seq "):
            found.add("uvil.core.seq@1")
        elif sort.startswith("(_ BitVec "):
            found.add("uvil.core.bitvec@1")

    def walk(term: Term) -> None:
        if term.op in ("add", "sub", "mul", "neg", "intdiv", "mod", "lt", "le", "gt", "ge"):
            found.add("uvil.core.int@1")
        elif term.op == "realdiv":
            found.add("uvil.core.real@1")
        elif term.op in ("and", "or", "not", "implies", "ite"):
            found.add("uvil.core.bool@1")
        elif term.op in ("select", "store"):
            found.add("uvil.core.array@1")
        elif term.op.startswith("seq."):
            found.add("uvil.core.seq@1")
        elif term.op.startswith("bv"):
            found.add("uvil.core.bitvec@1")
        elif term.op == "const" and term.args:
            val = term.args[0]
            if isinstance(val, bool):
                found.add("uvil.core.bool@1")
            elif isinstance(val, int):
                found.add("uvil.core.int@1")
            elif isinstance(val, float):
                found.add("uvil.core.real@1")
        for arg in term.args:
            if isinstance(arg, Term):
                walk(arg)

    for t in terms:
        walk(t)
    if not found:
        found.add("uvil.core.int@1")
    return sorted(found)


def _import_smt2_inner(source: str, filename: str) -> ProcedureImport:
    import z3  # type: ignore[import-untyped]

    cmds = _scan_top_level_commands(source)
    check_sats = 0
    for cmd, line_no in cmds:
        if cmd in _STATEFUL_COMMANDS:
            raise Smt2ImportError(
                "parse",
                f"stateful command {cmd!r} is outside the stateless single-query subset",
                line_no,
            )
        if cmd == "check-sat":
            check_sats += 1
            if check_sats > 1:
                raise Smt2ImportError(
                    "parse",
                    "multiple (check-sat) commands are outside the single-query subset",
                    line_no,
                )

    solver = z3.Solver()
    try:
        solver.from_string(source)
    except z3.Z3Exception as e:
        raise Smt2ImportError("parse", f"z3 failed to parse SMT-LIB2 script: {e}") from e

    assertions: list[Any] = list(solver.assertions())
    if not assertions:
        raise Smt2ImportError("parse", "SMT-LIB2 script contains no assertions", 1)

    recon = SmtReconstructor()
    reconstructed = [recon.reconstruct(a, []) for a in assertions]
    if recon.divergences:
        raise Smt2ImportError(
            "semantic-mismatch",
            "; ".join(sorted(set(recon.divergences))),
        )

    last = reconstructed[-1]
    if last.op == "not" and len(last.args) == 1 and isinstance(last.args[0], Term):
        context = reconstructed[:-1]
        goal = last.args[0]
    else:
        context = reconstructed[:-1]
        goal = t_not(last)

    free_vars = sorted(term_vars(goal) | {v for c in context for v in term_vars(c)})
    var_sorts = {v: recon.var_sorts.get(v, "Int") for v in free_vars}
    theories = _infer_theories(var_sorts, [*context, goal])

    subject = Path(filename).stem or "query"
    program = Program(
        language="smt2",
        source_ref=filename,
        symbol=subject,
        fragment=source.strip(),
        semantics_model=SMTLIB2_V1.model_id,
        notes="imported by uvil.adapters.smt.import_smt2 (direct SMT-LIB2 query ingestion)",
    )
    spec = Specification(
        profile=SMT2_TARGET_PROFILE,
        theories=theories,
        semantics_model=SMTLIB2_V1.model_id,
        subject=subject,
        contracts=Contracts(requires=list(context), ensures=[goal]),
    )
    obligation = Obligation(
        spec_ref=artifact_id(spec),
        program_ref=artifact_id(program),
        semantics_model=SMTLIB2_V1.model_id,
        sequent=Sequent(context=list(context), goal=goal, var_sorts=var_sorts),
        theories=theories,
        target_profile=SMT2_TARGET_PROFILE,
        status="open",
        cost_budget=CostBudget(solver_ms=DEFAULT_SOLVER_MS),
        origin_backend="smt2-import",
    )
    return ProcedureImport(name=subject, program=program, spec=spec, obligations=[obligation])


def import_smt2(source: str, filename: str = "input.smt2") -> ImportResult:
    """Import an SMT-LIB v2 query into UVIL `Program` / `Specification` / `Obligation`."""
    result = ImportResult(filename=filename)
    try:
        proc = _import_smt2_inner(source, filename)
    except Smt2ImportError as e:
        kind: DiagnosticKind = "semantic-mismatch" if e.kind == "semantic-mismatch" else "parse"
        result.diagnostics.append(
            Diagnostic(
                obligation_ref=None,
                kind=kind,
                loc=Loc(file=filename, line=e.line_no),
                native_message=str(e),
            )
        )
        return result
    result.procedures[proc.name] = proc
    return result
