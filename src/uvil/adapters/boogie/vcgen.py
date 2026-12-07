"""WP VCG for the Boogie subset (`origin_backend="boogie-wp"`, ADR 0008).

Replaces the M1 invariant-context approximation: obligations are now sound
weakest-precondition sequents computed by a forward symbolic walk (Boogie's
passive form), so assignments contribute to goals, havocs rename, and loop
invariants are *obligations* (initiation + preservation) instead of assumed
facts. The pinned shapes are the discovery tests in `tests/test_vcgen.py`.

Semantics pinned there (and in ADR 0008):

- Forward walk with a variable map `vm` (source name -> current term); goals
  are substituted with `substitute` (quantifier-shadowing honored).
- `havoc x` / loop-exit renaming introduce fresh names `<name>!<n>`; `!` is
  outside the Boogie identifier charset, so a fresh name can never collide
  with a source name. A fresh name is a free variable of the sequent,
  implicitly universally quantified by the SMT validity check - exactly havoc
  semantics, no quantifier needed in the term encoding.
- `assert A` folds `A` into the path: downstream obligations assume it
  (asserts are guards in Boogie's semantics). `assert A by { B }` proves A
  under B's assumptions; B's nested asserts keep their own obligations.
- `while G invariant I1..In` emits, in program order: one initiation
  obligation (`path ⊢ I1 ∧ .. ∧ In`), body-internal assert obligations under
  a freshly-havoc'd loop-head frame (`path, I@head, G@head`), and one
  preservation obligation (`body_path ⊢ I@end`, where `body_path` extends
  `path, I@head, G@head` with body assumptions/asserts); the exit frame
  renames the body-modified variables fresh and appends `I@exit` and `¬G@exit`
  to the path. A loop with no invariants emits no init/preservation
  obligations and its exit frame assumes only `¬G@exit`.
- `return;` emits exit `ensures` obligations under the current path, then marks
  the rest of the block unreachable (`false` on path) so downstream assertions
  are vacuous; procedures falling off the end of their body also emit exit
  `ensures` obligations.
- `if` statements and procedure calls stay out-of-subset (parse-time errors,
  unchanged); `old(x)` resolves to the pre-state entry symbol `x`.

The sequencing/renaming is deterministic: fresh-name counters and the
modified-variable sets are derived from program order, so the same source
always yields byte-identical obligations.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ...artifacts.terms import Term, TermArg, term_vars
from .parser import (
    AssertStmt,
    AssignStmt,
    AssumeStmt,
    HavocStmt,
    ProcedureDecl,
    ReturnStmt,
    Stmt,
    VarStmt,
    WhileStmt,
)

Resolve = Callable[[Term], Term]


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


@dataclass
class WPObligation:
    """A verification condition: `context ⊢ goal` at one program point."""

    context: list[Term]
    goal: Term


def _and(terms: list[Term]) -> Term:
    assert terms
    if len(terms) == 1:
        return terms[0]
    return Term(op="and", args=list(terms))


class _FreshNames:
    """Deterministic fresh-name supply; `!` cannot occur in Boogie identifiers."""

    def __init__(self) -> None:
        self._n = 0

    def fresh(self, name: str) -> str:
        fresh = f"{name}!{self._n}"
        self._n += 1
        return fresh


def _modified_vars(stmts: list[Stmt]) -> set[str]:
    """Names assigned (plain or array-element) or havoc'd anywhere in `stmts`."""
    out: set[str] = set()
    for stmt in stmts:
        match stmt:
            case AssignStmt(target=(aname, _idx)):  # array-element store
                out.add(aname)
            case AssignStmt(target=str() as name):
                out.add(name)
            case HavocStmt(names=names):
                out.update(names)
            case WhileStmt(body=body):
                out |= _modified_vars(body)
            case _:
                pass
    return out


class _Walker:
    def __init__(
        self, sorts: dict[str, str], resolve: Resolve, ensures: list[Term] | None = None
    ) -> None:
        self.fresh = _FreshNames()
        self.resolve = resolve
        # sorts is mutated: fresh names are recorded here so obligation
        # var_sorts maps them to the right SMT sort.
        self.sorts = sorts
        self.entry_vars = sorted(sorts)
        self.ensures = [resolve(e) for e in (ensures or ())]

    def _subst_map(self, vm: dict[str, Term]) -> dict[str, Term]:
        mapping = dict(vm)
        for name in self.entry_vars:
            mapping.setdefault(f"old({name})", Term(op="var", args=[name]))
        return mapping

    def _eval(self, term: Term, vm: dict[str, Term]) -> Term:
        return self.resolve(substitute(term, self._subst_map(vm)))

    def _emit_ensures(self, path: list[Term], vm: dict[str, Term], out: list[WPObligation]) -> None:
        for clause in self.ensures:
            out.append(WPObligation(context=list(path), goal=self._eval(clause, vm)))

    def _rename(self, name: str, vm: dict[str, Term]) -> Term:
        fresh = self.fresh.fresh(name)
        self.sorts[fresh] = self.sorts.get(name, "int")
        new = Term(op="var", args=[fresh])
        vm[name] = new
        return new

    def walk(
        self, stmts: list[Stmt], path: list[Term], vm: dict[str, Term], out: list[WPObligation]
    ) -> bool:
        """Walk statements; returns True if control reaches the end (no return)."""
        returned = False
        for stmt in stmts:
            match stmt:
                case AssumeStmt(term=term):
                    path.append(self._eval(term, vm))
                case AssertStmt(term=term, by_body=by_body):
                    goal = self._eval(term, vm)
                    if by_body:
                        by_path = list(path)
                        by_vm = dict(vm)
                        # nested assert obligations first (program order)
                        self.walk(by_body, by_path, by_vm, out)
                        context = by_path
                    else:
                        context = list(path)
                    out.append(WPObligation(context=context, goal=goal))
                    path.append(goal)  # the assert is assumed downstream
                case AssignStmt(target=name, term=value) if isinstance(name, str):
                    vm[name] = self._eval(value, vm)
                case AssignStmt(target=(aname, idx), term=value):
                    sort = self.sorts.get(aname, "int")
                    update_op = "seq.update" if sort == "seq" else "store"
                    base = vm.get(aname)
                    if base is None:
                        base = Term(op="var", args=[aname])
                    vm[aname] = Term(
                        op=update_op,
                        args=[
                            base,
                            self._eval(idx, vm),
                            self._eval(value, vm),
                        ],
                    )
                case HavocStmt(names=names):
                    for n in names:
                        self._rename(n, vm)
                case WhileStmt(guard=guard, invariants=invariants, body=body):
                    self._walk_while(guard, invariants, body, path, vm, out)
                case VarStmt():
                    pass
                case ReturnStmt():
                    if not returned:
                        self._emit_ensures(path, vm, out)
                        returned = True
                    # everything after is unreachable: vacuously satisfiable
                    path.append(Term(op="const", args=[False]))
                case _:  # pragma: no cover - all subset statements are handled
                    raise AssertionError(f"unhandled statement: {stmt!r}")
        return not returned

    def _walk_while(
        self,
        guard: Term,
        invariants: list[Term],
        body: list[Stmt],
        path: list[Term],
        vm: dict[str, Term],
        out: list[WPObligation],
    ) -> None:
        invs_init = [self._eval(i, vm) for i in invariants]
        if invs_init:
            # initiation: the pre-loop state establishes the invariant
            out.append(WPObligation(context=list(path), goal=_and(invs_init)))

        # loop-head frame (inductive step): havoc every variable modified by
        # the loop body BEFORE evaluating I@head and G@head so preservation
        # and body-internal asserts hold for an arbitrary iteration state,
        # never assuming pre-loop values (sound Boogie WP semantics).
        modified = sorted(_modified_vars(body))
        head_vm = dict(vm)
        for name in modified:
            self._rename(name, head_vm)
        guard_head = self._eval(guard, head_vm)
        invs_head = [self._eval(i, head_vm) for i in invariants]

        # body obligations run under the loop-head frame: I@head ∧ G@head assumed
        body_path = [*path, *invs_head, guard_head]
        body_vm = dict(head_vm)
        self.walk(body, body_path, body_vm, out)

        if invariants:
            # preservation: from body_path (path, I@head, G@head, and any body
            # assumes/asserts), the post-body state re-establishes I
            invs_end = [self._eval(i, body_vm) for i in invariants]
            out.append(
                WPObligation(
                    context=list(body_path),
                    goal=_and(invs_end),
                )
            )

        # exit frame: modified variables take fresh arbitrary values
        for name in modified:
            self._rename(name, vm)
        invs_exit = [self._eval(i, vm) for i in invariants]
        guard_exit = self._eval(guard, vm)
        path.extend(invs_exit)
        path.append(Term(op="not", args=[guard_exit]))


def wp_procedure(
    proc: ProcedureDecl,
    base_context: list[Term],
    sorts: dict[str, str],
    resolve: Resolve,
) -> list[WPObligation]:
    """The WP obligations of one procedure body, in program order."""
    walker = _Walker(sorts, resolve, ensures=proc.ensures)
    out: list[WPObligation] = []
    path = list(base_context)
    vm: dict[str, Term] = {}
    if walker.walk(proc.body, path, vm, out):
        walker._emit_ensures(path, vm, out)
    return out
