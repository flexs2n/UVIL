"""Lean theorem encoder: I4 sequents -> standalone `by omega` theorem files.

Discovery findings pinned for the M3 toolchain (leanprover/lean4:v4.33.1,
see tests/test_lean_discovery.py):

- `omega` proves linear Int arithmetic (conjunctive/disjunctive Int
  comparisons in hypotheses and goals).
- Bool atoms work only as direct literal-coerced facts (`p = true`,
  `p = false`); boolean connectives over pure Bool atoms are NOT
  omega-provable, and neither is general Bool-Bool equality (`p = q`).
- `ite` on Int operands is handled (minmax/abs-bound corpus families join the
  slice).
- Lean 4.33 `Int` `/`/`%` are floored (`(-7)/2 = -4`, `(-7)%2 = 1`), which
  MATCHES SMT-LIB Euclidean `div`/`mod` for positive divisors. The encoder
  still restricts `/`/`%` to provably-positive constant divisors (via
  constant-pin propagation of context equalities `var == K`) - Euclidean
  semantics is only well-behaved there; anything else is
  `UnsupportedTermError` (fail loud, R3).
- Quantifiers over Int are supported ONLY with simple comparison bodies:
  `∀ i, i < n` and `∃ j, j = 3` discharge, but implication/conjunction spines
  inside a quantified hypothesis do NOT (pinned by discovery) - the encoder
  fails loud on those shapes.
- Real, arrays, seq, nonlinear `*`, and opaque terms have no encoding:
  `UnsupportedTermError` carries the verbatim SMT sexpr for the I7
  `semantic-mismatch` diagnostic.

The generated theorem is self-contained: `lean file.lean` under the pinned
toolchain is the entire checking procedure (offline kernel attestation).
"""

from __future__ import annotations

import re

from ... import translate
from ...artifacts import Obligation, artifact_id
from ...artifacts.terms import Term, term_vars, to_smt
from .._common import havoc_rename_map, pin_constants

TARGET_KIND = "lean4-theorem"

_VALID_LEAN_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_']*$")
_LEAN_RESERVED = frozenset(
    {
        "in",
        "let",
        "fun",
        "match",
        "do",
        "by",
        "where",
        "end",
        "with",
        "then",
        "else",
        "if",
        "theorem",
        "lemma",
        "def",
        "axiom",
        "sorry",
        "admit",
        "opaque",
        "structure",
        "inductive",
        "class",
        "instance",
        "namespace",
        "section",
        "open",
        "variable",
        "import",
        "universe",
        "true",
        "false",
        "Prop",
        "Type",
        "Sort",
        "Int",
        "Bool",
        "forall",
        "exists",
        "have",
        "show",
        "from",
        "calc",
        "return",
    }
)

# var_sorts values that have a Lean rendering (SMT sort string -> Lean type).
_LEAN_SORTS = {
    "Int": "Int",
    "Bool": "Bool",
    "(Array Int Int)": "Int → Int",
    "(Seq Int)": "List Int",
}
_BV_SORT_RE = re.compile(r"^\(_\s+BitVec\s+(\d+)\)$")
_ARRAY_SORT = "Int → Int"
_SEQ_SORT = "List Int"
_SEQ_OOB_HELPER = "_uvil_seq_oob"
_BV_BINARY_OPS = {
    "bvadd": "+",
    "bvsub": "-",
    "bvmul": "*",
    "bvudiv": "/",
    "bvurem": "%",
    "bvand": "&&&",
    "bvor": "|||",
    "bvxor": "^^^",
    "bvshl": "<<<",
    "bvlshr": ">>>",
}
_BV_FUNC_BINARY_OPS = {
    "bvsdiv": "BitVec.sdiv",
    "bvsrem": "BitVec.srem",
    "bvashr": "BitVec.sshiftRight'",
}
_BV_REL_OPS = {
    "bvult": ("BitVec.ult", False),
    "bvule": ("BitVec.ule", False),
    "bvugt": ("BitVec.ult", True),
    "bvuge": ("BitVec.ule", True),
    "bvslt": ("BitVec.slt", False),
    "bvsle": ("BitVec.sle", False),
    "bvsgt": ("BitVec.slt", True),
    "bvsge": ("BitVec.sle", True),
}

_INT = "Int"
_BOOL = "Bool"


def _lean_sort_for(smt_sort: str) -> str | None:
    if smt_sort in _LEAN_SORTS:
        return _LEAN_SORTS[smt_sort]
    m = _BV_SORT_RE.match(smt_sort.strip())
    if m is not None:
        width = int(m.group(1))
        if width > 0:
            return f"BitVec {width}"
    return None


def _is_bv_sort(lean_sort: str) -> bool:
    return lean_sort.startswith("BitVec ")


class UnsupportedTermError(ValueError):
    """A term outside the omega-provable LIA subset (fail loud, R3).

    `native_message` carries the verbatim SMT sexpr of the offending fragment
    so the emitted I7 `semantic-mismatch` round-trips.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.native_message = message


def _unsupported(reason: str, frag: Term) -> UnsupportedTermError:
    try:
        sexpr = to_smt(frag)
    except ValueError:
        sexpr = repr(frag)
    return UnsupportedTermError(f"term outside the Lean/omega subset: {reason}\n{sexpr}")


def _is_int_const(t: Term) -> bool:
    return (
        t.op == "const"
        and bool(t.args)
        and isinstance(t.args[0], int)
        and not isinstance(t.args[0], bool)
    )


def _int_const(value: int) -> str:
    return f"({value})" if value < 0 else str(value)


def _is_collection_sort(lean_sort: str) -> bool:
    return lean_sort in (_ARRAY_SORT, _SEQ_SORT)


class _Encoder:
    def __init__(
        self,
        var_sorts: dict[str, str],
        rename: dict[str, str] | None = None,
        used_names: set[str] | None = None,
    ) -> None:
        self._sorts = var_sorts
        self._rename = rename or {}
        self._used_names = set(used_names or ())
        self._fresh_counter = 0
        self.uses_bv = False
        self.uses_int = False
        self.uses_collections = False
        self.uses_seq_nth = False

    def fresh_ident(self, prefix: str = "_k") -> str:
        while True:
            cand = prefix if self._fresh_counter == 0 else f"{prefix}{self._fresh_counter}"
            self._fresh_counter += 1
            if cand not in self._used_names and cand not in _LEAN_RESERVED:
                self._used_names.add(cand)
                return cand

    def ident(self, name: str, frag: Term) -> str:
        rendered = self._rename.get(name, name)
        if not _VALID_LEAN_IDENT.match(rendered) or rendered in _LEAN_RESERVED:
            raise _unsupported(f"variable name {name!r} is not a valid Lean identifier", frag)
        self._used_names.add(rendered)
        return rendered

    def sort_of(self, name: str) -> str:
        sort = self._sorts.get(name, "Int")
        lean_sort = _lean_sort_for(sort)
        if lean_sort is None:
            raise _unsupported(
                f"variable {name!r} has unsupported sort {sort!r}",
                Term(op="var", args=[name]),
            )
        if _is_bv_sort(lean_sort):
            self.uses_bv = True
        elif _is_collection_sort(lean_sort):
            self.uses_collections = True
        elif lean_sort == _INT:
            self.uses_int = True
        return lean_sort

    # -- term positions (Int- or Bool-typed) -----------------------------------

    def term(self, t: Term) -> tuple[str, str]:
        """Render an Int/Bool-typed term; returns (lean_text, sort)."""
        op = t.op
        args = t.args

        if op == "var":
            name = args[0] if args and isinstance(args[0], str) else "?"
            return self.ident(name, t), self.sort_of(name)

        if op == "const":
            value = args[0] if args else None
            if isinstance(value, bool):
                return ("true" if value else "false"), _BOOL
            if isinstance(value, int):
                self.uses_int = True
                return _int_const(value), _INT
            if isinstance(value, float):
                raise _unsupported("Real constants have no omega encoding", t)
            raise _unsupported(f"unsupported constant {value!r}", t)

        if op == "bvconst":
            if (
                len(args) != 2
                or not isinstance(args[0], int)
                or isinstance(args[0], bool)
                or not isinstance(args[1], int)
                or isinstance(args[1], bool)
                or args[1] <= 0
            ):
                raise _unsupported("bvconst requires (int, positive_width)", t)
            self.uses_bv = True
            val, width = args[0], args[1]
            return f"(BitVec.ofNat {width} {val % (1 << width)})", f"BitVec {width}"

        if op in ("bvneg", "bvnot"):
            if len(args) != 1 or not isinstance(args[0], Term):
                raise _unsupported(f"{op} requires one operand", t)
            inner_s, inner_sort = self.term(args[0])
            if not _is_bv_sort(inner_sort):
                raise _unsupported(f"{op} requires BitVec operand", t)
            self.uses_bv = True
            prefix = "-" if op == "bvneg" else "~~~"
            return f"({prefix}{inner_s})", inner_sort

        if op in _BV_BINARY_OPS or op in _BV_FUNC_BINARY_OPS:
            if len(args) != 2 or not all(isinstance(a, Term) for a in args):
                raise _unsupported(f"{op} requires two term operands", t)
            left_t, right_t = (a for a in args if isinstance(a, Term))
            left_s, left_sort = self.term(left_t)
            right_s, right_sort = self.term(right_t)
            if not _is_bv_sort(left_sort) or left_sort != right_sort:
                raise _unsupported(f"{op} requires matching BitVec operands", t)
            self.uses_bv = True
            if op in _BV_BINARY_OPS:
                return f"({left_s} {_BV_BINARY_OPS[op]} {right_s})", left_sort
            fn = _BV_FUNC_BINARY_OPS[op]
            return f"({fn} {left_s} {right_s})", left_sort

        if op == "ite":
            if len(args) != 3 or not all(isinstance(a, Term) for a in args):
                raise _unsupported("ite requires (cond, then, else) terms", t)
            cond, then_t, else_t = (a for a in args if isinstance(a, Term))
            then_s, then_sort = self.term(then_t)
            else_s, else_sort = self.term(else_t)
            if then_sort != else_sort:
                raise _unsupported("ite branches have mismatched sorts", t)
            cond_s = self.prop(cond)
            return f"(if {cond_s} then {then_s} else {else_s})", then_sort

        if op in ("add", "sub", "mul", "neg", "intdiv", "mod"):
            return self._arith(t)

        if op == "select":
            if len(args) != 2 or not all(isinstance(a, Term) for a in args):
                raise _unsupported("select requires (array, index) terms", t)
            arr_t, idx_t = (a for a in args if isinstance(a, Term))
            arr_s, arr_sort = self.term(arr_t)
            idx_s, idx_sort = self.term(idx_t)
            if arr_sort != _ARRAY_SORT or idx_sort != _INT:
                raise _unsupported("select requires (Array Int Int) and Int index", t)
            self.uses_collections = True
            return f"({arr_s} {idx_s})", _INT

        if op == "store":
            if len(args) != 3 or not all(isinstance(a, Term) for a in args):
                raise _unsupported("store requires (array, index, value) terms", t)
            arr_t, idx_t, val_t = (a for a in args if isinstance(a, Term))
            arr_s, arr_sort = self.term(arr_t)
            idx_s, idx_sort = self.term(idx_t)
            val_s, val_sort = self.term(val_t)
            if arr_sort != _ARRAY_SORT or idx_sort != _INT or val_sort != _INT:
                raise _unsupported("store requires (Array Int Int), Int index, and Int value", t)
            self.uses_collections = True
            binder = self.fresh_ident()
            return (
                f"(fun {binder} => if {binder} = {idx_s} then {val_s} else {arr_s} {binder})",
                _ARRAY_SORT,
            )

        if op == "seq.empty":
            self.uses_collections = True
            return "([] : List Int)", _SEQ_SORT

        if op == "seq.cons":
            if len(args) != 2 or not all(isinstance(a, Term) for a in args):
                raise _unsupported("seq.cons requires (elem, seq) terms", t)
            elem_t, seq_t = (a for a in args if isinstance(a, Term))
            elem_s, elem_sort = self.term(elem_t)
            seq_s, seq_sort = self.term(seq_t)
            if elem_sort != _INT or seq_sort != _SEQ_SORT:
                raise _unsupported("seq.cons requires Int element and (Seq Int)", t)
            self.uses_collections = True
            return f"({elem_s} :: {seq_s})", _SEQ_SORT

        if op == "seq.len":
            if len(args) != 1 or not isinstance(args[0], Term):
                raise _unsupported("seq.len requires one sequence term", t)
            seq_s, seq_sort = self.term(args[0])
            if seq_sort != _SEQ_SORT:
                raise _unsupported("seq.len requires (Seq Int)", t)
            self.uses_collections = True
            return f"({seq_s}.length : Int)", _INT

        if op == "seq.nth":
            if len(args) != 2 or not all(isinstance(a, Term) for a in args):
                raise _unsupported("seq.nth requires (seq, index) terms", t)
            seq_t, idx_t = (a for a in args if isinstance(a, Term))
            seq_s, seq_sort = self.term(seq_t)
            idx_s, idx_sort = self.term(idx_t)
            if seq_sort != _SEQ_SORT or idx_sort != _INT:
                raise _unsupported("seq.nth requires (Seq Int) and Int index", t)
            self.uses_collections = True
            self.uses_seq_nth = True
            return (
                f"(if (0 ≤ {idx_s} ∧ {idx_s} < ({seq_s}.length : Int)) "
                f"then {seq_s}.getD (Int.toNat {idx_s}) 0 else {_SEQ_OOB_HELPER} {seq_s} {idx_s})",
                _INT,
            )

        if op in ("forall", "exists"):
            raise _unsupported("quantifiers are propositions", t)

        raise _unsupported(f"operator {op!r} has no Lean operand encoding", t)

    def _arith(self, t: Term) -> tuple[str, str]:
        op = t.op
        args = t.args
        names = term_vars(t)
        if (
            op in ("add", "sub", "mul", "neg", "intdiv", "mod")
            and all(self.sort_of(n) == _INT for n in names)
            and (lia := translate.encode_lia(t)) is not None
        ):
            return (
                translate.lia_to_lean(lia, ident_fn=lambda n: self.ident(n, t), source_term=t),
                _INT,
            )
        if op == "neg":
            if len(args) != 1 or not isinstance(args[0], Term):
                raise _unsupported("neg requires one operand", t)
            (inner, sort) = self.term(args[0])
            if sort != _INT:
                raise _unsupported("negation over Bool operands", t)
            return f"(-{inner})", _INT

        operands = [a for a in args if isinstance(a, Term)]
        if len(operands) != len(args) or len(operands) < 2:
            raise _unsupported(f"{op!r} requires term operands", t)

        texts: list[str] = []
        for a in operands:
            (s, sort) = self.term(a)
            if sort != _INT:
                raise _unsupported(f"{op!r} over {sort} operands", t)
            texts.append(s)

        if op == "add":
            return ("(" + " + ".join(texts) + ")"), _INT
        if op == "sub":
            return ("(" + " - ".join(texts) + ")"), _INT
        if op == "mul":
            if len(texts) != 2:
                raise _unsupported("mul is binary", t)
            # LIA guard: multiplication only when one side is a literal.
            if not any(_is_int_const(a) for a in operands):
                raise _unsupported("nonlinear multiplication (both operands symbolic)", t)
            return f"({texts[0]} * {texts[1]})", _INT
        if op in ("intdiv", "mod"):
            # Divisor must be a positive integer literal: Lean's floored Int
            # division matches SMT-LIB Euclidean div/mod only for positive
            # divisors (discovery-pinned); other shapes stay unsupported.
            divisor = operands[1]
            if not (
                _is_int_const(divisor) and isinstance(divisor.args[0], int) and divisor.args[0] > 0
            ):
                raise _unsupported(
                    "div/mod requires a positive constant divisor "
                    "(Lean / and % are floored and agree with SMT-LIB "
                    "Euclidean div/mod only for positive divisors)",
                    t,
                )
            symbol = "/" if op == "intdiv" else "%"
            return f"({texts[0]} {symbol} {texts[1]})", _INT
        raise _unsupported(f"operator {op!r}", t)  # pragma: no cover - guarded above

    # -- proposition positions --------------------------------------------------

    def prop(self, t: Term) -> str:
        """Render a Prop-position term (the goal / a context hypothesis)."""
        op = t.op
        args = t.args

        if op == "var":
            name = args[0] if args and isinstance(args[0], str) else "?"
            sort = self.sort_of(name)
            if sort == _BOOL:
                # Bare Bool variables coerce via `= true` (omega's idiom).
                return f"{self.ident(name, t)} = true"
            raise _unsupported(f"bare {sort} variable in proposition position", t)

        if op == "const":
            value = args[0] if args else None
            if isinstance(value, bool):
                return f"{'true' if value else 'false'} = true"
            raise _unsupported(f"constant {value!r} in proposition position", t)

        if op in ("and", "or", "not", "implies"):
            parts = [self.prop(a) for a in args if isinstance(a, Term)]
            if len(parts) != len(args) or not parts:
                raise _unsupported(f"{op!r} requires term operands", t)
            if op == "not":
                return f"(¬{parts[0]})"
            sep = {"and": " ∧ ", "or": " ∨ ", "implies": " → "}[op]
            return "(" + sep.join(parts) + ")"

        if op in ("eq", "neq", "lt", "le", "gt", "ge") or op in _BV_REL_OPS:
            return self._relational(t)

        if op == "ite":
            # Prop-typed ite (branches are propositions) is outside the slice.
            raise _unsupported("ite over propositions (Bool branches)", t)

        if op in ("forall", "exists"):
            if len(args) != 3 or not (isinstance(args[0], str) and isinstance(args[1], str)):
                raise _unsupported("quantifier requires (name, sort, body)", t)
            name, sort, body = args[0], args[1], args[2]
            if sort not in _LEAN_SORTS:
                raise _unsupported(f"quantifier over sort {sort!r}", t)
            if not isinstance(body, Term):
                raise _unsupported("quantifier body must be a term", t)
            inner_rename = {k: v for k, v in self._rename.items() if k != name}
            inner = _Encoder({**self._sorts, name: sort}, rename=inner_rename)
            bound_name = inner.ident(name, t)

            # C3 fragment extension (ADR 0012 §5): BOUNDED `forall` over Int
            # ranges - `lo ≤ i → i < hi → P` in goal and hypothesis positions
            # (constant bounds). Measured omega boundaries (live kernel,
            # 2026-09-14): EXISTS with a bound conjunction spine reports "no
            # usable constraints found" (∃ stays single-comparison, the
            # discovery pin); variable bounds fail inside nested quantifiers.
            # Anything else keeps failing loud below.
            range_shape = _bounded_range_shape(name, bound_name, body) if op == "forall" else None
            if range_shape is not None:
                bounds, conclusion = range_shape
                body_prop = inner.prop(conclusion)
                guard_chain = " → ".join(bounds)
                return f"(∀ {bound_name} : {sort}, {guard_chain} → {body_prop})"

            # Discovery pin: omega discharges quantified hypotheses only with
            # simple comparison bodies; implication/conjunction spines inside
            # a quantifier do NOT work - fail loud instead of emitting a
            # theorem the kernel will reject.
            if body.op not in ("eq", "neq", "lt", "le", "gt", "ge"):
                raise _unsupported(
                    "quantifier body must be a single Int comparison "
                    "(or a BOUNDED range over Int: `L <= i && i < U ==> P` - "
                    "omega does not discharge unbounded implication/conjunction "
                    "spines inside quantified hypotheses)",
                    t,
                )
            return f"({'∀' if op == 'forall' else '∃'} {bound_name} : {sort}, {inner.prop(body)})"

        raise _unsupported(f"operator {op!r} has no Lean proposition encoding", t)

    def _relational(self, t: Term) -> str:
        op = t.op
        operands = [a for a in t.args if isinstance(a, Term)]
        if len(operands) != 2:
            raise _unsupported(f"{op!r} is binary", t)
        (a_text, a_sort) = self.term(operands[0])
        (b_text, b_sort) = self.term(operands[1])
        if a_sort != b_sort:
            raise _unsupported(f"relational {op!r} over mixed sorts", t)
        if op in _BV_REL_OPS:
            if not _is_bv_sort(a_sort):
                raise _unsupported(f"{op!r} requires BitVec operands", t)
            self.uses_bv = True
            fn, swapped = _BV_REL_OPS[op]
            lhs, rhs = (b_text, a_text) if swapped else (a_text, b_text)
            return f"(({fn} {lhs} {rhs}) = true)"
        if _is_bv_sort(a_sort):
            if op not in ("eq", "neq"):
                raise _unsupported(f"signed/unsigned BitVec relation cannot use {op!r}", t)
            self.uses_bv = True
            symbol = "=" if op == "eq" else "≠"
            return f"({a_text} {symbol} {b_text})"
        if _is_collection_sort(a_sort):
            if op not in ("eq", "neq"):
                raise _unsupported(f"collection relation cannot use {op!r}", t)
            self.uses_collections = True
            symbol = "=" if op == "eq" else "≠"
            return f"({a_text} {symbol} {b_text})"
        if a_sort == _BOOL:
            # omega only sees Bool atoms through `= true`: general Bool-Bool
            # equality is NOT omega-provable (discovery finding) - fail loud
            # except the literal-coerced forms.
            if op in ("eq", "neq") and all(
                isinstance(o, Term) and o.op == "const" and isinstance(o.args[0], bool)
                for o in operands
            ):
                body = f"({a_text} = {b_text})"
                return body if op == "eq" else f"(¬{body})"
            raise _unsupported(
                "Bool relations beyond literal equality (e.g. `p = q`) are not omega-provable",
                t,
            )
        self.uses_int = True
        symbol = {"lt": "<", "le": "≤", "gt": ">", "ge": "≥", "eq": "=", "neq": "≠"}[op]
        return f"({a_text} {symbol} {b_text})"


def _spine(t: Term, op: str) -> list[Term]:
    """Flatten a left/right-nested `op` spine (and/implies) into conjuncts."""
    if t.op != op:
        return [t]
    out: list[Term] = []
    for a in t.args:
        if isinstance(a, Term):
            out.extend(_spine(a, op))
    return out


def _is_bound_var(t: Term, name: str) -> bool:
    return t.op == "var" and len(t.args) == 1 and t.args[0] == name


def _bounded_range_shape(
    name: str, rendered_name: str, body: Term
) -> tuple[list[str], Term] | None:
    """Recognize the C3 bounded-`forall` shape; None when the body is not one.

    body = implies(range-guard, conclusion) where every conjunct of the range
    guard is an exact comparison between the bare bound variable `name` (never
    a compound expression like `i + 10`) and an Int constant, with at least one
    lower AND one upper bound. All bound conjuncts are preserved (never
    overwritten or dropped); anything else returns None so the discovery pin
    fails loud."""
    if body.op != "implies" or len(body.args) < 2:
        return None
    guard, conclusion = body.args[0], body.args[1]
    conjuncts = _spine(guard, "and") if isinstance(guard, Term) else []
    if not (
        isinstance(conclusion, Term) and conclusion.op in ("eq", "neq", "lt", "le", "gt", "ge")
    ):
        return None
    if not conjuncts:
        return None

    bounds: list[str] = []
    has_lower = False
    has_upper = False
    for c in conjuncts:
        if c.op not in ("lt", "le", "gt", "ge") or len(c.args) != 2:
            return None  # not a pure comparison spine: leave to the discovery pin
        (a, b) = (c.args[0], c.args[1])
        if not (isinstance(a, Term) and isinstance(b, Term)):
            return None
        a_is_var = _is_bound_var(a, name)
        b_is_var = _is_bound_var(b, name)
        if a_is_var == b_is_var:
            return None  # compound expression (e.g. i + 10 < 5), no binding, or i < i: fail loud
        # C3 scope rule: the bounds must be Int CONSTANTS. Variable bounds
        # are a measured omega boundary (live kernel, 2026-09-14): inside a
        # nested quantifier omega reports "no usable constraints found" -
        # they stay unsupported (fail loud), never approximated.
        bound_side = b if a_is_var else a
        if not (_is_int_const(bound_side) and isinstance(bound_side.args[0], int)):
            return None
        bound = _int_const(bound_side.args[0])
        if c.op in ("lt", "le"):
            if a_is_var:  # i < K / i <= K  -> upper bound
                bounds.append(f"({rendered_name} {'<' if c.op == 'lt' else '≤'} {bound})")
                has_upper = True
            else:  # K < i / K <= i  -> lower bound
                bounds.append(f"({bound} {'<' if c.op == 'lt' else '≤'} {rendered_name})")
                has_lower = True
        else:  # gt / ge
            if a_is_var:  # i > K / i >= K -> lower bound
                bounds.append(f"({bound} {'<' if c.op == 'gt' else '≤'} {rendered_name})")
                has_lower = True
            else:  # K > i / K >= i -> upper bound
                bounds.append(f"({rendered_name} {'<' if c.op == 'gt' else '≤'} {bound})")
                has_upper = True
    if not (has_lower and has_upper):
        return None  # unbounded on one side: the discovery pin applies (fail loud)
    return bounds, conclusion


def theorem_name(obl: Obligation) -> str:
    """Stable theorem name: `uvil_obl_` + 12-hex obligation-id hash prefix."""
    return "uvil_obl_" + artifact_id(obl).rsplit(":", 1)[-1][:12]


def _encode_statement(obl: Obligation) -> tuple[str, str]:
    """Encode `obl` into `(lean_statement_text, mode)` where mode is 'omega'|'bv_decide'|'grind'."""
    context, goal = pin_constants(obl)
    names = sorted(term_vars(goal) | {v for c in context for v in term_vars(c)})
    rename = havoc_rename_map(names)
    used = {rename.get(n, n) for n in names}
    encoder = _Encoder(dict(obl.sequent.var_sorts), rename=rename, used_names=used)

    hypothesis_props = [encoder.prop(c) for c in context]
    goal_prop = encoder.prop(goal)

    if encoder.uses_bv and (encoder.uses_int or encoder.uses_collections):
        raise _unsupported(
            "mixing BitVec with Int/Array/Seq in one theorem is outside the bv_decide subset",
            goal,
        )

    binder_parts = [
        f"({encoder.ident(name, Term(op='var', args=[name]))} : {encoder.sort_of(name)})"
        for name in names
    ]
    if encoder.uses_seq_nth:
        binder_parts.append(f"({_SEQ_OOB_HELPER} : List Int → Int → Int)")
    binders = f"∀ {' '.join(binder_parts)}, " if binder_parts else ""

    sequent = "".join(f"{h} → " for h in hypothesis_props) + goal_prop
    mode = "bv_decide" if encoder.uses_bv else ("grind" if encoder.uses_collections else "omega")
    return f"{binders}{sequent}", mode


def lean_statement(obl: Obligation) -> str:
    """The Lean statement text of an obligation (binders + sequent, no name
    and no proof) - the recorded claim the BEq probe checks for faithfulness."""
    statement, _mode = _encode_statement(obl)
    return statement


def to_lean_theorem(obl: Obligation) -> str:
    """Encode an obligation as a standalone Lean 4 theorem (`omega`, `bv_decide`, or `grind`).

    Raises `UnsupportedTermError` for anything outside the subset (the caller
    emits I7 `semantic-mismatch`; the obligation stays open).
    """
    # Unsupported sorts on any *declared* variable fail loud even if the term
    # happens not to reference them, so the slice metrics stay honest.
    for name, sort in sorted(obl.sequent.var_sorts.items()):
        if _lean_sort_for(sort) is None:
            raise _unsupported(
                f"variable {name!r} has unsupported sort {sort!r}",
                Term(op="var", args=[name]),
            )

    statement, mode = _encode_statement(obl)
    if mode == "bv_decide":
        return (
            "import Std.Tactic.BVDecide\n\n"
            f"theorem {theorem_name(obl)} : {statement} := by bv_decide"
        )
    if mode == "grind":
        return f"theorem {theorem_name(obl)} : {statement} := by grind"
    return f"theorem {theorem_name(obl)} : {statement} := by omega"
