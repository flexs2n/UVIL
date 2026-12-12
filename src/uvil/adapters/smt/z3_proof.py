"""In-process Z3 proof extraction and structural audit (`z3-proof-sexpr`).

Z3 native proof objects are NOT independently checked by an external kernel
(unlike Carcara on Alethe or Lean 4 / Isabelle). Following R1, these artifacts
always carry `checker.independent=False` and `kernel_hash=None`, while
preserving the full proof s-expression and verifying structural well-formedness
(balanced s-expressions, non-empty proof steps, and a root step concluding `false`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ...artifacts import Diagnostic, Obligation, Proof, artifact_id, sha256_hex
from ...artifacts.proof import BackendDescriptor, Checker, ProofPayload

Z3_PROOF_FORMAT = "z3-proof-sexpr"


@dataclass(frozen=True)
class Z3ProofAudit:
    ok: bool
    root_is_false: bool
    step_count: int
    rules: dict[str, int] = field(default_factory=dict)
    reason: str | None = None


def _tokenize_sexpr(text: str) -> list[str]:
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
        if c == "|":
            j = i + 1
            while j < n and text[j] != "|":
                j += 1
            if j < n:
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


def _parse_one(tokens: list[str], pos: int) -> tuple[object, int]:
    tok = tokens[pos]
    if tok == ")":
        raise ValueError("unexpected closing parenthesis in Z3 proof")
    if tok != "(":
        return tok, pos + 1
    items: list[object] = []
    pos += 1
    while pos < len(tokens) and tokens[pos] != ")":
        child, pos = _parse_one(tokens, pos)
        items.append(child)
    if pos >= len(tokens) or tokens[pos] != ")":
        raise ValueError("unterminated s-expression in Z3 proof")
    return items, pos + 1


def _walk_proof_stats(
    node: object, bindings: dict[str, object], rules: dict[str, int], *, budget: list[int]
) -> object:
    """Count unique proof rule applications and unwrap `let` bindings to find the root step."""
    if budget[0] <= 0:
        return node
    budget[0] -= 1
    if isinstance(node, str):
        return bindings.get(node, node)
    if not isinstance(node, list) or not node:
        return node
    head = node[0]
    if head == "let" and len(node) == 3 and isinstance(node[1], list):
        local_bindings = dict(bindings)
        for pair in node[1]:
            if isinstance(pair, list) and len(pair) == 2 and isinstance(pair[0], str):
                resolved_val = _walk_proof_stats(pair[1], local_bindings, rules, budget=budget)
                local_bindings[pair[0]] = resolved_val
        return _walk_proof_stats(node[2], local_bindings, rules, budget=budget)
    if isinstance(head, str):
        rules[head] = rules.get(head, 0) + 1
    return node


def audit_z3_proof(problem_smt2: str, proof_sexpr: str) -> Z3ProofAudit:
    """Structurally audit a Z3 proof s-expression (non-empty, balanced, root concludes `false`)."""
    del problem_smt2
    stripped = proof_sexpr.strip()
    if not stripped:
        return Z3ProofAudit(
            ok=False, root_is_false=False, step_count=0, reason="empty Z3 proof s-expression"
        )
    tokens = _tokenize_sexpr(stripped)
    if not tokens:
        return Z3ProofAudit(
            ok=False, root_is_false=False, step_count=0, reason="empty Z3 proof token stream"
        )
    try:
        ast, next_pos = _parse_one(tokens, 0)
    except ValueError as e:
        return Z3ProofAudit(ok=False, root_is_false=False, step_count=0, reason=str(e))
    if next_pos != len(tokens):
        return Z3ProofAudit(
            ok=False,
            root_is_false=False,
            step_count=0,
            reason="trailing tokens after Z3 proof root",
        )

    rules: dict[str, int] = {}
    root = _walk_proof_stats(ast, {}, rules, budget=[200_000])
    step_count = sum(rules.values())
    if step_count == 0 or not isinstance(root, list) or not root:
        return Z3ProofAudit(
            ok=False,
            root_is_false=False,
            step_count=step_count,
            rules=rules,
            reason="Z3 proof has no rule application at root",
        )

    # Z3 proof root node ends with the proved conclusion formula (`false` for refutation proofs).
    root_is_false = root[-1] == "false"
    if not root_is_false:
        return Z3ProofAudit(
            ok=False,
            root_is_false=False,
            step_count=step_count,
            rules=rules,
            reason=f"Z3 proof root conclusion is {root[-1]!r}, expected 'false'",
        )
    return Z3ProofAudit(ok=True, root_is_false=True, step_count=step_count, rules=rules)


def build_z3_proof_artifact(
    obl: Obligation,
    *,
    solver_version: str,
    problem_smt2: str,
    proof_sexpr: str,
) -> tuple[Proof | None, Diagnostic | None]:
    """Audit and wrap a Z3 proof s-expression into an I5 `Proof` (`independent=False`)."""
    obl_ref = artifact_id(obl)
    audit = audit_z3_proof(problem_smt2, proof_sexpr)
    if not audit.ok:
        return None, Diagnostic(
            obligation_ref=obl_ref,
            kind="semantic-mismatch",
            native_message=f"Z3 proof audit failed: {audit.reason}",
        )
    return (
        Proof(
            obligation_ref=obl_ref,
            backend=BackendDescriptor(name="z3", version=solver_version, kernel_hash=None),
            payload=ProofPayload(
                format=Z3_PROOF_FORMAT,
                inline=proof_sexpr,
                metadata={
                    "problem_sha256": sha256_hex(problem_smt2.encode("utf-8")),
                    "step_count": audit.step_count,
                    "rules": audit.rules,
                    "root_is_false": audit.root_is_false,
                },
            ),
            checker=Checker(entry="uvil.z3_proof_audit", independent=False, version=solver_version),
        ),
        None,
    )
