"""BEq statement-equivalence probe (R4): kernel-checked statement faithfulness.

Proves `(statement) ↔ (sequent-encoding)` by `omega` - decidable on the LIA
slice (the ITPEval BEq generalization to linear arithmetic). The interface
accepts **any** statement text: M3's statements are generated from the same
Term (so the probe passes by construction and validates the plumbing), but
hand-written or LLM-translated statements get the identical guard later.

Outcome mapping (fail loud, never silently upgrade):
- kernel-accepted biconditional -> I9 `Translation` with
  `soundness_discipline="kernel-checked"` (source kind `obligation`, target
  kind `lean4-statement`) - the statement-faithfulness evidence that upgrades
  G1 to G2 in `record_lean`;
- omega rejection or unsupported term -> `"lossy"` with the divergent
  statement (and reason) in `residuals.dropped_fragments` - G2 withheld.

Discovery pins (leanprover/lean4:v4.33.1):
- `↔` between linear Int props discharges, including hypothesis chains -
  but ONLY with the binders hoisted into theorem parameters: a parenthesized
  `∀`-prefixed statement (`(∀ x, P) ↔ (∀ x, P)`) is INVISIBLE to omega
  ("no usable constraints found"). The probe therefore strips the leading
  `∀ (n : S) ...` binder prefix and hoists it into the theorem's parameter
  list; statements that do not share the sequent's binders fail to compile
  and come back `lossy` (honest).
- `↔` between pure Bool atoms does NOT discharge - those probes come back
  lossy, honestly.
"""

from __future__ import annotations

import hashlib
import re

from ...artifacts import Obligation, Translation, artifact_id, sha256_hex
from ...artifacts.translation import Residuals
from .backend import LeanBackend, LeanNotInstalled
from .encode import TARGET_KIND, UnsupportedTermError, lean_statement

BEQ_TARGET_KIND = "lean4-statement"

_FORALL_PREFIX = re.compile(r"^∀\s*(?P<binders>(?:\([^()]+\)\s*)+),(?P<body>.*)$", re.DOTALL)
_BINDER_GROUP = re.compile(r"\(([^()]+)\)")
_VALID_LEAN_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_']*$")
_BV_SORT_RE = re.compile(r"^BitVec\s+(\d+)$")
_ALLOWED_SORTS = frozenset({"Int", "Bool"})
# Strict allowlist for candidate Lean arithmetic/boolean/BitVec statements (replaces the
# porous regex blocklist so metaprogramming/commands like `#eval`, `run_cmd`,
# `sorryAx`, `admit`, or `.`-qualified names cannot reach `lean`).
_STMT_TOKEN_RE = re.compile(
    r"\s+|"
    r"BitVec\.(?:ofNat|ofInt|sdiv|srem|sshiftRight'|ult|ule|slt|sle)|"
    r"<->|->|/\\|\\/|<=|>=|!=|<<<|>>>|&&&|\|\|\||\^\^\^|~~~|"
    r"[().,:+\-*/%=≠<≤>≥∧∨¬→↔∀∃]|"
    r"\d+|"
    r"[A-Za-z_][A-Za-z0-9_']*"
)
_DISALLOWED_STMT_WORDS = frozenset(
    {
        "sorry",
        "sorryAx",
        "admit",
        "axiom",
        "theorem",
        "lemma",
        "def",
        "opaque",
        "abbrev",
        "structure",
        "inductive",
        "class",
        "instance",
        "macro",
        "syntax",
        "elab",
        "run_cmd",
        "declare_syntax_cat",
        "open",
        "import",
        "namespace",
        "section",
        "variable",
        "universe",
        "attribute",
        "set_option",
        "private",
        "protected",
        "noncomputable",
        "unsafe",
        "partial",
        "where",
        "by",
        "let",
        "do",
        "match",
        "with",
        "fun",
        "in",
        "end",
    }
)


def _is_safe_lean_expr(text: str) -> bool:
    """Allowlist lexer check: only LIA/Bool expressions and quantifiers."""
    if not text or "\n" in text or "\r" in text:
        return False
    pos = 0
    n = len(text)
    while pos < n:
        m = _STMT_TOKEN_RE.match(text, pos)
        if m is None:
            return False
        tok = m.group()
        pos = m.end()
        if tok == ".":
            return False
        if (tok[0].isalpha() or tok[0] == "_") and tok in _DISALLOWED_STMT_WORDS:
            return False
    return True


def _parse_lean_binders(binder_text: str) -> dict[str, str] | None:
    """Parse `(a b : Int) (p : Bool)` into `{name: sort}`. Returns None if malformed."""
    out: dict[str, str] = {}
    pos = 0
    for m in _BINDER_GROUP.finditer(binder_text):
        if binder_text[pos : m.start()].strip():
            return None
        pos = m.end()
        group = m.group(1).strip()
        if ":" not in group:
            return None
        names_part, sort_part = group.split(":", 1)
        sort = sort_part.strip()
        names = names_part.split()
        if not names or not sort:
            return None
        for name in names:
            out[name] = sort
    if binder_text[pos:].strip():
        return None
    return out


def beq_theorem_name(goal: Obligation, statement: str) -> str:
    """Stable probe name over (obligation, statement) - different statements
    for the same obligation get different probes."""
    payload = artifact_id(goal).encode("utf-8") + statement.encode("utf-8")
    return "uvil_beq_" + hashlib.sha256(payload).hexdigest()[:12]


def _split_binders(statement: str) -> tuple[str, str] | None:
    """Split a `∀ (n : S) ..., body` statement into (binder_groups, body).
    Returns None when there is no leading forall (the common ∀-free case)."""
    match = _FORALL_PREFIX.match(statement.strip())
    if match is None:
        return None
    return match.group("binders").strip(), match.group("body").strip()


def _is_allowed_sort(sort: str) -> bool:
    if sort in _ALLOWED_SORTS:
        return True
    m = _BV_SORT_RE.match(sort.strip())
    return m is not None and int(m.group(1)) > 0


def _probe_text(name: str, statement: str, sequent: str, *, uses_bv: bool = False) -> str | None:
    """Build the biconditional probe with binders hoisted into theorem
    parameters (discovery: parenthesized forall bodies are omega-invisible).
    Returns None when the candidate statement uses disallowed Lean tokens or
    binder types that disagree with the sequent (fail loud as lossy, S4)."""
    stmt_split = _split_binders(statement)
    seq_split = _split_binders(sequent)
    seq_map = _parse_lean_binders(seq_split[0]) if seq_split is not None else {}
    if stmt_split is not None:
        stmt_map = _parse_lean_binders(stmt_split[0])
        if stmt_map is None or seq_map is None:
            return None
        for var_name, var_sort in stmt_map.items():
            if not _VALID_LEAN_IDENT.match(var_name) or not _is_allowed_sort(var_sort):
                return None
            if var_name in seq_map and seq_map[var_name] != var_sort:
                return None
        # Also reject extra binders in candidate whose sorts aren't checked if sequent had binders
        if seq_map and set(stmt_map) != set(seq_map):
            return None
    binders, seq_body = seq_split if seq_split is not None else ("", sequent)
    stmt_body = stmt_split[1] if stmt_split is not None else statement.strip()
    if not _is_safe_lean_expr(stmt_body):
        return None
    params = f" {binders}" if binders else ""
    if uses_bv:
        return (
            "import Std.Tactic.BVDecide\n\n"
            f"theorem {name}{params} : ({stmt_body}) ↔ ({seq_body}) := by bv_decide"
        )
    return f"theorem {name}{params} : ({stmt_body}) ↔ ({seq_body}) := by omega"


def statement_equivalence(
    goal: Obligation,
    statement: str,
    backend: LeanBackend | None = None,
) -> Translation:
    """Probe whether `statement` is a faithful Lean rendering of `goal`'s
    sequent: emit `(statement) ↔ (sequent-encoding)` and let the pinned
    kernel decide. Returns an I9 `Translation`; never raises for a rejected
    statement (that is a `lossy` outcome, not an error)."""
    source_aid = artifact_id(goal)
    target_ref = f"{BEQ_TARGET_KIND}:{sha256_hex(statement.encode('utf-8'))}"
    base = Translation(
        source_artifact=source_aid,
        target_artifact=target_ref,
        source_kind="obligation",
        target_kind=BEQ_TARGET_KIND,
        soundness_discipline="lossy",
        notes=None,
    )

    def lossy(reason: str) -> Translation:
        return base.model_copy(
            update={
                "soundness_discipline": "lossy",
                "residuals": Residuals(dropped_fragments=[reason, statement]),
                "notes": (
                    "BEq statement-equivalence probe: statement not faithful to the obligation"
                ),
            }
        )

    try:
        sequent = lean_statement(goal)
    except UnsupportedTermError as e:
        return lossy(f"obligation has no Lean encoding: {e.native_message}")

    uses_bv = (
        any(s.strip().startswith("(_ BitVec ") for s in goal.sequent.var_sorts.values())
        or "BitVec" in sequent
    )
    probe = _probe_text(beq_theorem_name(goal, statement), statement, sequent, uses_bv=uses_bv)
    if probe is None:
        return lossy("candidate statement rejected by BEq binder/syntax guard")
    if backend is None:
        try:
            backend = LeanBackend()
        except LeanNotInstalled as e:
            return lossy(f"probe could not run (backend unavailable): {e}")

    (verdict,) = backend.check_batch([probe])
    if verdict.status != "attested":
        return lossy(
            f"the pinned kernel rejected the biconditional probe "
            f"(status={verdict.status}):\n{verdict.native_output or ''}"
        )

    return base.model_copy(
        update={
            "soundness_discipline": "kernel-checked",
            "residuals": Residuals(),
            "notes": (
                "BEq statement-equivalence probe: the pinned Lean kernel "
                f"accepted (statement) ↔ (sequent) by omega ({TARGET_KIND})"
            ),
        }
    )
