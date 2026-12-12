# Changelog

All notable changes to UVIL are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Security & Soundness

- **R2 invariant strength probe (`uvil.adapters.smt.strength`)**: Probing dropped/weakened loop invariants now excludes `source.contracts.invariants` from the invariant-probe premise so dropped invariants fail loud as `lossy`.
- **Bounded C loop unrolling (`uvil.adapters.esbmc.import_c`)**: `_iteration_count` now accounts for loop `step`, rejects zero/diverging step directions, and rejects empty or trailing-statement C files.
- **Strata & Verus forward propagation**: Strata eagerly substitutes bindings into RHS and at each `assert` program point while tracking local `var` sorts; Verus substitutes final bindings into `ensures` clauses and populates `Contracts(ensures=...)`.
- **Boogie VCG / lowering & cache identity (`uvil.store.identity`)**: Added exit WP obligations for Boogie `ensures`, `free ensures`, safe `old(...)` resolution, `real` sort propagation, acyclic chained function calls, and full `(var_sorts, theories, target_profile)` inclusion in `obligation_identity` (with `PROTOCOL_VERSION = 2`).
- **Trust & injection hardening**: Replaced regex blocklist in `uvil.adapters.lean.beq` with a strict expression allowlist lexer, verified ledger integrity inside `classify_state()`, validated `status == "discharged"` in `VerdictCache.get()`, isolated provider API keys in `examples/agent_loop/agent.py`, and fixed `shutil.rmtree(upstream)` in `tools/fetch_vericontest.py`.
- **Schema & registry integrity**: Froze nested artifact submodels with `ConfigDict(frozen=True)` (preserving all ADR 0001 frozen JSON schemas), aligned `terms.CORE_SORTS` / `_SMT_OPS` with `theories.DEFAULT_REGISTRY`, and enforced `semantics_model`/`theories` validation at CLI and checker boundaries.

### Added

- **Verus VIR & `--log smt` VC log ingestion (`uvil.adapters.verus.vir`)**: Added `parse_verus_vir` (JSON + text VIR dumps) and `import_verus_smt_logs`, wired into `uvil import-vc --format verus` so pure BitVec/Int/Bool/Array/Seq VCs lower into core-AST `SMTLIB2_V1` obligations while polynomial/fuel/trait VCs travel as SHA-256-pinned `SMTLIB2_RAW_V1` passthroughs with Verus SSA counterexample back-mapping (`x~0` -> `x`).
- **Lean 4 Int `Array` and sound `Seq` attestation via `by grind`**: Extended `uvil.adapters.lean.encode` to translate `(Array Int Int)` and `(Seq Int)` obligations (with universally quantified `_uvil_seq_oob` OOB safety helper) under `by grind`, while preserving zero-import `by omega` proofs for pure scalar LIA.
- **Fixed-width `BitVec(n)` theory across SMT, roundtrip, and Lean 4 `bv_decide`**: Registered `BitVec(n)` and SMT-LIB2 bitvector ops (`bvadd`/`bvsub`/`bvmul`/`bvand`/`bvor`/`bvxor`/`bvshl`/`bvlshr`/`bvashr`/`bvult`/`bvule`/`bvslt`/`bvsle`/`bvnot`/`bvneg`, hex/binary/dec literals, `bv_concat`/`bv_extract`) across `theories`, `terms`, SMT encoding/import/roundtrip/counterexamples, and Lean 4 `bv_decide` attestation + BEq.
- **Source-level counterexample back-mapping & Dafny `/normalizeNames:0`**: Added `uvil.adapters.smt.source_map` to demangle Dafny/Boogie/Verus SSA variables (`|a#0|`, `x@0`, `x~0`), filter internal boilerplate (`$Heap`, `ControlFlow`, `fuel%`), and parse Dafny `/mv` + source error locations while preserving verbatim raw witnesses.
- **Untrusted-spec agent wedge evaluation & dual metrics**: Added `tools/eval_agent_wedge.py` (`docs/agent-wedge-report.md`) measuring vacuity detection (`uvil shadows`), Lean 4 BEq adversarial drift rejection vs. faithful reformulations, and multi-turn `oblid:` cache speedup; updated `tools/eval_external.py` (`docs/adapter-metrics.md`) with dual Core-AST + `/proverLog` VC-passthrough Dafny coverage.
- **Reusable GitHub Action & `uvx` MCP config**: Added `.github/actions/uvil-verify/action.yml` (`docs/ci-action.md`) with SARIF upload and `--mode uvx` on `uvil mcp --print-config`.
- **Native MCP server, local HTTP JSON API & `UvilService`**: Added zero-dependency `uvil mcp` (JSON-RPC 2.0 stdio server + `--print-config`), `uvil serve` (loopback HTTP JSON daemon), `uvil doctor` (toolchain diagnostics), `examples/mcp_agent_demo.py`, and `--json` support across `check`, `check-lean`, `check-isabelle`, `check-esbmc`, `attest`, `import-smt2`, `import-vc`, and `verify`.
- **Project & CI integration (`uvil.toml`, `uvil verify`, SARIF 2.1.0)**: Added project discovery with `uvil init --project`, `Cargo.toml` Verus filtering, `compile_commands.json` C flag extraction, git `--changed` / `--git-ref` incremental verification, and `--sarif` output.
- **Multi-query SMT-LIB2 session slicing & real verifier VC extraction**: Added `uvil.adapters.smt.session.import_smt2_session`, `model:smtlib2-raw.v1` SHA-256-pinned passthrough for non-core theories, `DafnyFrontend.extract_vcs` (`/proverLog`), and `uvil import-vc` drivers for Dafny, Verus, ESBMC, Boogie, and `.smt2` logs.
- **Independent SMT proof certificates & Lean escalation**: Added cvc5 Alethe + pinned Carcara verification (`uvil attest` offline replay), in-process Z3 proof structural audit (`--proofs`), and `--escalate-lean` to automatically upgrade discharged core-AST obligations to Lean 4 kernel + BEq proofs.
- **Multi-format CLI dispatch & direct SMT-LIB2 ingestion**: `uvil check`, `check-lean`, and `check-isabelle` now accept `.bpl`, `.dfy`, `.st`, `.rs`, `.c`, `.smt2`, envelope/raw `.json` artifacts, and `uvil:obligation@...` CAS IDs directly (plus `uvil import-smt2`).
- **Load-bearing `encode_lia` wiring**: Integer LIA subterms in `adapters/lean/encode.py` and `adapters/smt/encode.py` now route through `uvil.translate.encode_lia` (the Python mirror of `lean/UVIL/Core.lean`).

### Fixed & Changed

- **Backend & parser edge cases**: Fixed SMT negative/rational counterexample parsing (`(- k)`, `(/ a b)`), finite/negative SMT-LIB2 term rendering, `roundtrip_validate` Z3Exception catching, `Cvc5Backend` verdict prioritization, `IsabelleBackend` timeout classification, Lean keyword rejection, Verus unary `-true` / comment brace handling, and `PantographSession` stderr draining, thread locking, and toolchain pin checking.
- **Architecture, CI & packaging**: Split `cli/main.py` into focused command submodules, extracted `util/lock.py` and `adapters/_common.py`, decoupled `adapters/smt/strength.py` from `check/core.py`, optimized `Ledger.append()` ($O(1)$ tail read) and batch cache flushes, made `merkle_root` set-idempotent, hardened `Dockerfile` and per-job `release.yml` permissions, expanded `[tool.coverage.report]` across full `src/uvil`, and expanded `tools/mutation_check.py`.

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
