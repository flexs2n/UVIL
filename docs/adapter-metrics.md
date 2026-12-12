# Adapter metrics — the Forge-pipeline exit criterion (M4)

The master plan's M4 exit criterion: reproduce the Forge-style pipeline
(deduction + model checking + theorem proving on ONE artifact set) with
**≤1 new adapter per backend**, vs Forge's hand-built three-way glue.
Live walkthrough: `examples/forge_on_uvil/`.

## The adapter-count metric

| Pipeline | Adapters | Nature |
|---|---|---|
| **Forge** | 3 (model checking / deduction / proving) | hand-built, pipeline-specific: each stage re-implements artifact plumbing + statement translation for its leg; none reusable outside the pipeline |
| **UVIL** | ≤1 per backend, to a common core | each adapter maps ONE external tool's surface onto the shared artifact models (I1–I9); any pipeline over the same backends reuses them |

UVIL backends and adapters (per-adapter raw Python LoC across `src/uvil/adapters/*/*.py`;
recounted 2026-12-07 after Phase 3 structural refactor; total 7014 LoC + 120 LoC in `adapters/_common.py`):

| Adapter | LoC | Role | Capability notes |
|---|---|---|---|
| `boogie/` | 1515 | import frontend | documented Boogie subset parser + pinned Dafny wrapper; WP VCG (ADR 0008, loop-head havoc + `ensures` exit WPs); common import shapes (`ImportResult` in `adapters/_common.py`) shared with Strata and Verus |
| `smt/` | 874 | backend | in-process z3 (pinned) + optional cvc5 (pinned 1.2.1); total verdict mapping (unknown/timeout never discharge); I6 valuation counterexamples; R2 hook + D2 round-trip |
| `lean/` | 1251 | second backend (ITP) | omega-subset encoder (incl. constant-bound `forall`), pinned-kernel attestation (offline replay), BEq statement-faithfulness probe (G2, allowlist + binder-sort guarded), Pantograph warm pool (protocol v2) |
| `esbmc/` | 1337 | backend (model checking, cross-language) | pinned release binary; total `esbmc_status` mapping — model-checking verdicts NEVER discharge/refute deductive obligations; JSON-report → I6 Trace (M2 pre-registered `esbmc-trace` format); documented C harness subset (obligation extraction only — ESBMC compiles the real source, untrusted); pointer/heap corpus families verified via ESBMC's own semantics (no Boogie lowering exists) |
| `strata/` | 633 | import frontend (vendor-TCB caveat) | real pinned-checkout artifacts; shares common import shapes; vendor verdicts recorded verbatim as opaque I5 payloads (`independent=False`), never trusted for guarantees; live-CLI probe exercised (2026-09-11) |
| `isabelle/` | 664 | backend (ITP) | HOL-facing boundary (the provably-agreeing fragment, structurally mirroring the Lean encoder); `isabelle build` session attestation (full `.thy` replay); HOL BEq statement-equivalence probe (`beq.py`); measured downgrade rate (lossy I9s), identical to the Lean slice; slice kernel-attested live (Isabelle2025) |
| `verus/` | 740 | import frontend (vendor-TCB caveat) | VeriContest scalar-contract subset (M6, ADR 0009); shares common import shapes; the NATIVE Verus verdict is the comparison arm recorded in `corpora/vericontest/expected.json` (run records, never I5); unbounded-Int harness abstraction (the ESBMC precedent) |

Common core (shared by ALL adapters, written once): the I1–I9 artifact
models, the canonical hashing/CAS/Merkle store, the guarantee ledger
(G0–G4), the render layer (common JSON + human + backend-native), and the
frozen schemas.

## What the metric buys

- Adding a pipeline over existing backends costs ZERO new adapters (the
  Forge demo is a pure CLI composition over the same artifact set).
- Adding a backend costs exactly one adapter, whose failure modes are the
  fail-loud ones (out-of-subset → I7, downgrades → measured lossy I9s,
  verdicts → total mappings unit-tested for the no-upgrade invariant).
- Vendor trust is explicit per adapter: Strata is a frontend (vendor Lean
  core, `independent=False` payloads); ESBMC verdicts are run records; ITP
  proofs are kernel attestations; SMT verdicts are solver verdicts (G1 —
  the certificate-checking upgrade path is M5+).

## Bespoke baseline (X16, 2026-09-14)

The controlled counterpart to the single walkthrough above: two
**Forge-style hand-welded pipelines** (`examples/bespoke_baselines/`) doing
the same walkthrough jobs — per-pipeline copies of the glue, no shared
interfaces, exactly Forge's construction rule:

| Pipeline | LoC | Jobs | Cross-fed failure mode (other pipeline's input) |
|---|---|---|---|
| `BespokeEsbmcPipeline` | 18 | clamp.c → ESBMC verdict + traces | `RuntimeError: ESBMC exited 6 without a verdict on clamp.bpl` (unstructured crash) |
| `BespokeTwinPipeline` | 30 | clamp.bpl → z3 + Lean-twin check | bare `BoogieParseError` on a .c (no I7, no common record) |

48 LoC buys 2 pipelines × 1 subject each, with unstructured/bare crashes on
cross-fed inputs. The UVIL path's 4977 LoC (boogie+esbmc+lean+smt adapters;
7014 total across all 7 adapters plus 120 LoC in `_common.py`) buys every pipeline's reuse of all seven
backends, with the failure modes classified (I7/mismatch) instead of bare crashes.
Detail: X16 record, EXPERIMENTS.md §21.

<!-- EXTERNAL_EVAL_START -->
## Third-party external evaluation

Measured offline against the pinned, verbatim external slices committed under `corpora/` (reproducible via `python tools/eval_external.py --update-docs`). Every out-of-subset item fails loud as an `I7` diagnostic (`parse` or `semantic-mismatch`); downgrade rates are measured and reported directly.

| Benchmark / Source | Pin | Adapter(s) | Scanned | In-Subset | Measured Downgrade | Observed Outcome |
|---|---|---|---|---|---|---|
| boogie-org/boogie (`Test/**/*.bpl`) | `bb44ad35` | `boogie/` + `smt/` + `lean/` | 765 files | 50 files / 128 obligations | 637/765 out-of-subset (I7 `parse`); Lean twins: 27/128 (`21.1%`) | Z3: 76 discharged, 46 refuted, 6 open; Lean: 38 attested |
| HIPREL-Group/VeriContest (`benchmark/leetcode`) | `b9657edf` | `verus/` | 1007 total / 100 sampled `.rs` | 0/100 upstream; 6 generated | 100/100 (`100.0%` I7 `parse`) | 6/6 agreement vs. native Verus on scalar harnesses; 0 disagreements |
| strata-org/Strata (`.st` dialect) | `90f211c4` | `strata/` | 6 upstream + 6 generated | 0/6 upstream + 6 generated | 6/6 upstream (`parse`/vendor-TCB) | 100% obligations checked independently by Z3 (`independent=False` vendor payloads) |
| Dafny 4.9.0 suite (`corpora/dafny/`) | `dafny 4.9.0` | `boogie/` (`dafny.py`) | 18 `.dfy` programs | 8/18 imported (9 obligations) | 10/18 (`55.6%` I7 `parse`) | Lean BEq: 7/7 attested; Isabelle: 7 attested; 0 Z3 disagreements |
| Dafny 4.9.0 VC passthrough (`/proverLog`) | `dafny 4.9.0` | `boogie/dafny.py` + `smt/session.py` | 18 `.dfy` programs | 18/18 imported (`24` obligations, `model:smtlib2-raw.v1` + `uvil.boogie@1`) | 0/18 parse errors; 10/18 non-core-AST (no Lean/Isabelle escalation) | Z3: 22 discharged, 2 refuted (intentional refutable fixtures), 0 open/timeout |
| Cross-ITP Boogie/SMT slice (`corpora/lean` + `corpora/isabelle`) | `pinned LIA whitelist` | `lean/` + `isabelle/` | 540 SMT-discharged obligations | 194 in-whitelist | 346/540 (`64.1%` `semantic-mismatch`) | Lean 4.33.1: 189/194 attested; Isabelle2025: 189/194 attested |

<!-- EXTERNAL_EVAL_END -->
