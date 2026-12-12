"""SMT-LIB2 encoding of I4 obligations (golden-snapshot target).

`encode_script` is the full, solver-runnable artifact (declarations + assertions
+ `check-sat`/`get-model`/`get-info`). `encode_assertions` is the same prefix
without the trailing commands, for in-process backends that drive assertions
through an API instead of a command stream.

Opaque terms have no shared-theory rendering (`terms.to_smt` raises); the
encoder surfaces that as `OpaqueTermError` so callers emit an I7 and keep the
obligation open - nothing is silently dropped.
"""

from __future__ import annotations

from ... import translate
from ...artifacts.obligation import Obligation
from ...artifacts.terms import _SMT_OPS, Term, _render_bvconst, _render_const, term_vars

DEFAULT_LOGIC = "ALL"

_LIA_OPS = ("var", "const", "neg", "add", "sub", "mul", "intdiv", "mod")


class OpaqueTermError(ValueError):
    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.native_message = message


def _render_term(term: Term, var_sorts: dict[str, str]) -> str:
    """Render `term` to SMT-LIB v2, routing pure Int LIA subtrees through `translate.encode_lia`."""
    op = term.op
    args = term.args

    if op in _LIA_OPS and all(var_sorts.get(v, "Int") == "Int" for v in term_vars(term)):
        lia = translate.encode_lia(term)
        if lia is not None:
            return translate.lia_to_smt(lia, source_term=term)

    if op == "var":
        if not args or not isinstance(args[0], str):
            raise ValueError("var term requires a name argument")
        return args[0]
    if op == "const":
        if not args or not isinstance(args[0], (int, float, bool)):
            raise ValueError("const term requires a scalar argument")
        return _render_const(args[0])
    if op == "bvconst":
        return _render_bvconst(args)
    if op == "opaque":
        if len(args) != 2 or not all(isinstance(a, str) for a in args):
            raise ValueError("opaque term requires (ty, axiom_id) string arguments")
        raise ValueError(
            f"opaque term (ty={args[0]!r}, axiom={args[1]!r}) has no shared-theory "
            "rendering; resolve it against its axiom before SMT emission"
        )
    if op in ("forall", "exists"):
        if len(args) != 3 or not (isinstance(args[0], str) and isinstance(args[1], str)):
            raise ValueError(f"{op} term requires (name, sort, body) arguments")
        body = args[2]
        inner_sorts = {**var_sorts, args[0]: args[1]}
        if isinstance(body, Term):
            body_s = _render_term(body, inner_sorts)
        elif isinstance(body, bool):
            body_s = "true" if body else "false"
        else:
            body_s = str(body)
        return f"({op} (({args[0]} {args[1]})) {body_s})"

    smt_op = _SMT_OPS.get(op)
    if smt_op is None:
        raise ValueError(f"unknown core operator: {op!r}")
    rendered = []
    for a in args:
        if isinstance(a, Term):
            rendered.append(_render_term(a, var_sorts))
        elif isinstance(a, bool):
            rendered.append("true" if a else "false")
        elif isinstance(a, (int, float)):
            rendered.append(_render_const(a))
        elif isinstance(a, str):
            rendered.append(a)
        else:
            raise ValueError(f"unsupported argument for {op!r}: {a!r}")
    return f"({smt_op} {' '.join(rendered)})"


def _assertions(obl: Obligation) -> list[str]:
    lines: list[str] = []
    try:
        for t in obl.sequent.context:
            lines.append(f"(assert {_render_term(t, obl.sequent.var_sorts)})")
        lines.append(f"(assert (not {_render_term(obl.sequent.goal, obl.sequent.var_sorts)}))")
    except ValueError as e:
        raise OpaqueTermError(str(e)) from e
    return lines


def _declarations(obl: Obligation) -> list[str]:
    names = sorted(
        term_vars(obl.sequent.goal) | {v for c in obl.sequent.context for v in term_vars(c)}
    )
    return [f"(declare-const {n} {obl.sequent.var_sorts.get(n, 'Int')})" for n in names]


def encode_assertions(obl: Obligation) -> str:
    """Declarations + context/goal assertions; no solver commands."""
    lines = [f"(set-logic {DEFAULT_LOGIC})", *_declarations(obl), *_assertions(obl)]
    return "\n".join(lines) + "\n"


def encode_script(obl: Obligation) -> str:
    """Full SMT-LIB2 script: assertions + check-sat + get-model + version probe."""
    tail = ["(check-sat)", "(get-model)", "(get-info :version)"]
    return encode_assertions(obl) + "\n".join(tail) + "\n"
