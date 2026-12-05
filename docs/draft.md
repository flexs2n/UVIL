# The Universal Verification Interchange Layer (UVIL)
## Toward the "LLVM of Formal Methods" for AI-Driven Verified Software

| Field | Value |
|---|---|
| Document type | Technical design specification |
| Version | 0.1 — design specification |
| Date | 2026-09-01 |
| Context | Neutral verification artifact format and open-source reference implementation (`uvil`) |
| Authors | Balaji Anandganesh (`flexs2n`) |
| Status | Specification — claims marked `[A]` (verified abstract-level), `[T]` (full-text to be verified), `[N]` (news/blog-level), `[C]` (classical literature, well-established) |

---

## Table of Contents

1. [Abstract](#1-abstract)
2. [Motivation and Problem Statement](#2-motivation-and-problem-statement)
3. [Evidence Base (corrected and scoped)](#3-evidence-base)
4. [Related Work and Precedents](#4-related-work-and-precedents)
5. [Design Specification](#5-design-specification-uvil-v0)
   - 5.1 Design principles
   - 5.2 The UVIR artifact model
   - 5.3 Artifact schemas
   - 5.4 Translation and soundness architecture
   - 5.5 Provenance and the guarantee ledger
   - 5.6 Incremental checking interface
6. [Work Plan: Phased Steps](#6-work-plan-18-months-phased)
7. [Evaluation Plan and Risks](#7-evaluation-plan-and-risks)
8. [Position Relative to the Five Missing Technologies](#8-position-relative-to-the-five-missing-technologies)
9. [Open Design Questions](#9-open-design-questions-to-be-resolved-during-p0p1)
10. [Bibliography (annotated)](#10-bibliography-annotated-verification-status-marked)

---

## 1. Abstract

Formal verification is undergoing an industrial turn driven by LLM agents that propose specifications, code, and proofs, and that lean on proof assistants, SMT solvers, and model checkers to refute, repair, or certify them. But the symbolic backends of this emerging stack — Lean 4, Rocq, Isabelle/HOL, Dafny/Boogie, Verus, ESBMC, TLA+/TLC, SAT/SMT solvers — are closed islands: each has its own artifact formats, proof representations, counterexample modalities, and feedback channels. Every agent pipeline in the 2025–2026 literature is a bespoke vertical weld to exactly one backend, and the first systematic cross-prover benchmark measures ecosystem-tier proof translation at **5.2% pass@1** [A: ITPEval].

This document specifies **UVIL** (Universal Verification Interchange Layer): a neutral intermediate representation and adapter architecture for the nine artifact classes of software verification — intents, specifications, programs, verification conditions / proof obligations, proof terms and certificates, counterexamples, failure diagnostics, verification runs, and translations — together with a soundness discipline (translation-carrying artifacts), a provenance ledger (guarantee-level metadata), and an incremental checking protocol designed for agentic workloads. We position UVIL not as a new verifier but as the *missing infrastructure layer* below existing verifiers, in the role LLVM plays for compilers: not a better backend, but the substrate that makes backend-pluralistic systems expressible at all.

We give: (i) a precise statement of the gap with an audited evidence base; (ii) a technical specification of the artifact model and translation soundness architecture; (iii) an 18-month phased work plan from a two-tool pilot to a community standard; (iv) an evaluation plan anchored in existing benchmarks (ITPEval, SV-COMP, VeriContest artifacts); and (v) an annotated bibliography whose entries are marked by verification status, to keep the evidentiary record honest.

---

## 2. Motivation and Problem Statement

### 2.1 The state of practice: vertical integrations

Every system surveyed in the 2025–2026 literature is welded to exactly one verification backend:

| System | Backend | Artifact coupling |
|---|---|---|
| RagVerus, ExVerus, VeruSyn, KVerus, VeruSAGE, AutoVerus | Verus (Z3) | Verus proof syntax; Verus toolchain diagnostics |
| ReCent-Prover, CausalSmith, MathForm, MechGeo, Pistis | Lean 4 / Rocq (one each) | Native proof terms and tactic scripts |
| IsabeLLM | Isabelle | Isar proofs |
| ConVer, ESBMC-LF | ESBMC/BMC | ACSL/C front-ends |
| Forge | Dafny + FDR4 + Isabelle | Hand-built, pipeline-specific glue (three adapters written for one paper) |
| IsabeLLM, Mizzle, LeanGuard | one prover each | native obligations |

No artifact produced by any of these pipelines — not a spec, not a failed obligation, not a counterexample, not a certificate — is reusable by another system's agent without a bespoke adapter.

### 2.2 The direct measurement: portability collapses at the ecosystem tier

ITPEval (arXiv:2607.19407) [A], the first benchmark for automated formal proof translation across four major ITPs (Lean 4, Rocq, Isabelle, HOL Light):

- 1,560 source files, 6,848 theorems; 12 directed translation pairs.
- Proof translation: **29.7% pass@1 for controlled (axiomatized) theorems vs. 5.2% for ecosystem-tier** (real-library) theorems — library/API/style mismatch dominates.
- Statement translation peaks at 29.1% pass@1 across five frontier LLMs.
- Native type-checking *overestimates* semantic fidelity: only 54.0% of verified source-to-Lean miniF2F statement translations pass a deterministic BEq equivalence check.
- The authors' framing: "the ecosystem is fragmented: proofs remain siloed across incompatible systems, limiting both training data for learning-based provers and the portability of verified results." **(This quote is ITPEval's, and is the primary empirical source for the siloing claim. It should not be attributed to the ESBMC survey, whose fragmentation story is internal — unifying nine language front-ends onto ESBMC's own GOTO/SSA representation — and says nothing about cross-ITP interchange; see §3.3 for the correct use of the ESBMC citation.)**

### 2.3 What a substrate would change

Today, an agent that must orchestrate deductive verification (Verus/Dafny), model checking (TLC, ESBMC), and theorem proving (Lean) writes a custom adapter per tool pair. With a neutral IR, the adapter count drops from O(n²) bespoke pairs to O(n) adapters to a common core — the classic argument that motivated LLVM (Lattner & Adve, 2004) [C], and that Why3 demonstrated within deductive verification (one VCGen, ~20 provers) [C].

**Non-goal (explicit).** UVIL is *not* a universal logic and does not promise semantic completeness across logics. It standardizes the *shape, transport, provenance, and soundness discipline* of artifacts, and routes proofs to the right backend for certification. Where full semantic translation is infeasible (e.g., dependent-type proof terms ↔ HOL), UVIL preserves the artifact with explicit fidelity metadata rather than pretending lossless translation.

### 2.4 Design thesis

> **An interchange layer for verification must standardize nine artifact classes and one soundness discipline, not one logic.** The artifacts: (1) intents, (2) specifications, (3) programs, (4) obligations, (5) proofs/certificates, (6) counterexamples, (7) failure diagnostics, (8) verification runs, (9) translations. The discipline: *no translation is trusted unless it carries a machine-checked soundness certificate in the target system, or is sandboxed as a heuristic with that fact recorded in provenance.*

---

## 3. Evidence Base

Each claim below lists its evidentiary source and verification status. This section exists because an earlier draft misattributed a claim; the correction is preserved here deliberately.

| # | Claim | Primary evidence | Status |
|---|---|---|---|
| E1 | Cross-ITP proof/statement translation is near-nonexistent at ecosystem tier (5.2% vs 29.7%) | ITPEval abstract, arXiv:2607.19407 [A] | Abstract verified; full text pending |
| E2 | "Proofs remain siloed across incompatible systems" | ITPEval abstract [A] — **not** ESBMC | Corrected attribution |
| E3 | Every surveyed 2025–26 agent system is single-backend | Abstracts of RagVerus (2509.25197), ExVerus (2603.25810), KVerus (2605.03822), ReCent-Prover (2604.19558), IsabeLLM (2601.07654), Mizzle (2607.11611), LeanGuard (2607.03963) [A] | Abstract-level pattern; body texts to be spot-checked |
| E4 | Hand-built multi-verifier glue exists but is pipeline-specific | Forge abstract, arXiv:2606.22413 [A] | Abstract verified |
| E5 | An internal IR unification within one model checker is feasible and productive (9 language front-ends → GOTO/SSA core, 17-year evolution, 43 SV-COMP/Test-Comp awards) | ESBMC survey abstract, arXiv:2605.26169 [A] | Legitimately citable **only** for intra-tool IR success and for ESBMC's own open-challenges agenda (scalability, neurosymbolic verification, counterexample intelligibility, cross-language verification in the front-end sense) — **not** for cross-ITP interchange |
| E6 | Industrial actor already building a (partial, vendor-leaning) lowering layer | AWS **Strata** (Lean-based dialect-IR platform with SMT dispatch; pre-stable): primary repo `strata-org/Strata` [R] (upgraded from StartupHub.ai [N]) | Primary repo verified |
| E7 | Proof-checking cost shapes agent search architecture | Reward-Oracle MCTS abstract (kernel-level auditing, sample efficiency), arXiv:2608.28639 [A] | Abstract verified (2608.28643 dropped) |
| E8 | Semantic equivalence of translated statements is not implied by type-checking | ITPEval BEq result: 54.0% of verified miniF2F statement translations are equivalent [A] | Abstract verified |

**Weakest link, stated openly:** E1 (translation collapse) currently rests on a single benchmark. One of this project's deliverables (P1) is an independent replication.

---

## 4. Related Work and Precedents

### 4.1 Precedents that prove pieces of the pattern (intra-tool or intra-family)

- **Why3** (Bobot, Filliâtre, Marché, Paskevich, 2011) [C]: one intermediate language + VCGen; ~20 provers (Alt-Ergo, CVC, Z3, …) behind one VC interface. The closest ancestor. Scope: deductive verification of annotated programs only; no proof terms, no ITP portability, no counterexample standard beyond per-solver output.
- **Boogie** (Barnett, Chang, DeLine, Jacobs, Leino, 2005/06) [C]: intermediate verification language; Dafny and Verus both lower to Boogie-ish pipelines before Z3. Proves VCG sharing works; single paradigm (contract-based).
- **OpenTheory** (Hurd, 2011) [C]: package format + HOL proof article interchange across HOL4/HOL Light/Isabelle/HOL Proof. Proves cross-ITP proof *porting* is feasible — within one logic family (HOL).
- **Dedukti / λΠ-calculus modulo** (Cousineau & Dowek; Burel et al.; Logipedia) [C]: logical-framework-level interoperability across proof systems with different logics. The strongest theoretical precedent; not connected to program-verification artifacts (specs, VCs, counterexamples) or to agentic workloads.
- **SMT-LIB** (Barrett et al.) [C]: de-facto standard problem language for SMT. **SAT proof logging: DRAT/LRAT + independent checkers** (Wetzler, Heule, Hunt; industrial adoption in SAT competitions) [C]. **SMT certificates: Alethe, LFSC** (SMT-LIB proof formats; CVC family) [C]. Lesson: *problem/certificate standardization happened for solvers, but nothing analogous exists at the level of program-verification artifacts and ITP proofs.*
- **Viper / Viper-to-Boogie** [C], **Creusot / Aeneas** (Rust → functional models into Coq/F*) [C]: paradigm-specific lowering layers. Evidence that lowering layers are buildable; none are backend-plural.

### 4.2 Recent LLM-era systems (the demand side)

VeruSAGE, KVerus (ASE 2026), RagVerus (LMPL 2025), ExVerus, VeruSyn (6.9M verified Rust programs), WybeCoder (Lean VC generation + SMT + interactive proofs), Mizzle (Rocq/Iris certified bug reports), LeanGuard (Lean 4 memory-safety obligations), Forge (MDE pipeline: Dafny + FDR4 + Isabelle), FLARE (Lean-verified MILP reformulations) [A — all abstract-verified this session]. Every one is a single-backend or bespoke-multi-backend integration; none ships an interchange artifact a third-party agent could consume.

### 4.3 The ESBMC survey — correct scope of citation

The ESBMC survey (arXiv:2605.26169) documents 17+ years of unifying **nine language front-ends onto one internal GOTO/SSA representation** inside a single model-checking tool, and lists "cross-language verification" and "counterexample intelligibility" among its open challenges [A, abstract]. Correct uses: (1) existence proof that IR-centric unification delivers industrial value *within one verifier*; (2) evidence that agentic coupling of a verification kernel is industrially deployed (NVIDIA-OpenSMA); (3) counterexample-intelligibility as a named open challenge (supports the failure-diagnostic artifact class). **Incorrect use:** as independent corroboration of cross-ITP/cross-verifier siloing. Its fragmentation story is intra-tool, different in kind.

### 4.4 Nearest prior attempt

AWS **Strata** [N]: lets a language define a dialect lowered to a "Strata core in Lean," dispatching to Lean proofs, SMT solvers, or model checkers. This is a *unification toward one trusted core*, not neutral peer-to-peer interchange; it is vendor-scoped, pre-publication, and (per available reporting) does not address proof-term portability between ITPs or standardized counterexample exchange. UVIL treats Strata as a would-be frontend/backend and as evidence the industry feels the gap.

---

## 5. Design Specification (UVIL v0)

### 5.1 Design principles

- **P1 — Untrusted-by-default translation.** Translators are ordinary code. An artifact crossing a boundary must be (a) re-checked by the *destination* system's kernel whenever a checker exists there (proofs, obligations), and/or (b) validated by semantic shadows (tests/counterexamples/BEq-style equivalence probes) when it cannot. Every artifact records which discipline applied.
- **P2 — Dialect profiles over a monolithic language.** A small core (declarative signature layer) plus named *profiles* (e.g., `uvil.dafny`, `uvil.verus`, `uvil.acsl`, `uvil.tla`) that are losslessly desugared into core. Profiles are versioned; core evolution is slow.
- **P3 — Fail loud on semantic loss.** Any translation that cannot discharge a soundness obligation emits a `lossy` marker with an attached residual obligation — never silently weakens a spec or drops a proof branch.
- **P4 — Provenance is a first-class artifact.** Every artifact carries a signed provenance chain: generator (model/human/tool), verifier, translation history, and guarantee class (see §4.5).
- **P5 — Designed for agentic loops.** Artifacts are content-addressed, incrementally checkable, resumable, and support partial proof states (the "warm backend" ITPEval had to build ad hoc, standardized).
- **P6 — No trusted third logic.** The core carries *structure*, not meaning. Meaning is anchored by per-backend kernel checkers (Lean, Coq, Isabelle, SMT checkers) — the TCB remains the existing verified kernels plus small, auditable adapters.

### 5.2 The UVIR artifact model — nine first-class artifact types

```mermaid
flowchart LR
    INT["I1 Intent<br/>(NL requirement + constraints)"] -->|refinement link| SPECS
    SPECS["I2 Specification<br/>(core assertion lang + dialect profile)"] -->|obligates| OBL
    PRG["I3 Program<br/>(lang-tagged AST/IR + semantics model ref)"] -->|generates| OBL
    OBL["I4 Obligation / VC<br/>(sequent over shared theories)"]
    OBL -->|discharged by| PRF
    PRF["I5 Proof / Certificate<br/>(tool term + kernel ref)"]
    OBL -->|refuted by| CE
    CE["I6 Counterexample<br/>(typed witness/model/trace)"]
    OBL -->|diagnosed by| DIAG
    DIAG["I7 Failure Diagnostic<br/>(loc, kind, feedback payload)"]
    RUN["I8 Verification Run<br/>(tool, version, config, stats, verdicts)"]
    TR["I9 Translation<br/>(mapping + soundness certificate)"]
    OBL -.->|translated by| TR
    SPECS -.-> TR
    PRF -.->|ported via| TR
```

**I1 — Intent.** Natural-language requirement(s) + structured metadata (stakeholder constraints, priority, forbidden behaviors). Not formal. Exists so that every formal artifact is *traceable* to an informal source (workshop theme: human-aligned specification). Carries no semantics — but its hash participates in every downstream proof of provenance.

**I2 — Specification.** Typed contract bundle over a **core assertion language**:
- sorts/values: subset of SMT-LIB v2 core theories (Int, Real, Bool, arrays, bitvectors, ADTs) + an escape hatch `Opaque(ty, axiom_id)` for things only the target backend understands;
- program contracts: `requires / ensures / modifies / decreases / invariant / ghost-state models`;
- temporal/liveness obligations: LTL/TLA-style formulas targeting model checkers;
- each assertion tagged with a *semantic model reference* (which program semantics it is phrased over: e.g., a Why3-style memory model, a pure functional model à la Aeneas, a TLA+ state machine).

**I3 — Program.** Pointer to source + a registered **semantics model**: the mapping from source constructs into the shared theories (Why3 memory model, Aeneas functional translation, ESBMC GOTO/SSA, Verus' ghost-state encoding). Semantics models are themselves versioned, citable artifacts — this is the piece that makes "library mismatch" (ITPEval's dominant bottleneck) a first-class, hashable object instead of silent implicit context.

**I4 — Obligation.** The atomic unit of verification: a sequent `Γ ⊢ φ` where `Γ` is a context of assumptions (specs, invariants, lemmas) and `φ` a property, plus: originating program slice, responsible backend profile, status (`open / discharged / refuted / timeout / vacuous`), and cost metadata.

**I5 — Proof / Certificate.** Opaque-by-default payload (`proof_term`) + a `checker` descriptor: `(backend, kernel_version, checker_entrypoint)`. For SAT/SMT-class backends, standard certificates (DRAT/LRAT, Alethe/LFSC) are adopted as payload profiles rather than reinvented. For ITPs, the native proof term *is* the artifact; UVIL stores it with its kernel hash. **UVIL never re-verifies a kernel's work — it ensures every claim points at a kernel that accepted it, and records what that kernel is.**

**I6 — Counterexample.** Standardized witness shapes: `Valuation` (SMT model → shared-theory term), `Trace` (finite execution, program-state per step), `Scenario` (TLA+/TLC-style behavior), `CounterSpec` (a spec-strengthening witness: e.g., an input exhibiting vacuity). Every shape is renderable per-backend *and* renderable to a common JSON form for agent consumption. (Directly serves the "counterexample intelligibility" open challenge named in the ESBMC agenda [A] and the refute-repair loop of ExVerus/KVerus-class systems.)

**I7 — Failure Diagnostic.** Location, kind (`unproved / vacuous / timeout / parse / semantic-mismatch / unknown`), backend-native message (verbatim, for round-tripping), and an *intent-level slot* for LLM-generated explanation marked `unverified`. Agents may consume the slot; downstream tools must never treat it as a guarantee.

**I8 — Verification Run.** Full provenance record of a checking session: tool, version, flags, per-obligation verdicts, resource stats, kernel attestations. Machine-diffable; the unit of incremental re-verification.

**I9 — Translation.** The bridge object: `source_artifact`, `target_artifact`, `mapping` (AST-level correspondence), `soundness_discipline` ∈ { `kernel-checked`, `roundtrip-validated`, `shadow-validated`, `lossy`, `unverified` }, plus residuals (assumptions added, proof fragments dropped). Only `kernel-checked` translations are admissible in "guarantee-carrying" mode (§4.5).

### 5.3 Artifact schemas (informative sketch)

```jsonc
// uvil.obligation@1
{
  "id": "obl:collections vec push invariant 07",
  "spec_ref": "spec:…#requires_capacity",
  "program_ref": "prog:…#push",
  "semantics_model": "model:rustowned.v3@uvil-registry",
  "sequent": {
    "context": ["ctx:vec_len_nonneg", "ctx:cap_gt_len"],
    "goal": "(≥ (- (len v) 1) 0)"
  },
  "theories": ["uvil.core.int", "uvil.core.seq"],
  "target_profile": "verus.1",
  "status": "open",
  "cost_budget": { "solver_ms": 2000, "kernel_ms": 500 }
}
```

```jsonc
// uvil.proof@1
{
  "obligation_ref": "obl:collections vec push invariant 07",
  "backend": { "name": "lean4", "version": "4.x.y", "kernel_hash": "…" },
  "payload": { "format": "lean-proof-term", "location": "s3://…/proof.lean#L12-L80" },
  "checker": { "entry": "uvil-check lean4", "independent": true }
}
```

```jsonc
// uvil.counterexample@1 — Trace shape
{
  "obligation_ref": "…",
  "kind": "trace",
  "states": [ { "vars": {…}, "loc": "src/lib.rs:87" }, … ],
  "shared_render": { "smt_lib_valuation": "…", "human_summary": "…(unverified)" },
  "backend_witness": { "format": "esbmc-trace", "payload": "…" }
}
```

### 5.4 Soundness architecture

```mermaid
flowchart TB
    subgraph TCB["Trusted base (unchanged)"]
        K1["Lean kernel"] --- K2["Rocq kernel"] --- K3["Isabelle/HOL"] --- K4["SMT certificate checkers<br/>(DRAT/LRAT, Alethe, LFSC)"]
    end
    subgraph adapters["Untrusted adapters (each must carry a discipline)"]
        A1["Import adapters"] --- A2["Export adapters"] --- A3["Cross-artifact translators"]
    end
    subgraph discipline["Soundness disciplines per boundary crossing"]
        D1["kernel-checked:<br/>target kernel accepts the translated obligation+proof"]
        D2["roundtrip-validated:<br/>translate, translate back, diff semantics over<br/>shared-theory normal form"]
        D3["test-anchored:<br/>shared test/shadow corpus accepts refusals and<br/>rejects confirmations (SA-Pass analogue)"]
        D4["lossy (recorded):<br/>residual obligations emitted as new I4s"]
    end
    adapters --> TCB
```

Rules:

1. **R1.** An obligation `O` marked `discharged` in UVIL must reference an I5 proof whose kernel attestation is verifiable in the source backend. Cross-backend "portability" of *guarantees* is achieved only by re-verification in the target kernel (via D1) — never by trusting the translator.
2. **R2.** A translated *specification* must preserve strength: every discharged obligation in the target that has no counterpart in the source must be emitted as a `residual` obligation, not dropped. Spec-weakening in translation is a hard error.
3. **R3.** Where no checker exists on the target side (e.g., translating a Lean proof *idea* into Dafny obligations), the boundary is `lossy` and the artifact chain downgrades its guarantee class. This is the honest answer to the cross-logic problem: UVIL standardizes *portability of obligations and evidence*, with losslessness claimed only within model-compatible fragments.
4. **R4.** Vacuity and faithfulness checks travel with the artifact: a spec bundle carries its **shadow set** (counter-hypotheses and test oracles) so that any backend can re-run alignment checks, not just syntactic checks. Type-check ≠ faithful; the artifact format must make that distinction first-class (cf. ITPEval's 54.0% BEq equivalence among type-checked statement translations [T]).

### 5.5 Provenance ledger and guarantee classes

Every verification run appends to a **guarantee ledger** (append-only, content-addressed):

| Class | Meaning | Requirements |
|---|---|---|
| G0 | Unverified | — |
| G1 | Tool verdict (solver verdict or model-checking run record) or kernel attestation | I5 with valid tool attestation; kernel attestation when a kernel participates (no kernel hash for pure model-checking records) |
| G2 | G1 (kernel-attested) + statement-faithfulness evidence | kernel-checked BEq evidence (D3); the shadows-validated variant is deferred |
| G3 | G2 + sound translation chain | all I9 boundaries kernel-checked or roundtrip-validated; live D1 translator evidence; z3/Lean verdict agreement — emitted per obligation by the classifier over the recorded chain (X10) |
| G4 | G3 + complete coverage | no open obligations in the constructive scope; completeness blind spot explicitly narrowed (cf. VAL L-levels [A]) — emitted run-level when the scope guard, decided-in-scope, and witnessed-refutation conditions hold (X10/X11) |

*[Amended 2026-09-09 to match the reference implementation — G1 admits tool verdicts without kernel participation; G2 requires kernel-checked BEq evidence; G3/G4 defined but not yet emitted. See repo ADR 0006.]*
*[Amended 2026-09-13 (repo ADR 0011): G3/G4 are now emitted by the reference implementation — G3 as a per-obligation entry when the five chain conditions hold (G2 base, lossless SMT boundary, chain integrity, live D1 evidence, z3/Lean consistency); G4 as a single run-level entry over the *constructive* scope (obligations the pure encoder guards admit with recorded lossless/faithfulness boundary evidence), issued only when every in-scope obligation is decided, every discharged one reached G3, and every refuted one carries a witness — withholding is fail-loud with the blocker list. The Isabelle chain is excluded (no HOL BEq analogue yet); the classes remain evidence classes per ADR 0010, anchored in kernel attestations. Measured in EXPERIMENTS.md §12/§13 (X10/X11).]*

*[Amended 2026-09-14 (repo ADR 0012): the classification is now KERNEL-VERIFIABLE — the Python classifier produces a structured certificate (the five G3 conditions as data) and the pinned Lean kernel re-derives the earned class from it, rejecting any claim above it (`uvil guarantees --certify`, target kind `lean4-guarantee-checker`). X18 reproduces the X10/X11 classifications as kernel-accepted certificates (EXPERIMENTS.md §22). The Isabelle chain gap is narrowed by the HOL BEq statement-equivalence probe (groundwork; G3 wiring is named follow-up).]*

The ledger is the machine-readable answer to "what does this verdict guarantee, and who/what vouches for each link" — the provenance question every surveyed paper resolves by hand.

### 5.6 Incremental checking protocol (wire-level)

- Content-addressed artifact store (Merkle tree over artifacts; obligation identity = hash of `(spec, semantics-model, program-fragment, profile-version)`). *[Amended 2026-09-10 (repo ADR 0008): the identity additionally hashes the obligation's canonical sequent — one procedure emits several WP obligations sharing the M0 tuple, and the verdict cache must not reuse a discharged verdict for a refuted obligation of the same procedure; context order is normalized away so no-op formatting churn still hits.]*
- `check(obl_ids, incremental_since=ledger_head)` — backends return per-obligation status with cached-proof reuse where the backend permits (Lean: cached environments; SMT: assumption-reuse/heuristics flags).
- Warm-backend pooling (generalizing ITPEval's "state-isolated warm backends" [A] into the standard).
- Session resumption for long proof searches (partial proof states as first-class artifacts).

---

## 5. Work Plan (18 months, phased)

### P0 — Audit and specification (Months 0–3)

1. Full-text verification of the evidence base (de-risk the misattribution class of error): read ITPEval, KVerus, Mizzle, Forge, ESBMC survey full texts; extract every quantitative claim with page refs.
2. Artifact inventory: harvest real artifact formats — Verus proof fragments + verifier errors, Lean diagnostics (LeanDojo/Pantograph formats), ESBMC counterexample JSON, Dafny Boogie encodings, TLC traces; catalog every field actually used by surveyed agent systems' feedback loops.
3. Write UVIL v0 core spec (artifact schemas + soundness rules §4.4–4.6) as a numbered, versioned draft (RFC-style).
4. Deliverable: `uvil-spec-v0.md` + audit dossier. Exit criterion: every schema field justified by ≥1 surveyed system's observed need.

### P1 — Minimal viable interchange: two backends, one direction (Months 3–8)

1. Scope: **Dafny/Boogie ⇄ SMT-LIB-class solvers ⇄ Lean** (the AWS production path: Verus/Aeneas/Strata demonstrates demand).
2. Implement import adapters: Boogie pipeline → UVIL obligations; SMT (Z3/CVC5) verdicts + counterexamples → UVIL I6/I7; Lean proof terms → I5 with kernel attestation.
3. Semantics model registry: seed with Why3-style memory model + one functional model (Aeneas-style) as the first two registered semantics models. *(Amended 2026-09-09: the Aeneas-style functional model is deferred to M5 — P1 ships the registry + the memory model.)*
4. Deliverable: `uvil-py` reference library + round-trip test corpus (≥500 obligations from VeriContest/Dafny benchmarks, translated, re-checked, diffed).
5. Exit criterion: a third-party agent (any existing Verus/Dafny agent) runs unmodified against obligations *not authored in its home format*.

### P2 — Refutation path: counterexamples and diagnostics (Months 6–10)

1. Standardize counterexample shapes (Valuation / Trace / Scenario) with per-backend renderers.
2. Wire the failure-diagnostic artifact into one repair loop (ExVerus- or Adapt-class) and measure repair success vs. native feedback.
3. Deliverable: cross-tool failure corpus (≥200 failures with standardized diagnostics) — the first shared artifact of its kind.
4. Exit criterion: a single repair agent handling failures from ≥2 backends through the same interface with no backend-specific prompting.

### P3 — Backend pluralism: model checking + second ITP (Months 9–14)

1. Add ESBMC/TLC as backends (model-checking verdicts + CEX traces in/out).
2. Add Rocq or Isabelle as a second ITP; adopt the OpenTheory/Dedukti experience for the HOL-facing boundary [C].
3. Deliverable: one orchestration demo that solves a task no single backend can (deduction + model checking + theorem proving on one artifact set) — the Forge use case, re-implemented on UVIL instead of bespoke glue.
4. Exit criterion: Forge-style pipeline reproduced with ≤1 new adapter per backend, vs. Forge's fully bespoke three-way glue.

### P4 — Sound translation + incremental protocol (Months 12–16)

1. Verified translator for the smallest high-value boundary (UVIL core ⇄ SMT-LIB assertions) — translator correctness proved in the backend itself, per discipline D1. *(Scope note, 2026-09-09: D1 as delivered formalizes the target-language (LIA) semantics in Lean; SMT-LIB *text* emission remains outside the verified envelope. The full spec-strength translator is descoped to M5+ — ADR 0006.)*
2. Incremental protocol implementation + adversarial benchmark: proof maintenance under spec/code/library churn (the KVerus degradation scenario, replayed on UVIL artifacts).
3. Exit criterion: ≥30% of proof obligations survive a breaking-change scenario via cache/reuse without re-proof.

### P5 — Community, benchmark integration, standardization (Months 15–18)

1. Publish ITPEval-style independent evaluation; integrate UVIL as an exchange format into ≥1 existing benchmark harness (ITPEval's `itpeval` infra, LiveFMBench).
2. Workshop/standardization push: RFC process, governance (neutral steward — e.g., under an existing umbrella rather than a single vendor, precisely to avoid the Strata single-vendor shape).
3. Deliverable: v0.9 spec + ≥3 independent implementations (industry-adjacent, academic, agent-framework).

---

## 6. Evaluation Plan and Risks

### 6.1 Metrics

- **Fidelity:** % obligations translated with kernel-attested acceptance in target backend; % round-trips lossless (ITPEval BEq-style semantic check generalized).
- **Coverage:** % of surveyed systems' artifact needs expressible in UVIL v0 (audit-driven).
- **Guarantee downgrade rate:** % of translations that must emit `lossy` — the honest headline metric; UVIL wins not by claiming zero but by *measuring and surfacing* it, which no current system does.
- **Latency/throughput:** incremental check speedup vs. from-scratch (target: obligation-level cache hit ≥70% on realistic diff scenarios).
- **End-to-end:** verified-code benchmarks (VeriContest-style stages) run through UVIL with backend-swapped verifiers, measuring that *conclusions are backend-invariant*.

### 6.2 Risks

| Risk | Mitigation |
|---|---|
| Semantics mismatch silently produces unsound "translations" | P1 starts with shared-theory subset; discipline D1/D3 mandatory; downgrade markers loud |
| Core spec bloat → nobody adopts | Core minimal; dialect profiles absorb tool-specificity; Boogie/SMT-LIB precedent shows small cores win |
| Backend maintainers uninterested | Start with SMT + Dafny (proven appetite: Strata, Aeneas); deliver adapters to them, not asks |
| Single-vendor capture | Neutral IR + open governance from day one; publish reference checker independent of any vendor's stack |
| "LLVM of FM" framing overreach | Scope claim honestly: interchange for *program-verification artifacts*; full cross-logic proof portability is explicitly out of scope for v0 (ITPEval's 5.2% is the baseline to beat, not to promise) |

---

## 7. Position relative to the five missing technologies

- **② Intent theory** supplies UVIL's I1/I2 with per-layer obligations (refinement chains land here).
- **④ Curriculum engine** consumes/produces UVIL artifacts (a self-play proposer emits obligations any backend can discharge).
- **⑤ Incremental compute** is UVIL's §4.6 protocol — same object model, different deployment focus.
- **③ Verified agent runtime** consumes the ledger: an agent's tool calls become checkable events against I8 records.
- **① (this document)** is the layer that makes ②–⑤ interoperable instead of five more silos.

Workshop framing: UVIL is the *structural* enabler — the claim "multi-agent toolchains that mix neural search with symbolic reasoning" (the CFP's own wording) is architecturally unreachable while every agent is welded to one backend with private artifact formats.

---

## 8. Open Questions (to be resolved during P0–P1)

1. **Core assertion language vs. per-backend types:** how much of Verus-style ghost state / fractional permissions belongs in core vs. profile? (Working hypothesis: profiles, not core.)
2. **Proof-term granularity:** whole-theorem terms only, or incremental proof states (Lean metavariable snapshots)? Agent loops want the latter; kernels trust only the former — the artifact model needs both with a defined relation.
3. **Ledger trust:** who signs kernel attestations in CI? (Proposal: reproducible-build attestations + `uvil-check` reproducing kernel verdicts offline.)
4. **Vacuity/faithfulness checking inside the format or as pluggable services?** (Leaning: pluggable, with mandatory ledger reporting either way.)
5. **Governance:** single-steward (like SMT-LIB under SRI) vs. consortium (like LLVM Foundation). Decision deferred to P5 with Strata as the cautionary-or-encouraging case study.

---

## 9. Bibliography (annotated, verification-status marked)

### A. Recent LLM-era papers (core evidence; all seen at abstract level this session; `[T]` = full text read/verified)

1. **ITPEval: Benchmarking Formal Translation Across Interactive Theorem Provers.** J. Wu, R. J. George, A. Anandkumar. arXiv:2607.19407 (2026). *Primary empirical source for ecosystem siloing and 5.2% vs 29.7% ecosystem-tier translation; source of the "silos" quote.* `[A → verify full text]`
2. **KVerus: Scalable and Resilient Formal Verification Proof Generation for Rust Code.** Y. Liu et al. ASE 2026, arXiv:2605.03822. *Repository-scale Verus; Semantic-Structural Gap framing; Asterinas kernel deployment.* `[A]`
3. **VeruSAGE: A Study of Agent-Based Verification for Rust Systems.** C. Yang, N. Neamtu, C. Hawblitzel, J. R. Lorch, S. Lu. arXiv:2512.18436. *System-level proof tasks; agent designs.* `[A]`
4. **ExVerus: Verus Proof Repair via Counterexample Reasoning.** J. Yang et al. arXiv:2603.25810. *Counterexample-guided repair; motivates standardized I6.* `[A]`
5. **VeriContest: A Competitive-Programming Benchmark for Verifiable Code Generation.** Z. Xie et al. arXiv:2605.08553. *Spec/proof/E2E bottleneck numbers; staged evaluation design.* `[A]`
6. **VeruSyn / Reducing the Costs of Proof Synthesis on Rust Systems…** N. Di et al. arXiv:2602.04910. *6.9M verified programs; data-engine precedent.* `[A]`
7. **Propose, Solve, Verify: Self-Play Through Formal Verification.** A. Wilf, B. Parno, D. Fried, et al. arXiv:2512.18160. *Self-play with formal rewards.* `[A]`
8. **RagVerus / Towards Repository-Level Program Verification with LLMs.** S. C. Zhong, X. Si. LMPL 2025, arXiv:2509.25197. *RVBench; retrieval for proof synthesis.* `[A]`
9. **Mizzle: A Complete Concurrent Incorrectness Logic…** A. Moine, S. Westrick, J. Tassarotti. arXiv:2607.11611. *Certified bug reports in Rocq/Iris.* `[A]`
10. **LeanGuard: Neuro-Symbolic Reasoning for Vulnerability Detection.** Y. Zhao et al. arXiv:2607.03963. *Lean-based safety-obligation certification.* `[A]`
11. **Forge: Formal-Method-Guided Vibe Coding…** R. Wei, J. Woodcock, S. Foster, et al. arXiv:2606.22413. *The bespoke three-verifier glue exemplar.* `[A]`
12. **Verification Autonomy Levels (L0–L5)…** Y. Yin. arXiv:2608.19009. *VAL meta-standard; completeness blind spot.* `[A]`
13. **Reward-Oracle MCTS for Formal Theorem Proving…** B. K. Vamshi, H. Yang. arXiv:2608.28639. *Oracle-call cost as the search bottleneck; kernel-level auditing.* `[A — corrected from 2608.28643/28639]`
14. *(Merged into entry 11 — Forge.)*
15. **LiveFMBench** (arXiv:2605.01394) — spec-generation contamination; provers deceived. `[A]` (See entry 5 for VeriContest.)
16. **ESBMC: A Survey of Its Evolution, Integration, and Future Directions…** P. Dantas, L. Cordeiro, W. Junior. arXiv:2605.26169. *Cite ONLY for: intra-tool IR unification (9 front-ends → GOTO/SSA), industrial deployments (NVIDIA-OpenSMA, Lockheed Martin), and its own open-challenges agenda (scalability, neurosymbolic verification, counterexample intelligibility, cross-language verification). NOT as evidence of cross-ITP siloing.* `[T, scope-corrected]`
17. **FLARE: Verifying MILP Reformulations with LLM-Based Theorem Proving.** Robbins, Lawless, Udell, Vitercik. arXiv:2608.25220. *Lean-certified artifacts in an adjacent domain.* `[A]`
18. **Schwarz: Solver-Aware Agentic Program Verification.** Ke, Wu, Li. arXiv:2608.30803. `[A]`
19. **ConVer** (arXiv:2605.27051), **WybeCoder** (arXiv:2603.29088), **LiveFMBench** (arXiv:2605.01394) — cross-cutting evidence for artifact needs. `[A]`

### B. Classical infrastructure and precedents

20. C. Lattner, V. Adve. *LLVM: A Compilation Framework for Lifelong Program Analysis & Transformation.* CGO 2004. `[C — the architectural analogy]`
21. M. Barnett, B.-Y. E. Chang, R. DeLine, B. Jacobs, K. R. M. Leino. *Boogie: A Modular Reusable Verification Condition Language.* J. Object Technology 2005. `[C — intra-paradigm sharing precedent]`
22. J.-C. Filliâtre, A. Paskevich. *Why3 — Where Programs Meet Provers.* ESOP 2013, LNCS 7792, pp. 125–128 (plus Bobot et al., *Why3: Shepherd Your Herd of Provers*, Boogie 2011 workshop). `[C — closest existing ancestor: one VC layer, many solvers; corrected from non-existent VSTTE 2011 title]`
23. J. Hurd. *The OpenTheory Standard Theory Library.* NASA Formal Methods (NFM) 2011, pp. 177–191. `[C — HOL-family proof interchange precedent; corrected from ITP 2011]`
24. G. Cousineau, G. Dowek. *Embedding Pure Type Systems in the Lambda-Pi-Calculus Modulo.* TLCA 2007; and the Dedukti/Logipedia line (Assaf et al., arXiv:2311.07185; Dowek & Thiré, arXiv:2305.00064). `[C — cross-logic interchange framework]`
25. C. Barrett et al. *SMT-LIB v2.* `[C — the problem-language standardization precedent]`
26. N. Wetzler, M. Heule, W. Hunt. *DRAT-trim: Efficient Checking and Trimming Using Expressive Clausal Proofs.* SAT 2014, LNCS 8561, pp. 422–429 (predecessor DRUP: FMCAD 2013); **Alethe** (Schurr et al., PxTP 2021) and **LFSC** (Stump et al., FMSD 2013). `[C — independent certificate-checking precedent for solver class]`
27. X. Leroy. *Formal Verification of a Realistic Compiler (CompCert).* CACM 2009. `[C — verified-translator precedent for discipline D1]`
28. Ho, Protzenko, et al. *Aeneas: Rust Verification by Functional Translation.* Proc. ACM Program. Lang. 6(ICFP), article 116, 2022. `[C — semantics-model precedent; corrected from ITP 2022]`
29. Prusti/Viper line (Müller, Schwerhoff, Summers, VMCAI 2016); Creusot (Denis, Jourdan, Marché, ICFEM 2022). `[C — permission-logic lowering precedents]`
30. AutoVerus (PLDI 2024) — cited via KVerus/VeruSAGE comparisons [A]; original full text to be verified.

### C. Industry sources (primary repo upgraded; news dropped)

31. strata-org, **Strata** (`https://github.com/strata-org/Strata`, pinned at `90f211c4`): Lean-based dialect-IR platform with SMT dispatch. `[R — StartupHub.ai news tier dropped per paper_refs.md]`
32. Amazon Bedrock Automated Reasoning checks — AWS docs + What's New (2025-08 GA; 2026-06 refinement workflows). `[C for product existence; N for claims]`
33. KVerus toolchain-evolution findings; Asterinas upstream acceptance — via paper + project refs [A].
34. Anthropic newsroom, Aug 2026 (context for agent-runtime specification demand). `[N]`

---

*End of draft v0.1. Next action: P0.2 artifact inventory (the schema design's input), then P0.3 spec drafting.*
