"""Core assertion language: terms over the shared theories.

A small, hash-stable AST covering the SMT-LIB v2 core-theory subset named in the
design spec (§5.2, I2): Int, Real, Bool, arrays, bitvectors, ADTs, plus the
`Opaque(ty, axiom_id)` escape hatch for backend-only constructs. The AST carries
structure, not meaning (P6): adapters interpret it into backend syntax.
"""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Union

from pydantic import BaseModel, ConfigDict

TermArg = Union["Term", int, float, bool, str, None]

CORE_SORTS = ("int", "real", "bool", "array", "bitvec", "adt", "seq", "opaque")

_SMT_OPS: dict[str, str] = {
    "and": "and",
    "or": "or",
    "not": "not",
    "implies": "=>",
    "eq": "=",
    "neq": "distinct",
    "lt": "<",
    "le": "<=",
    "gt": ">",
    "ge": ">=",
    "add": "+",
    "sub": "-",
    "mul": "*",
    "neg": "-",
    "intdiv": "div",
    "realdiv": "/",
    "mod": "mod",
    "ite": "ite",
    "select": "select",
    "store": "store",
    "seq.len": "seq.len",
    "seq.nth": "seq.nth",
    "seq.empty": "seq.empty",
    "seq.cons": "seq.cons",
    "seq.update": "seq.update",
    "bvadd": "bvadd",
    "bvsub": "bvsub",
    "bvmul": "bvmul",
    "bvneg": "bvneg",
    "bvudiv": "bvudiv",
    "bvurem": "bvurem",
    "bvsdiv": "bvsdiv",
    "bvsrem": "bvsrem",
    "bvand": "bvand",
    "bvor": "bvor",
    "bvxor": "bvxor",
    "bvnot": "bvnot",
    "bvshl": "bvshl",
    "bvlshr": "bvlshr",
    "bvashr": "bvashr",
    "bvult": "bvult",
    "bvule": "bvule",
    "bvugt": "bvugt",
    "bvuge": "bvuge",
    "bvslt": "bvslt",
    "bvsle": "bvsle",
    "bvsgt": "bvsgt",
    "bvsge": "bvsge",
}


class Term(BaseModel):
    """A term in the core assertion language.

    - `op="var"`: args = [name]
    - `op="const"`: args = [scalar] (int/float/bool)
    - `op="opaque"`: args = [ty, axiom_id] - the `Opaque(ty, axiom_id)` escape hatch
    - quantifiers: `op="forall"|"exists"`, args = [var_name, sort, body]
    - anything else: op is a core operator, args are operands
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    op: str
    args: list[TermArg] = []


def var(name: str) -> Term:
    return Term(op="var", args=[name])


def const(value: int | float | bool) -> Term:
    return Term(op="const", args=[value])


def opaque(ty: str, axiom_id: str) -> Term:
    return Term(op="opaque", args=[ty, axiom_id])


def _wrap(op: str, *args: TermArg) -> Term:
    return Term(op=op, args=list(args))


def t_and(*args: TermArg) -> Term:
    return _wrap("and", *args)


def t_or(*args: TermArg) -> Term:
    return _wrap("or", *args)


def t_not(arg: TermArg) -> Term:
    return _wrap("not", arg)


def t_implies(a: TermArg, b: TermArg) -> Term:
    return _wrap("implies", a, b)


def t_eq(a: TermArg, b: TermArg) -> Term:
    return _wrap("eq", a, b)


def t_neq(a: TermArg, b: TermArg) -> Term:
    return _wrap("neq", a, b)


def t_lt(a: TermArg, b: TermArg) -> Term:
    return _wrap("lt", a, b)


def t_le(a: TermArg, b: TermArg) -> Term:
    return _wrap("le", a, b)


def t_gt(a: TermArg, b: TermArg) -> Term:
    return _wrap("gt", a, b)


def t_ge(a: TermArg, b: TermArg) -> Term:
    return _wrap("ge", a, b)


def t_add(*args: TermArg) -> Term:
    return _wrap("add", *args)


def t_sub(a: TermArg, b: TermArg) -> Term:
    return _wrap("sub", a, b)


def t_mul(a: TermArg, b: TermArg) -> Term:
    return _wrap("mul", a, b)


def t_ite(c: TermArg, t: TermArg, e: TermArg) -> Term:
    return _wrap("ite", c, t, e)


def t_select(a: TermArg, i: TermArg) -> Term:
    return _wrap("select", a, i)


def t_store(a: TermArg, i: TermArg, v: TermArg) -> Term:
    return _wrap("store", a, i, v)


def t_forall(name: str, sort: str, body: TermArg) -> Term:
    return _wrap("forall", name, sort, body)


def t_exists(name: str, sort: str, body: TermArg) -> Term:
    return _wrap("exists", name, sort, body)


def bvconst(value: int, width: int) -> Term:
    if isinstance(value, bool) or isinstance(width, bool) or width <= 0:
        raise ValueError(
            f"bvconst requires integer value and positive width, got {(value, width)!r}"
        )
    return Term(op="bvconst", args=[value % (1 << width), width])


def t_bvadd(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvadd", a, b)


def t_bvsub(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvsub", a, b)


def t_bvmul(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvmul", a, b)


def t_bvneg(a: TermArg) -> Term:
    return _wrap("bvneg", a)


def t_bvudiv(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvudiv", a, b)


def t_bvurem(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvurem", a, b)


def t_bvsdiv(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvsdiv", a, b)


def t_bvsrem(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvsrem", a, b)


def t_bvand(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvand", a, b)


def t_bvor(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvor", a, b)


def t_bvxor(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvxor", a, b)


def t_bvnot(a: TermArg) -> Term:
    return _wrap("bvnot", a)


def t_bvshl(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvshl", a, b)


def t_bvlshr(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvlshr", a, b)


def t_bvashr(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvashr", a, b)


def t_bvult(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvult", a, b)


def t_bvule(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvule", a, b)


def t_bvugt(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvugt", a, b)


def t_bvuge(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvuge", a, b)


def t_bvslt(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvslt", a, b)


def t_bvsle(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvsle", a, b)


def t_bvsgt(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvsgt", a, b)


def t_bvsge(a: TermArg, b: TermArg) -> Term:
    return _wrap("bvsge", a, b)


def _render_bvconst(args: list[TermArg]) -> str:
    if (
        len(args) != 2
        or not isinstance(args[0], int)
        or isinstance(args[0], bool)
        or not isinstance(args[1], int)
        or isinstance(args[1], bool)
        or args[1] <= 0
    ):
        raise ValueError(f"bvconst term requires (int, positive_width) arguments, got {args!r}")
    val, width = args[0], args[1]
    return f"(_ bv{val % (1 << width)} {width})"


def _render_nonneg_float(value: float) -> str:
    if value == int(value):
        return f"{value:.1f}"
    text = format(Decimal(str(value)), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
        if "." not in text:
            text += ".0"
    return text


def _render_const(value: int | float | bool) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"non-finite float constant is not valid SMT-LIB2: {value!r}")
        if value < 0 or (value == 0.0 and math.copysign(1.0, value) < 0):
            return f"(- {_render_nonneg_float(abs(value))})"
        return _render_nonneg_float(value)
    if value < 0:
        return f"(- {-value})"
    return str(value)


def to_smt(term: Term) -> str:
    """Render a Term as an SMT-LIB v2 expression (shared-theory subset)."""
    op = term.op
    args = term.args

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
        if isinstance(body, Term):
            body_s = to_smt(body)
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
            rendered.append(to_smt(a))
        elif isinstance(a, bool):
            rendered.append("true" if a else "false")
        elif isinstance(a, (int, float)):
            rendered.append(_render_const(a))
        elif isinstance(a, str):
            rendered.append(a)
        else:
            raise ValueError(f"unsupported argument for {op!r}: {a!r}")
    return f"({smt_op} {' '.join(rendered)})"


def term_vars(term: Term) -> set[str]:
    """Free variables of a term (quantifier-bound names excluded)."""
    out: set[str] = set()
    if term.op == "var" and term.args and isinstance(term.args[0], str):
        out.add(term.args[0])
        return out
    if term.op in ("forall", "exists"):
        bound = term.args[0] if term.args and isinstance(term.args[0], str) else None
        body = term.args[2] if len(term.args) > 2 else None
        inner = term_vars(body) if isinstance(body, Term) else set()
        return {v for v in inner if v != bound}
    for a in term.args:
        if isinstance(a, Term):
            out |= term_vars(a)
    return out
