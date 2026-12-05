# ADR 0012: kernel-checked guarantee certificates (compute/verify split) and the fragment-extension scope rule

- Status: accepted
- Date: 2026-09-14
- Deciders: UVIL maintainers
- Extends: ADR 0011 (the G3/G4 rules the certificates certify), ADR 0010
  (evidence-vs-guarantee framing)
- Amends: draft §4.5 G-table note (the G3/G4 rows are now kernel-verifiable,
  not only classifier-derived)
- Unchanged: ADR 0001 schema freeze (certificates are state files +
  `Attestation` payloads, never artifact types); ADR 0002 pinning

## Context

The X10/X11 record classifies guarantee chains with
`check/guarantees.py::classify_state` — an offline, deterministic,
ledger-derived classifier. Review weakness #4 is the honest TCB question:
the classifier is unverified Python; a bug in it could CLAIM G3/G4 the
evidence does not earn, and nothing independent would notice.

## Decision

1. **Compute/verify split.** The Python classifier PRODUCES a structured
   certificate (`check/certificates.py::emit_certificate`): the five ADR
   0011 G3 conditions as booleans per obligation (`has_evidence`,
   `lean_attested`, `beq_kernel_checked`, `smt_discharged`,
   `roundtrip_validated`, `chain_clean`, `d1_live`, `consistent`,
   `in_scope`) plus the claimed class and the G4 claim. The pinned Lean
   kernel VERIFIES: `lean/UVIL/Certificates.lean` derives the EARNED class
   from the condition data (`expectedClass`) and rejects any claim above
   it (`verifyCertificate`, `decide`-closed at the call site) — the
   no-upgrade invariant (R1), kernel-checked.
2. **Evidence path.** `uvil guarantees --certify` classifies, emits,
   kernel-checks (target kind `lean4-guarantee-checker`), and records the
   acceptance as a G1 ledger entry committing to
   `sha256(verifier+cert source bytes + toolchain id)` — the D1 hash
   discipline (`check/translator.py` precedent), offline-replayable by
   compiling the committed module + the recorded cert instance. Skip-if-
   absent without elan (exit 0); a kernel REJECTION is a hard error — a
   rejected classification is never recorded (fail loud, R3).
3. **Mirror parity.** `certificate_ok` is the Python mirror of
   `verifyCertificate`; it exists for no-elan shape tests and fast
   negatives. The mirror must agree with the kernel (pinned by
   `tests/test_certificates.py` on both the accept and reject sides); the
   kernel is the verifier of record.
4. **No artifact-schema change.** Certificates serialize to state files
   (`guarantees-cert.json` beside the ledger, the
   `guarantees-summary.json` precedent) and to
   `Attestation.detail`/`kernel_hash` payloads only.
5. **Fragment-extension scope rule (C3).** The constructive fragment may
   grow ONLY by constructs that are (a) decidable (bounded quantifiers
   over Int ranges qualify: omega-compatible, z3-decidable), (b) accepted
   by BOTH encoders (Lean/omega + SMT-LIB2) — a construct accepted by one
   encoder alone is a boundary asymmetry (measured, never upgraded), and
   (c) fail-loud beyond its bounds — unbounded quantifiers stay
   `UnsupportedTermError`/`OpaqueTermError`. Upgrades of the downgrade
   rates are earned by the pinned tools on the new shapes, never asserted.
6. **HOL BEq groundwork (C2).** The Isabelle-chain gap (ADR 0011 §5) is
   narrowed by the statement-equivalence probe
   (`adapters/isabelle/beq.py`): statement-level, kernel-decided,
   `kernel-checked` discipline on its own target kind. The G3 rule is
   UNCHANGED — wiring the HOL chain into G3 is the named follow-up.
7. **Ledger truncation anchor (from X15c).** Deleting the LAST entries of
   a journal leaves a valid shorter chain: `Ledger.verify()` accepts an
   optional `expected_head` (an external anchor — CI or a replay run
   records the pristine head); `uvil ledger verify --expect-head` exposes
   it. Journal format unchanged (ADR 0001).

## Consequences

- The classification TCB is now split: Python owns the ledger walk
  (deterministic, pinned by `tests/test_guarantees.py`); the kernel owns
  the RULE (class derivation + no-upgrade). Neither alone can claim a
  class the evidence does not earn without a recorded, detectable
  discrepancy.
- X18 (EXPERIMENTS.md §22) reproduces the X10 and X11 classifications as
  kernel-accepted certificates (284/284 and 183/188-slice).
- `decide` needs a raised `maxRecDepth` for large corpora (the elaborator
  setting is recorded in the rendered check; the proof term stays
  kernel-decided, not trusted).
- Kernel-checking the LEDGER WALK itself (re-implementing the CAS in
  Lean) is recorded as future work, not pretended by the certificate.
