"""HOL BEq statement-equivalence probe (R4): the Isabelle analogue of
`adapters/lean/beq.py` (ADR 0012 §6 - groundwork for the Isabelle chain).

Proves `(statement) ==> (sequent-encoding)` AND the reverse direction by
the pinned Isabelle2025 kernel - two kernel-checked implications on the
LIA slice where HOL and the shared theory provably agree (statement-level
equivalence, NOT proof translation). The interface accepts ANY statement
text: the generated HOL twins pass by construction (the plumbing probe),
hand-written / LLM-translated statements get the identical guard later.

Outcome mapping (fail loud, never silently upgrade):
- both directions kernel-accepted -> I9 `Translation` with
  `soundness_discipline="kernel-checked"` (target kind
  `isabelle-hol-statement`);
- a rejected direction, a failed build, or an unsupported term -> `lossy`
  with the divergent statement + reason in `residuals.dropped_fragments`.

G3 wiring is NOT part of this probe (ADR 0012 §6): the G3 rule is
unchanged; integrating the HOL chain into the classifier is the named
follow-up.

Discovery-pinned tactic choice: the direction probes are stated as
meta-quantified implications (`!!b. P ==> Q`, binders hoisted - the HOL
mirror of the Lean probe's hoisting, where parenthesized quantified bodies
are invisible to the decision procedures); `arith` first, `auto` as the
fallback (bool/ite statements).
"""

from __future__ import annotations

import hashlib
import re

from ...artifacts import Obligation, Translation, artifact_id, sha256_hex
from ...artifacts.translation import Residuals
from .backend import IsabelleBackend, IsabelleNotInstalled
from .encode import TARGET_KIND, UnsupportedTermError, hol_statement

BEQ_TARGET_KIND = "isabelle-hol-statement"

_META_BINDER = re.compile(r"^\\<And>\s*([A-Za-z_][A-Za-z0-9_']*)::(\w+)\.\s*", re.DOTALL)
_FORBIDDEN_HOL_TOKENS = re.compile(r"\b(?:sorry|oops|axiomatization|theorem|lemma|definition)\b")


def beq_theorem_name(goal: Obligation, statement: str) -> str:
    """Stable probe name over (obligation, statement)."""
    payload = artifact_id(goal).encode("utf-8") + statement.encode("utf-8")
    return "uvil_hol_beq_" + hashlib.sha256(payload).hexdigest()[:12]


def _strip_meta_binders(text: str) -> tuple[dict[str, str], str]:
    """Peel leading `\\<And>x::int.` binders; returns ({name: sort}, body)."""
    binders: dict[str, str] = {}
    rest = text.strip()
    while (match := _META_BINDER.match(rest)) is not None:
        name, sort = match.group(1), match.group(2)
        binders[name] = sort
        rest = rest[match.end() :].strip()
    return binders, rest


def _probe_theory(name: str, statement: str, sequent: str, tactic: str) -> str | None:
    """The two direction theorems with binders hoisted into the meta-context
    (`!!b. S ==> T` and `!!b. T ==> S`); both live in ONE theory file so a
    single batched build decides the probe. Returns None on conflicting binder
    sorts or forbidden tokens (fail loud as lossy, S4)."""
    if _FORBIDDEN_HOL_TOKENS.search(statement) or '"' in statement:
        return None
    stmt_binders, stmt_body = _strip_meta_binders(statement)
    seq_binders, seq_body = _strip_meta_binders(sequent)
    for var_name, var_sort in stmt_binders.items():
        if var_name in seq_binders and seq_binders[var_name] != var_sort:
            return None
    if stmt_binders and seq_binders and set(stmt_binders) != set(seq_binders):
        return None
    merged = {**seq_binders, **stmt_binders}
    prefix = "".join(f"!!{b}::{s}. " for b, s in merged.items())
    fwd = f'theorem {name}_fwd: "{prefix}({stmt_body}) \\<Longrightarrow> ({seq_body})" by {tactic}'
    bwd = f'theorem {name}_bwd: "{prefix}({seq_body}) \\<Longrightarrow> ({stmt_body})" by {tactic}'
    return f"{fwd}\n\n{bwd}"


def statement_equivalence(
    goal: Obligation,
    statement: str,
    backend: IsabelleBackend | None = None,
) -> Translation:
    """Probe whether `statement` is a faithful HOL rendering of `goal`'s
    sequent: both implication directions, kernel-checked. Returns an I9
    `Translation`; never raises for a rejected statement (that is a `lossy`
    outcome, not an error)."""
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
                    "HOL BEq statement-equivalence probe: statement not faithful to the obligation"
                ),
            }
        )

    try:
        sequent, tactic_hint = hol_statement(goal)
    except UnsupportedTermError as e:
        return lossy(f"obligation has no HOL encoding: {e.native_message}")

    name = beq_theorem_name(goal, statement)
    if _probe_theory(name, statement, sequent, "arith") is None:
        return lossy("candidate statement rejected by HOL BEq binder/syntax guard")
    if backend is None:
        try:
            backend = IsabelleBackend()
        except IsabelleNotInstalled as e:
            return lossy(f"probe could not run (backend unavailable): {e}")

    # tactic discipline: `arith` first; a bool/ite statement (hol_statement's
    # tactic hint) retries with `auto` - both kernel-checked builds
    tactics = ("arith", "auto") if "auto" in tactic_hint else ("arith",)
    for tactic in tactics:
        probe = _probe_theory(name, statement, sequent, tactic)
        assert probe is not None
        (verdict,) = backend.check_batch([probe])
        if verdict.status == "attested":
            break
    else:
        return lossy(
            f"the pinned kernel rejected the equivalence probe "
            f"(status={verdict.status}):\n{verdict.native_output or ''}"
        )

    return base.model_copy(
        update={
            "soundness_discipline": "kernel-checked",
            "residuals": Residuals(),
            "notes": (
                "HOL BEq statement-equivalence probe: both implication "
                f"directions accepted by the pinned Isabelle kernel ({TARGET_KIND})"
            ),
        }
    )
