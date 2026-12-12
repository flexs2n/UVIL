"""Solver model -> I6 Counterexample (kind=valuation).

Only scalar values (Int/Bool/Real literals) are extracted into the shared-theory
`valuation` map; the complete raw model text always travels in
`shared_render.smt_lib_valuation` so nothing is lost. The `human_summary` is a
name = value rendering and is permanently marked as unverified.
"""

from __future__ import annotations

from ...artifacts import Counterexample, Obligation
from ...artifacts.counterexample import BackendWitness, SharedRender
from ...artifacts.terms import Term
from .._common import UNVERIFIED_PREFIX
from .session import is_raw_smt2_obligation
from .source_map import backmap_valuation, needs_source_backmap


def _tokenize_model(text: str) -> list[str]:
    """Tokenize an SMT-LIB2 model preserving `(`, `)`, `|quoted|`, and string literals."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c == ";":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if c in ("(", ")"):
            tokens.append(c)
            i += 1
            continue
        if c == "|":
            j = i + 1
            while j < n and text[j] != "|":
                j += 1
            if j < n:
                j += 1
            tokens.append(text[i:j])
            i = j
            continue
        if c == '"':
            j = i + 1
            while j < n:
                if text[j] == '"' and j + 1 < n and text[j + 1] == '"':
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            tokens.append(text[i:j])
            i = j
            continue
        j = i + 1
        while j < n and text[j] not in " \t\r\n()":
            j += 1
        tokens.append(text[i:j])
        i = j
    return tokens


def _parse_sexpr(text: str) -> list[object]:
    """Tokenize/parse the (define-fun name () Sort Value) entries of a model."""
    tokens = _tokenize_model(text)
    entries: list[object] = []
    stack: list[list[object]] = []
    current: list[object] = entries
    for tok in tokens:
        if tok == "(":
            nxt: list[object] = []
            current.append(nxt)
            stack.append(current)
            current = nxt
        elif tok == ")":
            current = stack.pop() if stack else current
        else:
            current.append(tok)
    return entries


def _find_define_funs(node: object) -> list[list[object]]:
    found: list[list[object]] = []
    if isinstance(node, list):
        if node and node[0] == "define-fun":
            found.append(node)
        for child in node:
            if isinstance(child, list):
                found.extend(_find_define_funs(child))
    return found


def _to_const(value: object) -> Term | None:
    if isinstance(value, str):
        if value == "true":
            return Term(op="const", args=[True])
        if value == "false":
            return Term(op="const", args=[False])
        if value.startswith("#x") and len(value) > 2:
            try:
                hex_digits = value[2:]
                return Term(op="bvconst", args=[int(hex_digits, 16), 4 * len(hex_digits)])
            except ValueError:
                return None
        if value.startswith("#b") and len(value) > 2:
            try:
                bits = value[2:]
                return Term(op="bvconst", args=[int(bits, 2), len(bits)])
            except ValueError:
                return None
        try:
            return Term(op="const", args=[int(value)])
        except ValueError:
            pass
        try:
            return Term(op="const", args=[float(value)])
        except ValueError:
            return None
    if isinstance(value, list):
        if len(value) == 2 and value[0] == "-":
            inner = _to_const(value[1])
            if (
                inner is not None
                and inner.op == "const"
                and inner.args
                and isinstance(inner.args[0], (int, float))
                and not isinstance(inner.args[0], bool)
            ):
                return Term(op="const", args=[-inner.args[0]])
            return None
        if (
            len(value) == 3
            and value[0] == "_"
            and isinstance(value[1], str)
            and isinstance(value[2], str)
            and value[1].startswith("bv")
        ):
            try:
                return Term(op="bvconst", args=[int(value[1][2:]), int(value[2])])
            except ValueError:
                return None
        if len(value) == 3 and value[0] == "/":
            num = _to_const(value[1])
            den = _to_const(value[2])
            if (
                num is not None
                and den is not None
                and num.op == "const"
                and den.op == "const"
                and isinstance(num.args[0], (int, float))
                and not isinstance(num.args[0], bool)
                and isinstance(den.args[0], (int, float))
                and not isinstance(den.args[0], bool)
                and den.args[0] != 0
            ):
                return Term(op="const", args=[num.args[0] / den.args[0]])
            return None
    return None


def parse_model_valuation(model_text: str) -> dict[str, Term]:
    """Extract scalar `define-fun` bindings from a raw SMT-LIB model text."""
    valuation: dict[str, Term] = {}
    for entry in _find_define_funs(_parse_sexpr(model_text)):
        # (define-fun name () Sort Value)
        if len(entry) != 5 or not isinstance(entry[1], str):
            continue
        term = _to_const(entry[4])
        if term is not None:
            valuation[entry[1]] = term
    return valuation


def build_counterexample(obl: Obligation, model_text: str) -> Counterexample:
    raw_valuation = parse_model_valuation(model_text)
    if is_raw_smt2_obligation(obl) or needs_source_backmap(raw_valuation):
        valuation, _mapping = backmap_valuation(raw_valuation)
    else:
        valuation = raw_valuation
    summary = "\n".join(f"{name} = {term_model_value(term)}" for name, term in valuation.items())
    return Counterexample(
        obligation_ref=_obligation_ref(obl),
        kind="valuation",
        valuation=valuation or None,
        shared_render=SharedRender(
            smt_lib_valuation=model_text,
            human_summary=f"{UNVERIFIED_PREFIX}\n{summary}" if valuation else UNVERIFIED_PREFIX,
        ),
        backend_witness=BackendWitness(format="smt-lib2-model", payload=model_text),
    )


def term_model_value(term: Term) -> str:
    if term.op == "const" and term.args:
        value = term.args[0]
        if isinstance(value, bool):
            return "true" if value else "false"
        return str(value)
    if term.op == "bvconst" and len(term.args) == 2:
        return f"{term.args[0]}#{term.args[1]}"
    return f"<{term.op}>"


def _obligation_ref(obl: Obligation) -> str:
    from ...artifacts import artifact_id

    return artifact_id(obl)
