/-
UVIL.Certificates - kernel-checked G3/G4 guarantee certificates (ADR 0012).

The compute/verify split (ADR 0012): the Python classifier
(`check/guarantees.py`) PRODUCES a structured certificate - the five G3
conditions of ADR 0011 as data, per obligation, plus the claimed class and
the G4 claim - and the pinned Lean kernel VERIFIES it: `verifyCertificate`
recomputes the earned class from the condition data and rejects any claim
above it (the no-upgrade invariant, kernel-checked).

Design constraints:
- dependency-free (no imports beyond the Lean prelude), same style as
  `UVIL.Core`: the module is small so the kernel check stays cheap;
- the certificate carries BOOLEANS AND STRINGS ONLY (decidable equality),
  so `decide` can close `verifyCertificate c = true` with no tactics;
- fail-loud: a Python classification the kernel rejects compiles to an
  error - it is never recorded as evidence.

Scope: the verifier checks the RULE (class derivation + the G4 bar) over
the condition data. The DATA's faithfulness to the ledger is the Python
classifier's job (its ledger walk is pinned by `tests/test_guarantees.py`);
kernel-checking the walk itself would mean re-implementing the CAS in Lean
- recorded as future work in ADR 0012, not pretended here.
-/

namespace Uvil

/-- Per-obligation certificate: the G3 conditions of ADR 0011 as data,
plus the class the Python classifier CLAIMS. -/
structure ObligationCert where
  ref : String
  /-- The class the producer claims (one of "G0".."G3"). -/
  claimedClass : String
  /-- any recorded evidence exists (verdict, proof, or I9) -/
  hasEvidence : Bool
  /-- condition 1: kernel-attested Lean proof exists -/
  leanAttested : Bool
  /-- condition 1: the BEq I9 is kernel-checked -/
  beqKernelChecked : Bool
  /-- condition 2: the SMT-arm verdict is `discharged` -/
  smtDischarged : Bool
  /-- SMT-arm verdict is `refuted` -/
  smtRefuted : Bool
  /-- an I6 counterexample witness is recorded -/
  hasWitness : Bool
  /-- condition 2: the roundtrip I9 is `roundtrip-validated` -/
  roundtripValidated : Bool
  /-- condition 3: every I9 discipline is chain-clean -/
  chainClean : Bool
  /-- condition 4: live D1 evidence (hash equality over current Core.lean) -/
  d1Live : Bool
  /-- condition 5: no discharged/refuted SMT contradiction -/
  consistent : Bool
  /-- constructive scope membership (the G4 guard admits it) -/
  inScope : Bool

/-- The class the G3 rule (ADR 0011) EARNS from the condition data.
A chain-integrity failure (condition 3) or a consistency failure
(condition 5, the discharged/refuted contradiction) caps at G1. -/
def expectedClass (o : ObligationCert) : String :=
  if !o.hasEvidence then "G0"
  else if !o.chainClean || !o.consistent then "G1"
  else if o.leanAttested && o.beqKernelChecked then
    if o.smtDischarged && o.roundtripValidated && o.d1Live then
      "G3"
    else "G2"
  else "G1"

/-- One obligation is certified iff the claimed class equals the earned
one (R1: nothing above the earned class is ever claimed). -/
def obligationOk (o : ObligationCert) : Bool :=
  expectedClass o == o.claimedClass

/-- The run-level certificate: per-obligation data + the G4 claim. -/
structure Cert where
  obligations : List ObligationCert
  /-- The producer claims a G4 over the constructive scope. -/
  g4Claimed : Bool
  /-- The G4 bar (ADR 0011): every in-scope obligation decided, every
  discharged in-scope obligation at G3, every refuted one witnessed -
  precomputed by the producer, verified here against the per-obligation
  data below. -/
  g4BarMet : Bool

/-- The G4 bar recomputed from the certificate's own per-obligation data:
the claim is only consistent when the scope is nonempty and every in-scope
obligation is consistent and either (discharged at G3) or (refuted with an
I6 counterexample witness) - matching ADR 0011 exactly. -/
def g4BarConsistent (c : Cert) : Bool :=
  let inScope := c.obligations.filter (fun o => o.inScope)
  !c.g4Claimed || (
    !inScope.isEmpty &&
    inScope.all (fun o =>
      o.consistent && (
        (o.smtDischarged && o.claimedClass == "G3") ||
        (o.smtRefuted && o.hasWitness && !o.smtDischarged)
      )
    )
  )

/-- **The certificate verifier**: every obligation's claim matches the
earned class, and the G4 claim is consistent with the per-obligation data.
A `true` here is kernel-checked (`decide`-provable at the call site). -/
def verifyCertificate (c : Cert) : Bool :=
  c.obligations.all obligationOk && g4BarConsistent c

end Uvil
