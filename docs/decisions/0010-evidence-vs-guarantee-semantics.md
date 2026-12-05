# ADR 0010: evidence-vs-guarantee semantics for ledger classes (paper alignment)

- Status: accepted
- Date: 2026-09-13
- Deciders: UVIL maintainers
- Amends: the prose of ADR 0006 (guarantee-class semantics); no schema or
  ledger change
- Superseded in part by: ADR 0011 (G3/G4 emission), ADR 0012 (kernel-checked certificates)

## Context

The workshop paper's Limitations section described G1 run records as "run
records, not guarantees", while Table 1 of the same paper and ADR 0006
describe G1 as "tool verdict **or** kernel attestation" with the tool-verdict
arm first-class. Read side by side, the paper contradicts itself about whether
a G1 entry recorded by a solver, a bounded model checker, or an opaque vendor
tool constitutes a guarantee.

The distinction is deliberate in the code:
`ledger/journal.py` (`GUARANTEE_CLASSES`, G0--G4) records model-checking
runs as G1 (e.g. the ESBMC G1 of ADR 0004, which carries no kernel hash
because no kernel participates), and ADR 0006 documents that semantics. The
`guarantee_class` field name is inside the frozen artifact schemas
(ADR 0001's byte-identity guard), so renaming the field is not an option.

## Decision

1. **G0--G4 are *evidence classes*.** An entry records the evidence a
   verification run produced; it does not by itself constitute a guarantee.
   - **G0** — unverified (imported/opaque/unknown provenance).
   - **G1** — recorded tool evidence: a solver or model-checker verdict
     (run record) or a kernel attestation. The tool-verdict arm (solver
     verdicts, ESBMC run records of ADR 0004, opaque vendor records) is
     recorded evidence with **backend-specific trust semantics**, not a
     guarantee.
   - **G2** — the kernel-attestation arm of G1 plus kernel-checked
     statement-equivalence evidence (the BEq check of
     `adapters/lean/beq.py`: a Lean kernel-checked biconditional between the
     obligation statement and its sequent encoding, discharged by `omega`
     on the LIA slice).
   - **G3/G4** — defined in ADR 0006; subsequently implemented and emitted by
     `check/guarantees.py` (ADR 0011) and made kernel-verifiable via
     `Certificates.lean` (ADR 0012).
   - Only kernel-attested evidence (the kernel-attestation arm of G1, and
     G2) constitutes a deductive guarantee. Evidence classes with no kernel
     never upgrade into guarantees — this is the no-upgrade property the
     paper's soundness discipline (R1) states.
2. **Paper alignment, not code change.** The paper (Table 1, rule R1, the I5
   paragraph) was reworded to state the evidence/guarantee distinction
   explicitly. The `guarantee_class` field name is retained: the schema
   freeze (ADR 0001) forbids schema changes, and the semantics recorded here
   are a clarification of ADR 0006's prose, not a ledger-semantics break.
3. **Ledger integrity note.** The ledger itself is hash-chained and
   tamper-evident (`prev_hash`/`entry_hash` with a `verify()` that recomputes
   the chain); the evidence/guarantee distinction concerns what an entry
   *vouches for*, not whether the record can be trusted as an accurate
   record.

## Consequences

- The paper's Table 1, R1, and I5 paragraphs now agree with the Limitations
  section and with ADR 0006/0004: solver verdicts, model-checking run
  records, and opaque vendor records are recorded evidence with
  backend-specific trust semantics.
- No code, schema, ledger, or `EXPERIMENTS.md` change; the schema freeze
  (ADR 0001) is unaffected.
- Any future change that makes all G1 entries kernel-attested remains a
  ledger-semantics break requiring a new ADR plus a migration note, per
  ADR 0006.
