# Architecture & Design Goals

## The Problem

Verification artifacts do not travel between tools. A specification, verification condition, proof term, counterexample, failure diagnostic, or verification run produced inside one tool (Dafny, Lean 4, Isabelle/HOL, ESBMC, or an SMT solver like Z3) is encoded in that tool's private format and cannot be consumed by another tool's pipeline without bespoke translation code.

Cross-prover benchmarks such as ITPEval measure ecosystem-tier proof translation between interactive theorem provers at 5.2% pass@1 versus 29.7% for controlled axiomatized theorems [1]. The fragmentation is a data-format problem as much as a logic problem: there is no shared, versioned, content-addressed format for the artifacts themselves.

## What UVIL Does

UVIL standardizes the **artifacts** rather than the logics:

```mermaid
flowchart LR
  subgraph Frontends["Import Frontends"]
    B["Boogie (.bpl)\nWP VCG"]
    D["Dafny (.dfy)\nBoogie lower"]
    C["C Subset (.c)\nESBMC harness"]
    S["Strata (.st)"]
    V["Verus (.rs)"]
  end

  subgraph Core["UVIL Interchange Core"]
    IR["Artifacts I1–I9\nCanonical JSON + SMT-LIB v2"]
    CAS["Content-Addressed Store\n(SHA-256 + Merkle diff)"]
    LED["Guarantee Ledger\n(G0–G4 hash chain)"]
    IR --> CAS --> LED
  end

  subgraph Backends["Verification Backends"]
    Z3["Z3 / cvc5\n(G1 solver verdicts)"]
    LEAN["Lean 4 + Pantograph\n(G1/G2 kernel proofs)"]
    ISA["Isabelle2025\n(G1/G2 HOL proofs)"]
    ESBMC["ESBMC v8.5\n(bounded C traces)"]
  end

  Frontends --> IR
  Core <--> Backends
```

It defines **nine artifact types** (`I1`–`I9`: intent, specification, program, obligation, proof or certificate, counterexample, failure diagnostic, verification run, translation), each serialized canonically, content-addressed by SHA-256 hash, and exported as a versioned JSON Schema.

The shared assertion language is a subset of the SMT-LIB v2 core theories [4], and a semantics-model registry records which program semantics an artifact is phrased over—turning implicit library context into hashable, citable metadata (generalizing Why3's separation of VC generation from provers [3]).

## Design Goals

1. **Fail loud on semantic loss.** A translation that cannot discharge its soundness obligation emits a `lossy` `I9` marker with residual obligations or an `I7` diagnostic (`parse` / `semantic-mismatch`). Spec weakening is a hard error.
2. **No trusted middle layer.** UVIL never re-verifies a kernel's work and never upgrades an `unknown`, `timeout`, or model-checking verdict. A `discharged` ITP obligation references a proof whose kernel attestation can be replayed offline with the pinned toolchain alone.
3. **Provenance.** An append-only, hash-chained guarantee ledger records, for every verdict, the tool, its pinned version, and what class of guarantee (`G0` to `G4`) it carries. The journal is tamper-evident and machine-diffable.
4. **Incremental checking.** Verdicts are cached under an obligation identity (a hash over spec, semantics model, program fragment, profile version, and canonical sequent, pinned to backend, tool version, and discipline). Changed obligation sets are summarized by a Merkle diff, so re-verification re-solves only what changed.

The complete specification is in [docs/draft.md](draft.md) (Section 5), and architectural decisions are recorded in `docs/decisions/` (ADRs `0001`–`0012`).

## References

1. J. Wu, R. J. George, A. Anandkumar. *ITPEval: Benchmarking Formal Translation Across Interactive Theorem Provers.* arXiv:2607.19407 (2026).
2. J. Zhao, S. Nagarakatte, M. M. K. Martin, S. Zdancewic. *Formalizing the LLVM Intermediate Representation for Verified Program Transformations (Vellvm).* POPL 2012.
3. J.-C. Filliâtre, A. Paskevich. *Why3 — Where Programs Meet Provers.* ESOP 2013, LNCS 7792, pp. 125–128.
4. C. Barrett, P. Fontaine, C. Tinelli. *The SMT-LIB Standard: Version 2.6.* Technical report, University of Iowa.
