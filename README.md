# UVIL: Universal Verification Interchange Layer

[![CI](https://github.com/flexs2n/UVIL/actions/workflows/ci.yml/badge.svg)](https://github.com/flexs2n/UVIL/actions/workflows/ci.yml)
[![Docs](https://github.com/flexs2n/UVIL/actions/workflows/docs.yml/badge.svg)](https://flexs2n.github.io/UVIL/)
[![PyPI version](https://img.shields.io/pypi/v/uvil.svg)](https://pypi.org/project/uvil/)
[![Python >=3.12](https://img.shields.io/badge/python-%3E%3D3.12-blue.svg)](https://www.python.org/downloads/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![DOI](https://img.shields.io/badge/DOI-Zenodo_on_first_release-lightgrey.svg)](CITATION.cff)

**A neutral, content-addressed artifact format, adapter architecture, and guarantee ledger for heterogeneous software verification tools.**

UVIL is a Python reference implementation (`uvil`), not a new verifier. It standardizes the *verification artifacts* (`I1`–`I9`: intent, specification, program, obligation, proof/certificate, counterexample, diagnostic, run, translation) so programs, counterexamples, and proofs travel across SMT solvers, interactive theorem provers, and model checkers with explicit soundness boundaries (`G0`–`G4`), fail-loud semantic-loss tracking, and hash-chained provenance.

## 30-Second Walkthrough

[`init` → `check` → `refuted + cex` → `check-lean` → `attest`](docs/assets/demo.cast)

[![UVIL CLI walkthrough](docs/assets/demo.svg)](docs/assets/demo.cast)

Reproduce the full walkthrough locally (including incremental caching and ledger verification):

```sh
make demo    # or: python tools/repro_demo.py
```

## Architecture

```mermaid
flowchart LR
  subgraph Frontends["Import Frontends"]
    B["Boogie (.bpl)\nWP VCG"]
    D["Dafny (.dfy)\nBoogie lower"]
    C["C Subset (.c)\nESBMC harness"]
    S["Strata (.st)"]
    V["Verus (.rs)"]
    SMT["SMT-LIB2 Sessions & VC Dumps\n(.smt2 / Dafny / Verus / ESBMC)"]
  end

  subgraph Core["UVIL Interchange Core"]
    IR["Artifacts I1–I9\nCanonical JSON + SMT-LIB v2"]
    CAS["Content-Addressed Store\n(SHA-256 + Merkle diff)"]
    LED["Guarantee Ledger\n(G0–G4 hash chain)"]
    IR --> CAS --> LED
  end

  subgraph Backends["Verification Backends"]
    Z3["Z3 / cvc5\n(G1 verdicts + Alethe/Carcara proofs)"]
    LEAN["Lean 4 + Pantograph\n(G1/G2 kernel proofs: omega / bv_decide / grind)"]
    ISA["Isabelle2025\n(G1/G2 HOL proofs)"]
    ESBMC["ESBMC v8.5\n(bounded C traces)"]
  end

  subgraph Interfaces["Agent & Project Interfaces"]
    MCP["MCP Server (`uvil mcp`)"]
    HTTP["HTTP JSON API (`uvil serve`)"]
    PROJ["Project Runner (`uvil verify`, SARIF)"]
  end

  Frontends --> IR
  Core <--> Backends
  Core <--> Interfaces
```

Core invariants:

1. **Fail loud on semantic loss (`R3`).** Unsupported constructs emit an `I7` diagnostic or a `lossy` `I9` translation with explicit residual obligations—never silent specification weakening.
2. **No trusted middle layer (`R1`).** UVIL never upgrades `unknown`, `timeout`, or bounded model-checking verdicts. Kernel-attested `I5` proofs replay offline with the pinned toolchain alone.
3. **Tamper-evident provenance.** Every run appends a hash-chained ledger entry recording tool, pinned version, and guarantee class (`G0`–`G4`).
4. **Incremental checking.** Obligation identities (`spec`, `semantics_model`, `program`, `profile`, canonical `sequent`) cache `discharged` verdicts and summarize diffs via Merkle roots.

## Quickstart

Install from source (Python >= 3.12; `z3-solver==5.1.0.0` is included in `[smt]`/`[dev]`):

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip install -e ".[dev]"
```

Run a check, inspect a refutation, and verify the ledger:

```sh
uvil init
uvil check corpora/boogie/mod_reasoning.bpl
uvil check corpora/boogie/mod_reasoning.bpl --incremental
uvil check corpora/boogie/refutable_bounds.bpl
uvil check-lean corpora/boogie/mod_reasoning.bpl   # skips cleanly if elan is absent
uvil ledger verify
```

## Supported Frontends & Backends

All external backends are optional and **skip-if-absent**; present tools with mismatched versions fail loud ([ADR 0002](docs/decisions/0002-tool-pinning.md)).

| Tool | Role | Pin | Activation |
|---|---|---|---|
| `z3-solver` | Primary SMT backend (+ Z3 proof audit) | `5.1.0.0` | `pip install -e ".[smt]"` |
| `elan` / Lean 4 | Kernel-attested twins + certificates | `leanprover/lean4:v4.33.1` | `PATH` or `~/.elan/bin` |
| Dafny | Dafny Boogie + `/proverLog` VC extraction | `4.9.0` | `PATH` |
| cvc5 | Secondary SMT backend (Alethe proofs) | `1.2.1` | `UVIL_CVC5` |
| Carcara | Independent Alethe proof checker | `1.1.0` | `UVIL_CARCARA` / `PATH` |
| ESBMC | Bounded C model checker | `v8.5` (`8.5.0`) | `UVIL_ESBMC` / `PATH` |
| Pantograph REPL | Warm Lean session pool (v2) | `lean/pool/` | `UVIL_PANTOGRAPH` |
| Isabelle/HOL | HOL-twin attestation + BEq | `Isabelle2025` | `UVIL_ISABELLE` |
| Strata | Dialect `.st` frontend | `90f211c4` / `83dbf6f` | `UVIL_STRATA` |
| Verus | Rust/Verus frontend + VIR/`--log smt` VC ingestion | `0.2026.09.06.8dea4a2` | `UVIL_VERUS` |

## Documentation

- [Getting Started & CLI Reference](docs/getting-started.md)
- [AI Agents (MCP/HTTP) & Project Workflows](docs/mcp-and-project.md)
- [CI Action & `uvx` Setup](docs/ci-action.md)
- [AI Agent Wedge Evaluation (Untrusted Specs & Cache Speedup)](docs/agent-wedge-report.md)
- [Architecture & Design Goals](docs/architecture.md)
- [Walk-through Examples & Incremental Replay](docs/examples.md)
- [Technical Design Specification (`docs/draft.md`)](docs/draft.md)
- [Frozen Artifact Schemas (`I1`–`I9`)](docs/schemas.md)
- [Adapter Metrics & Third-Party Evaluation](docs/adapter-metrics.md)
- [Mutation Testing Report](docs/mutation-report.md)
- [Architecture Decision Records (`ADRs 0001–0012`)](docs/decisions/0001-versioning-policy.md)
- [Experiment Record (`docs/EXPERIMENTS.md`)](docs/EXPERIMENTS.md)
- [Security & Soundness Policy](SECURITY.md) | [Contributing](CONTRIBUTING.md) | [Changelog](CHANGELOG.md)

## Citation

If you use UVIL in research or engineering, please cite the software via [`CITATION.cff`](CITATION.cff):

```bibtex
@software{anandganesh_uvil_2026,
  author       = {Anandganesh, Balaji},
  title        = {{UVIL: Universal Verification Interchange Layer}},
  year         = {2026},
  version      = {0.2.0},
  url          = {https://github.com/flexs2n/UVIL},
  license      = {Apache-2.0}
}
```

## License

Distributed under the Apache License 2.0; see [LICENSE](LICENSE).

## References

1. J. Wu, R. J. George, A. Anandkumar. *ITPEval: Benchmarking Formal Translation Across Interactive Theorem Provers.* arXiv:2607.19407 (2026).
2. J. Zhao, S. Nagarakatte, M. M. K. Martin, S. Zdancewic. *Formalizing the LLVM Intermediate Representation for Verified Program Transformations (Vellvm).* POPL 2012.
3. J.-C. Filliâtre, A. Paskevich. *Why3 — Where Programs Meet Provers.* ESOP 2013, LNCS 7792, pp. 125–128.
4. C. Barrett, P. Fontaine, C. Tinelli. *The SMT-LIB Standard: Version 2.6.* Technical report, University of Iowa.
