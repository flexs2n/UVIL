# ADR 0011: G3/G4 emission semantics (per-obligation chain, run-level fragment completeness)

- Status: accepted
- Date: 2026-09-13
- Deciders: UVIL maintainers
- Supersedes: ADR 0006's scheduling decision for G3/G4 ("defined and accepted
  by the API but not yet produced by any code path; scheduled M5+/P5")
- Amends: draft §4.5 (G-table rows G3/G4); no schema or ledger-format change

## Context

ADR 0006 scheduled G3/G4 emission as M5+ work and recorded that their
presence in `GUARANTEE_CLASSES` was forward-compatible, not an implementation
gap to close early. Since then the evidence chain the classes require has
been built and pinned by tests: G2 emission (`check/lean.py::record_lean`,
kernel-checked BEq I9s), the D2 round-trip service
(`adapters/smt/roundtrip.py`), and the D1 verified-translator evidence
(`check/translator.py`, kernel-checked I9 over `lean/UVIL/Core.lean`). What
was missing was the classification layer that decides, from recorded
evidence alone, when an obligation's full chain is sound (G3) and when a
corpus is completely decided inside an honestly-narrowed scope (G4).

Constraints that shape the decision:

- **Schema freeze (ADR 0001).** The nine artifact schemas are byte-frozen;
  classification must live in existing slots only: ledger entries (refs +
  `Attestation.detail`), `Run.config` (free dict), and plain in-memory
  dataclasses.
- **Evidence-vs-guarantee semantics (ADR 0010).** G0–G4 are evidence
  classes; only kernel-attested evidence is a deductive guarantee. G3's
  terminal evidence is kernel-attested (G2), so G3/G4 remain
  guarantee-class claims anchored in kernel attestations.
- **Fail-loud house style (R1/R3).** Withholding is a *result* reported with
  reasons, never a silent downgrade; a cap at G1 records the reason.

## Decision

1. **G3 is a per-obligation ledger entry.** An obligation `O` reaches G3 iff
   all five conditions hold; any failure downgrades with the reason recorded:
   1. *G2 base*: a Lean I5 proof for `O` kernel-attested by the pinned
      toolchain, and a BEq I9 for `O` with
      `soundness_discipline="kernel-checked"`;
   2. *SMT boundary*: the SMT arm's verdict for `O` is `discharged`, and
      `O`'s roundtrip I9 has discipline `roundtrip-validated` (lossless z3
      parse-back);
   3. *Chain integrity*: every I9 recorded for `O` has discipline in
      {`kernel-checked`, `roundtrip-validated`} — any
      `lossy`/`unverified`/`shadow-validated` I9 caps `O` at G1;
   4. *D1 evidence live*: the ledger carries the D1 kernel-checked I9 and its
      recorded `kernel_hash` equals `translator_kernel_hash` over the current
      `Core.lean` bytes, recomputed at classification time (drift detection
      without recompilation);
   5. *Consistency*: `O`'s SMT verdicts and Lean attestation agree — a
      discharged-and-refuted contradiction across runs caps `O` at G1 (the
      no-upgrade invariant of X1, applied at classification).
2. **G4 is a single run-level ledger entry over a constructive scope.** The
   scope `S` is *constructive fragment membership*, decidable by pure code:
   `to_lean_theorem(O)` succeeds (Lean/omega guard), `encode_assertions(O)`
   succeeds (no `OpaqueTermError`), and the roundtrip I9 is
   `roundtrip-validated` (BEq is required for *discharged* in-scope obligations
   via G3, not as a pre-filter that would hide refuted/open obligations from
   `S`). The guard is recorded, not argued — this is the "completeness blind
   spot explicitly narrowed" made mechanical. One G4 entry is emitted over the
   classified corpus iff:
   - every `O ∈ S` is decided (SMT verdict ∈ {`discharged`, `refuted`}
     within the corpus budgets — zero open/timeout/unknown in scope);
   - every *discharged* `O ∈ S` reached G3 (chain integrity over the slice);
   - every *refuted* `O ∈ S` carries an I6 witness (boundary roundtrip
     validation is already a scope condition).
   If any condition fails: **no G4**, with the blocker list reported; with
   `uvil guarantees --emit` this exits 1 (the X3 target-enforcement
   precedent). Withholding is a result, not an error.
3. **The classifier is offline and deterministic**
   (`check/guarantees.py::classify_state`): it re-derives everything from
   the CAS + ledger + pure encoder guards; no solver or kernel is invoked.
   The only kernel contact is an optional live D1 recompile, behind the
   `slow` test marker; the default path compares hashes only.
4. **Recording.** `record_chain` appends one G3 entry per classified
   obligation (refs: obligation + proof + evidence I9s; attestation
   `tool="lean4"`, `kernel_hash` combined per-obligation hashes, same
   discipline as `record_lean`) and, when earned, the single G4 entry (refs:
   the classified run artifacts; detail: the machine-checkable summary —
   counts per class, |S|, decided, blind-spot complement). No class above
   the earned one is ever appended (R1); recording is idempotent (entries
   are keyed by class + refs, mirroring `Ledger.diff`).
5. **Scope honesty.** G4 is **fragment-conditional completeness** (the
   constructive LIA guard + corpus budgets), not unconditional
   completeness. The Isabelle chain is excluded: there is no HOL BEq
   analogue yet (the G4 chain is Lean+SMT only); closing it is named future
   work, as is the Alethe/LFSC G1 upgrade path.
6. **CLI.** `uvil check-lean --beq` (unlocks G2 from the CLI),
   `uvil record-translator` (records the D1 evidence G3 gating requires),
   and `uvil guarantees` (classify / `--emit`; optional `--scope-manifest`
   restricting the G4 scope to a curated whitelist). `ledger append` stays
   untouched — manual entries remain possible and `verify()` remains the
   guard.

## Consequences

- G3/G4 are now produced by code paths, on the record: experiments X10
  (chain integrity over the boogie corpus) and X11 (fragment completeness
  over the curated LIA slice) measure them with CLI-enforced targets
  (EXPERIMENTS.md §12/§13).
- No artifact-type or schema change (ADR 0001 freeze unaffected): the
  classification dataclasses do not subclass `Artifact`; summaries live in
  `Attestation.detail` and `Run.config`.
- ADR 0006's G3/G4 scheduling paragraph is superseded; its G0–G2 semantics
  and the rest of ADR 0006 stand. ADR 0010's evidence/guarantee framing is
  preserved and carried into all new prose.
- Per-obligation G3 entries scale with the corpus (one entry per obligation);
  `verify()`/`diff()` handle this by design.
- Generated M3 statements pass BEq by construction, so G3/G4 over generated
  corpora validate the plumbing and chain accounting; the probe's real
  target (hand-written/LLM statements) is future work and is stated as such
  wherever the numbers are used.
