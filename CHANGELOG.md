# Changelog

All notable changes to UVIL are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-05

### Security & Soundness

- **Capture-avoiding substitution (`uvil.adapters.boogie.vcgen.substitute`)**: Fixed a variable-capture soundness bug where substituting a term containing a free variable `y` into a quantifier `forall y :: ...` / `exists y :: ...` could capture `y` and falsely discharge an unsatisfiable obligation (e.g. `x := y; assert (forall y: int :: x == y)`). Added capture-avoiding alpha-renaming (`y -> y_0`, avoiding all term and substitution free variables) plus unit and end-to-end regression tests.
- **CAS resolution for as-imported obligations (F2)**: `record()`, `record_lean()`, `record_isabelle()`, `record_esbmc()`, and `check_incremental()` now store both the as-imported obligations (`status="open"`) and the post-check obligations in the content-addressed store, ensuring every `obligation_ref` on verdicts, proofs, counterexamples, and diagnostics resolves in the CAS.

### Fixed

- **Lean warm-pool timeouts (`uvil.adapters.lean.pool`)**: Enforced wall-clock `timeout_s` deadlines in `PantographSession` and `LeanSessionPool.submit()` using a cross-platform background reader thread; wedged REPL processes are killed, evicted from the pool, and mapped to a `timeout` verdict instead of hanging or returning to the pool.
- **ESBMC C subset guards (`uvil.adapters.esbmc.import_c`)**:
  - Fail loud with an I7 `parse` diagnostic when a bounded `for`-loop body modifies or redeclares the loop control variable instead of silently overwriting it on the next unrolled iteration.
  - Added a nondet-symbol collision guard so `_fresh_nondet` skips any `name_k` already declared as a variable or emitted by another nondet site.
- **Lint & formatting hygiene**: Unified `ruff check` and `ruff format --check` across `src`, `tools`, and `tests` in `pyproject.toml` and CI; resolved all 51 ruff findings and 3 unformatted files in `tools/`.

### Added

- **Standalone documentation**: Brought `docs/draft.md` and `docs/EXPERIMENTS.md` inside the repository so clones are self-contained; split deep reference guides into `docs/` and added MkDocs Material + `mkdocstrings` configuration and GitHub Pages deployment.
- **Citation & release engineering**: Added `CITATION.cff`, `.zenodo.json`, `CHANGELOG.md`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, GitHub issue/PR templates, and `.github/workflows/release.yml` (PyPI Trusted Publishing + GitHub Releases with Lean `.lean` modules attached).
- **Reproducibility & verification evidence**: Added `Dockerfile`, `.devcontainer/devcontainer.json`, `Makefile`, `tools/repro_demo.py`, `tools/mutation_check.py` (mutation report in `docs/mutation-report.md`), `tools/eval_external.py` (third-party evaluation summary in `docs/adapter-metrics.md`), and coverage reporting in CI.

## [0.1.0] - 2026-09-14

### Added

- Initial reference implementation of UVIL (`uvil` CLI and Python package).
- Frozen versioned schemas (I1–I9: intent, specification, program, obligation, proof, counterexample, diagnostic, run, translation) and canonical content-addressed store + hash-chained guarantee ledger (`G0`–`G4`).
- Adapters and frontends for Boogie (WP VCG + subset parser), Dafny, Z3, cvc5, Lean 4 (standalone + Pantograph warm pool + BEq + kernel-checked `Certificates.lean` / `Core.lean`), Isabelle/HOL, ESBMC, Strata, and Verus.
- Versioned corpora (`boogie`, `boogie_ext`, `failures`, `lean`, `isabelle`, `c`, `dafny`, `strata`, `vericontest`, `external`, `churn`) and end-to-end example pipelines.

[Unreleased]: https://github.com/flexs2n/UVIL/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/flexs2n/UVIL/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/flexs2n/UVIL/releases/tag/v0.1.0
