"""Shared adapter data shapes, term utilities, and rendering markers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..artifacts import Diagnostic, Obligation, Program, Specification
from ..artifacts.terms import Term, TermArg, term_vars

UNVERIFIED_PREFIX = "[unverified human rendering]"

_HAVOC_IDENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_']*)!(\d+)$")


@dataclass
class ProcedureImport:
    """Common per-procedure bundle emitted by source importers."""

    name: str
    program: Program
    spec: Specification
    obligations: list[Obligation]


@dataclass
class ImportResult:
    """Common import output returned by Boogie, Strata, and Verus frontends."""

    filename: str
    procedures: dict[str, ProcedureImport] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.diagnostics

    @property
    def obligations(self) -> list[Obligation]:
        return [o for p in self.procedures.values() for o in p.obligations]


def _all_term_names(term: Term) -> set[str]:
    """Every variable or quantifier-binder name appearing anywhere in `term`."""
    out: set[str] = set()
    if term.op == "var" and term.args and isinstance(term.args[0], str):
        out.add(term.args[0])
        return out
    if term.op in ("forall", "exists"):
        if term.args and isinstance(term.args[0], str):
            out.add(term.args[0])
        body = term.args[2] if len(term.args) > 2 else None
        if isinstance(body, Term):
            out |= _all_term_names(body)
        return out
    for a in term.args:
        if isinstance(a, Term):
            out |= _all_term_names(a)
    return out


def substitute(term: Term, mapping: dict[str, Term]) -> Term:
    """Capture-avoiding variable substitution with alpha-renaming on quantifiers."""
    if not mapping:
        return term
    op = term.op
    args = term.args
    if op == "var":
        name = args[0]
        if isinstance(name, str) and name in mapping:
            return mapping[name]
        return term
    if op in ("forall", "exists"):
        bound = args[0] if args and isinstance(args[0], str) else None
        sort = args[1] if len(args) > 1 else None
        body = args[2] if len(args) > 2 else None
        inner = {k: v for k, v in mapping.items() if k != bound}
        if not inner or not isinstance(body, Term):
            return Term(op=op, args=[args[0], sort, body])
        body_fv = term_vars(body) - ({bound} if bound is not None else set())
        active = {k: v for k, v in inner.items() if k in body_fv}
        if not active:
            return Term(op=op, args=[args[0], sort, body])
        rhs_fv: set[str] = set()
        for val in active.values():
            rhs_fv |= term_vars(val)
        if bound is not None and bound in rhs_fv:
            avoid = _all_term_names(body) | rhs_fv | set(active.keys()) | {bound}
            idx = 0
            fresh = f"{bound}_{idx}"
            while fresh in avoid:
                idx += 1
                fresh = f"{bound}_{idx}"
            renamed_mapping = {**active, bound: Term(op="var", args=[fresh])}
            new_body = substitute(body, renamed_mapping)
            return Term(op=op, args=[fresh, sort, new_body])
        new_body = substitute(body, active)
        return Term(op=op, args=[args[0], sort, new_body])
    new_args: list[TermArg] = []
    for a in args:
        new_args.append(substitute(a, mapping) if isinstance(a, Term) else a)
    return Term(op=op, args=new_args)


def _is_int_const(t: Term) -> bool:
    return (
        t.op == "const"
        and bool(t.args)
        and isinstance(t.args[0], int)
        and not isinstance(t.args[0], bool)
    )


def havoc_rename_map(names: list[str]) -> dict[str, str]:
    """Injectively rename VCG havoc identifiers (`x!0` -> `x_havoc_0`) without colliding."""
    used = set(names)
    rename: dict[str, str] = {}
    for name in names:
        m = _HAVOC_IDENT.match(name)
        if m is None:
            continue
        candidate = f"{m.group(1)}_havoc_{m.group(2)}"
        while candidate in used:
            candidate = f"{candidate}_"
        used.add(candidate)
        rename[name] = candidate
    return rename


def pin_constants(obl: Obligation) -> tuple[list[Term], Term]:
    """Propagate context equalities `var == K` (Int literal) through the sequent."""
    pins: dict[str, Term] = {}
    for ctx in obl.sequent.context:
        if ctx.op == "eq" and len(ctx.args) == 2:
            for a, b in ((ctx.args[0], ctx.args[1]), (ctx.args[1], ctx.args[0])):
                if not (isinstance(a, Term) and isinstance(b, Term)):
                    continue
                if a.op == "var" and a.args and isinstance(a.args[0], str) and _is_int_const(b):
                    pins.setdefault(a.args[0], b)
                    break
    context = [substitute(c, pins) for c in obl.sequent.context]
    goal = substitute(obl.sequent.goal, pins)
    return context, goal
