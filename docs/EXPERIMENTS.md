# UVIL Experiment Record (EXPERIMENTS.md)

Companion to `docs/draft.md` (the UVIL design specification). Baseline runs were executed
2026-09-11 on the pinned tool stack described in §0, with post-audit fixes,
corpus regenerations, and re-verified runs recorded on 2026-12-05 (noted per
section below). Nothing in this file is projected or simulated.

---

## §0 Environment and reproducibility

**Repo:** `UVIL/` @ commit `ef10444` (main). Untracked demo dirs
(`.uvil-demo/`, `.uvil-agent-demo/`) were left untouched; every experiment
below used a FRESH state directory under `%TEMP%\kilo\` (a warm state
legitimately reuses cached verdicts — see `corpora/README.md`), so no
experiment is inflated by cache carry-over.

**Platform:** Windows 11, x86_64.

**Pinned tool stack** (fail-loud pins in-repo, ADR 0002 discipline; each
backend hard-errors on a present-but-mismatched tool):

| Tool | Pin | Discovery |
|---|---|---|
| z3 (UVIL's own backend) | `z3-solver==5.1.0.0` (in-process) | `PINNED_Z3 = "5.1.0"` |
| Dafny wrapper | 4.9.0 | pinned wrapper, ADR 0002 |
| Lean (kernel attestation) | `leanprover/lean4:v4.33.1` (elan) | `PINNED_LEAN = "4.33.1"` |
| Pantograph warm pool | `92d4818` | protocol v2 (M5) |
| Isabelle2025 (bundle, Windows x64) | `Isabelle2025` (2025-03-13 build, 951,589,856 bytes) | `PINNED_ISABELLE` |
| Strata (main repo) | `90f211c49f9dcee6e291a9a0b667b382f7c25719` | `PINNED_STRATA_COMMIT` |
| Strata-CLI (the `strata verify` binary) | `83dbf6f` — its `lake-manifest.json` pins Strata at exactly `90f211c4`; `lake build` exit-0 (650 jobs, toolchain v4.29.1) | §4 record |
| Verus | release `0.2026.09.06.8dea4a2` (commit `8dea4a21…`, Windows zip binary — the cargo-build fallback was NOT needed), rust toolchain `1.98.0-x86_64-pc-windows-msvc`, Verus-side z3 `4.16.0` (Verus hard-checks its own z3) | ADR 0009 |
| VeriContest | `HIPREL-Group/VeriContest` @ `b9657edf33b68dbd4992b501967730b30883a04e` | `corpora/vericontest/PROVENANCE.json` |

**Gap list at experiment time: EMPTY.** All three recorded gaps were closed
before the experiments ran (commits `8e74a6f` Isabelle live,
`0ad0a0e` Strata live, `bc865e1` VeriContest harvest), so every experiment
ran against the complete system.

**Reproduction:** every section gives the exact commands. The corpora are
committed (never re-derived at test time); the manifests are byte-stable
(`.gitattributes`), so kernel hashes and expected verdicts replay offline.

---

## §1 X1 — Interchange + backend-invariant verdicts

**Claim tied to:** draft E4 (multi-verifier glue without bespoke pipelines);
§6.1 "fidelity" and "end-to-end: conclusions are backend-invariant".

**Inputs:** `corpora/boogie/` — **562 Boogie files / 641 obligations** after
the Phase-1/2 WP loop-head havoc fix (`vcgen.py`) and unified `program_ref`
obligation identity (`obligation_identity_for`), which separated 50 previously
colliding generated files (originally 512 files / 591 obligations on 2026-09-11),
with expected verdicts verified against the pinned Z3 (`540 discharged /
99 refuted / 2 timeout`).

**Method (exact commands, fresh state each):**

```
uvil corpus verify corpora/boogie
uvil check <512 files>        --state <fresh>/x1-z3-state
uvil check-lean <512 files>   --state <fresh>/x1-lean-state
uvil check-isabelle <512 files> --state <fresh>/x1-isabelle-state
```

(`corpus verify` re-computes every obligation identity against
`expected.json` with no solving.)

**Results:**

- `corpus verify` (re-verified 2026-12-05): **ok — 641 identities match expected.json** (`540 discharged / 99 refuted / 2 timeout`).
- X18 post-fix full-corpus check (2026-12-05): **290 G3** (Lean `--beq` + D1 attested) / **351 G1** across 641 obligations; curated LIA slice (`corpora/lean/expected.json`): **189 attested / 5 semantic-mismatch** across 194 obligations on both Lean and Isabelle.
- Original 2026-09-11 3-way run (pre-Phase-1/2 `512 files / 591 obligations`):
  - z3 arm: **513 discharged / 76 refuted / 2 timeout** (591).
  - Lean arm: **284 discharged / 307 open** — a twin is rendered exactly when
    the obligation encodes inside the omega-provable subset; everything else
    fails loud as a measured semantic-mismatch (I7 + lossy I9).
  - Isabelle arm: **189 discharged / 402 open** (HOL-facing boundary).

Original 2026-09-11 three-way join (per obligation, count):

| z3 | Lean | Isabelle | count |
|---|---|---|---|
| discharged | open | open | 227 |
| discharged | discharged | discharged | 187 |
| discharged | discharged | open | 97 |
| refuted | open | open | 76 |
| timeout | open | open | 2 |
| discharged | open | discharged | 2 |

**Why the claim is correct:** *backend-invariance* means no conclusion ever
contradicts across backends: there is **zero** disagreement of the form
"discharged by one arm, refuted by another" (checked programmatically over
the joined verdicts — 0 of 591). Every ITP attestation (Lean 284, Isabelle
189) sits on a z3-discharged obligation — no backend attests what the solver
refutes, and no failed proof search upgrades anything (the `open` columns).
The two `discharged | open | discharged` rows are a documented *boundary
asymmetry* (2 obligations render inside the HOL boundary but outside
omega's), not a conflict — both boundary encoders are measured downgraders,
and neither silently contradicts the other.

**Limitations:** the ITP twins cover the linear-arith fragment where HOL /
Lean arithmetic and the shared theories provably agree (188-entry curated
slice; the full-corpus twin counts above include generated-family
obligations outside the curated whitelist). Boundary agreement between the
two ITP encoders is enforced by value in `tests/test_isabelle_slice.py`.

---

## §2 X2 — External ingestion + downgrade rate

**Claim tied to:** draft E1's constructive counterpart (externally-authored
artifacts enter through one import, with honest measurement of what does
not survive); §6.1 "guarantee downgrade rate".

**Inputs:** `corpora/external/` — 50 verbatim in-subset + 50 verbatim
out-of-subset sample files from the pinned boogie-org/boogie upstream
checkout (`upstream_commit` `bb44ad35`, **MIT license** recorded in
`PROVENANCE.json`; fetched by `tools/fetch_external.py`, WI-2).

**The full-scan provenance (review weakness #10, answered):** the fetcher
scans EVERY upstream `Test/**/*.bpl` and commits every in-subset file —
the 50 is the importer's honest outcome over the full upstream test set,
NOT a sample cap. `PROVENANCE.json` records the scan (`765 = 50 in-subset +
637 out-of-subset + 78 zero-obligation/import-error`; `fetch_external.py`
now records `zero_obligation_files` and `import_error_files` explicitly):

| scan stage (pinned commit `bb44ad35`) | files |
|---|---|
| scanned (`Test/**/*.bpl`) | 765 |
| in-subset (imports cleanly + yields obligations) — ALL committed | 50 |
| out-of-subset (loud I7 diagnostics) | 637 |
| zero-obligation or unexpected import error (now explicitly logged in fetcher) | 78 |
| out-of-subset sample committed with pinned loud outcomes | 50 (raised from 10, 2026-09-14) |

**Method:** full pipeline re-run over the committed bytes:

```
python tools/gen_external_slice.py
```

(re-import → re-solve with pinned z3 → re-attest with pinned Lean; offline,
committed copies only.)

**Results (re-regenerated 2026-12-05 after `obligation_identity_for`
unification):** **123 obligations from 50 upstream files (123 distinct
`obligation_identities`); 33 Lean-attested twins; 28 semantic-mismatch**
(cross-backend downgrade rate 28/123 ≈ **0.228** [`0.2276`] on
externally-authored Boogie). Before `program_ref` unification, 5 cross-file
`semantic-mismatch` collisions were dropped by key collision (`23/123` /
`0.187` on 2026-09-11). The 50-file out-of-subset remainder pins the
loud-out-of-subset outcomes.

**Why the claim is correct:** externally-authored test programs import
end-to-end through the single Boogie frontend; the downgrade is *measured
per obligation* with the verbatim fragment in the lossy I9 — the honest
headline the draft promises ("UVIL wins not by claiming zero but by
measuring and surfacing it").

**Limitations:** the out-of-subset remainder is a deterministic 50-file
sample (the loud outcomes are part of the corpus); the in-subset selection
is the importer's honest outcome over the full upstream test set (765
files scanned — the full-scan table above).

---

## §3 X3 — Incremental churn benchmark

**Claim tied to:** §6.1 "latency/throughput: incremental check speedup vs.
from-scratch (target: obligation-level cache hit ≥70% on realistic diff
scenarios)"; draft §4.6/P4.

**Inputs:** `corpora/churn/` — 60 degradation-replay scenarios (240 churned
obligations; fixed seed; mutation families documented in
`corpora/README.md`).

**Method:**

```
uvil bench --corpus corpora/churn --state <fresh>/x3-bench-state
```

**Results (fresh, 2026-09-11 — all targets met, exit 0):**

| metric | value | target |
|---|---|---|
| obligations (churned runs) | 240 | — |
| reused | 180 | — |
| recomputed | 60 | — |
| cache-hit rate | **0.750** | ≥ 0.70 |
| no-op control hit rate | **1.000** | == 1.0 |
| churn survival | **0.500** | ≥ 0.30 |
| partition fidelity | **1.000** | == 1.0 |
| downgrade rate | **0.000** | == 0.0 |

**Why the claim is correct:** the thresholds are enforced by the CLI itself
(`bench ok: targets met`); the no-op control at exactly 1.000 and partition
fidelity at exactly 1.000 show the reuse is *exact* (identity-addressed),
not probabilistic; downgrade rate 0.000 means no churned obligation lost a
discharged status.

**Limitations:** the benchmark measures protocol mechanics
(cache-hit/survival) as a degradation replay — not toolchain-evolution
fidelity (documented in the corpus meta).

---

## §4 X4 — Repair-agent experiments

**Claim tied to:** draft E2/E8's constructive counterpart (structured
common-JSON feedback — I6/I7 — is sufficient for repair with no backend
visibility); the M2 exit criterion + WI-4.

**(a) Two-arm repair experiment** (`examples/repair_loop/`, deterministic
stub agents, no LLM/network):

```
python examples/repair_loop/experiment.py
```

Fresh result (2026-09-11): the regenerated `RESULTS.md` is byte-identical
to the committed one —

- **standardized arm: 105/105** (ONE agent, common-JSON feedback, repairing
  z3 refutations AND Boogie-parser failures unchanged) — agent-specific
  code: **13 LoC**;
- **native arm: 105/105** (bespoke per-backend agents over raw z3 models /
  parser text) — backend-specific code: **76 LoC**.

**(b) Real agent loop on the incremental protocol**
(`examples/agent_loop/` — program → import (WP) → `check_incremental` →
common-JSON feedback → agent → repaired program → incremental re-check):

```
python examples/agent_loop/loop.py --state <fresh>/x4-agent-replay-state
```

Fresh result: **`replay ok: feedback and reuse numbers match the committed
transcript`** — iteration 1 cold (`0 reused / 2 recomputed`, the refuted
bug reported as I6 valuation + I7), iteration 2 repaired with
`clamp_ok`'s cached verdict REUSED (1 reused / 1 recomputed) and the
repaired procedure discharged.

**Why the claim is correct:** the agent consumes ONLY the common-JSON view
(`uvil.render.to_common_json` — no backend fields); untouched procedures
keep byte-identical fragments, so their cached verdicts are reused without
a solver call — the P5 claim exercised by a real consumer.

**Limitations:** stub/demo agents are deterministic; the live-LLM arm
(`--live`, OpenAI-compatible endpoint) exists but is env-gated and was not
run (no network in the experiment record).

**(c) Live LLM agent through the Fireworks AI API** (run 2026-09-11, after
(a)/(b) above — the live arm exercised for real, closing the limitation
below it):

```
$env:FIREWORKS_API_KEY = <key>        # fireworks.ai; also the bearer key
$env:UVIL_AGENT_MODEL  = "accounts/fireworks/models/glm-5p3-flash"
python examples/agent_loop/loop.py --live
```

(The committed record: `examples/agent_loop/transcript/transcript_fireworks.json`,
written by the same loop code in a fresh temp state; `meta.agent =
"LLMRepairAgent"`, base URL `https://api.fireworks.ai/inference/v1`.)

Fresh result: **converged in 2 iterations, `final.all_discharged = true`** —
iteration 1 cold (`0 reused / 2 recomputed`; `clamp_step` refuted; the agent
received the I6 valuation `k=1, x=1` + I7 as common JSON) and iteration 2
(`1 reused / 1 recomputed`) with the repaired procedure discharged. The
live model kept `clamp_ok` byte-identical and repaired `clamp_step` by
weakening its post-condition to the true bound (`assert y <= k` →
`assert y <= k + 1`) — a different repair than the demo agent's
saturation-with-original-spec, and a live demonstration that the harness
interface (common-JSON in, complete program out) is model-agnostic: no
backend fields, no network beyond the chat endpoint, one cached-verdict
reuse across the repair boundary.

---

## §5 X5 — Forge orchestration + adapter metrics

**Claim tied to:** draft E4 ("hand-built multi-verifier glue exists but is
pipeline-specific") — the constructive refutation: ONE artifact set, three
backend families, zero bespoke glue.

**(a) Fresh Forge-style walkthrough** (`examples/forge_on_uvil/`, fresh
state; every command from the committed README run verbatim):

1. `uvil init` → workspace.
2. MODEL CHECKING: `uvil check-esbmc examples/forge_on_uvil/clamp.c
   --timeout-s 60` → **violated (bounded C semantics)**, 3 I6 traces, **G0**
   model-checking run record (`verified == 0`; deductive obligations stay
   `open`, and model-checking verdicts never discharge them).
3. DEDUCTION: `uvil check examples/forge_on_uvil/clamp.bpl` → **refuted**
   (I6 valuation witness — the same bug family ESBMC's trace showed).
4. REPAIR: `uvil check examples/forge_on_uvil/clamp_fixed.bpl` →
   **discharged**.
5. TWIN 1: `uvil check-lean examples/forge_on_uvil/clamp_fixed.bpl` →
   **1 kernel-attested** (proof ref printed; offline-replayable via
   `uvil attest <proof-ref>`).
6. TWIN 2: `uvil check-isabelle examples/forge_on_uvil/clamp_fixed.bpl` →
   **1 HOL-attested, 0 measured downgrades**.

The C enters through ESBMC's own frontend (cross-language case), the
Boogie encodings through the same import as every other Boogie input, and
both ITP twins come from the SAME I4 obligations — no per-pipeline
statement translation anywhere.

**(b) Adapter metrics recount** (`docs/adapter-metrics.md`, recounted
2026-12-05 after Phase-1/2 soundness and reliability fixes across adapters):
7 adapters, **7568 LoC** total — boogie 1685, esbmc 1417, lean 1259, smt 950,
isabelle 784, **verus 770 (new, M6)**, strata 703
(was 7142 LoC at M6 completion; 7363 LoC after initial Plan C additions).
Forge ships 3 hand-built pipeline-specific adapters; UVIL costs ≤1 adapter
per backend, each reusable by any pipeline.

**Why the claim is correct:** adding the VeriContest pipeline (X8) cost
ZERO new adapters (it composes the verus import frontend with the existing
SMT backend); adding each backend cost exactly one adapter whose failure
modes are the fail-loud ones.

**Limitations:** the walkthrough is a single-subject demo (clamp with a
real bug) — the adapter-metric claim, not a benchmark claim.

---

## §6 X6 — Soundness invariants

**Claim tied to:** draft §4.4 (soundness architecture); §6.2 risk 1
("semantics mismatch silently produces unsound translations").

**Method:** the targeted invariant suites, run explicitly for the record:

```
pytest tests/test_vcgen.py tests/test_shadows.py tests/test_strength.py \
       tests/test_roundtrip.py tests/test_r2.py tests/test_semmodels.py
```

**Results (fresh, 2026-09-11):** **65 tests, 0 failures, 0 skipped** —

- `test_vcgen.py` (10): WP VCG — initiation/preservation/assert structure,
  sound weakest preconditions (ADR 0008), including the no-upgrade mapping
  for loop-frame obligations;
- `test_shadows.py` + `test_strength.py` + `test_r2.py`: R4 vacuity probes
  per shadow hypothesis and R2 semantic clause-preservation over the
  pinned z3 — `sat`/`unknown` never silently pass;
- `test_roundtrip.py`: D2 round-trip validation on every obligation shape;
- `test_semmodels.py`: the semantics-model registry (why3-memory /
  esbmc-goto / strata-core / aeneas-functional / verus-subset) — every
  import declares its model explicitly.

Additionally (full-suite run, same day): **1377 tests, 0 failures, 19
skipped** (the skips are the documented absent-tool arms), and the schema
byte-identity guard (`tests/test_schemas.py`) stayed green in every commit
of the gap-closing session. Post-X9 re-run (same day, after the X9 runner
and its tests joined): **1375 passed, 19 skipped, 9 deselected** (the
deselected are the `-m slow` corpus-timeout cases; the count movement is
the X9 test additions). Post-X10/X11 re-run (2026-09-13, after the G3/G4
classifier and its tests joined): **1399 passed, 19 skipped, 9 deselected**
(the +24 are the `test_guarantees.py` additions; the schema byte-identity
guard stayed green — no artifact-type or schema change, ADR 0001).
Post-X12–X20 re-run (2026-09-14, after the review-response harnesses
joined): **1449 collected, 0 failures** (exit 0; `test_isabelle_beq.py`
skipped when `UVIL_ISABELLE` was unset). Post-audit Phase-1/2/3/4 re-run (2026-12-05, after all soundness/operational fixes
and regression suites landed, with `UVIL_ISABELLE=C:\Isabelle2025\isabelle.cmd`
and Dafny 4.9.0 / ESBMC v8.5 / Lean 4.33.1 / Z3 5.1.0 live): **1,539 passed,
0 failures, 12 skipped, 9 deselected (`-m slow`), 48 snapshots passed**
(default suite), plus **`-m slow` 9 passed, 0 failures, 1 snapshot passed**
(live batched Isabelle2025 slice, Lean slice, corpus, failures, strength),
`ruff check src tests` clean, `ruff format --check src tests` (126 files),
`mypy src` clean (78 source files), and `uvil corpus verify` clean on
`corpora/boogie` (641) and `corpora/boogie_ext` (671). The schema byte-identity
guard stayed green throughout (ADR 0001).

**Why the claim is correct:** the no-upgrade invariant is enforced at the
single verdict-mapping points (`isabelle_status`, `lean_status`,
`verdict_status`): failed/timeout/unknown never discharge and never refute;
model-checking verdicts never upgrade deductive obligations; vacuity,
strength, and round-trip evidence travels with the artifacts.

---

## §7 X7 — Offline attestation replay

**Claim tied to:** draft §4.4/§4.5 (kernel attestations are
offline-replayable; ledger trust); R1.

**Method + result (fresh, 2026-09-11):**

```
uvil attest corpora/lean/uvil_obl_009401ec0ccf.lean \
    --expect-hash 49dd72f5ec8f3099edea3e90cefb6201c0d2e34eb08b64d82c844fe216db2cdd \
    --state <fresh>/x7-attest-state
```

→ `kernel exit-0: ok`, `kernel hash match: ok` — "attestation verified; the
pinned kernel accepts this proof file offline" (leanprover/lean4:v4.33.1;
no UVIL code participates in the verification itself).

The Isabelle counterpart is the committed slow-suite record: one batched
`isabelle build` over ALL **189** committed twins in the regenerated
**194**-obligation slice (5 measured semantic-mismatch) exits 0, and the
offline digest replay verifies every recorded `kernel_hash` against the
committed bytes (`pytest -m slow tests/test_isabelle_slice.py`, verified
live 2026-12-05).

**Why the claim is correct:** the recorded hash is over the exact committed
bytes + version id; anyone with the pinned toolchain replays the verdict
offline — no UVIL, no network, no solver.

**Limitations:** replay requires the pinned toolchain on the replaying
machine (that is the pin's point); the X7 command demonstrates one entry,
the committed suites verify every entry.

---

## §8 X8 — VeriContest backend-invariance

> **Scope note (2026-09-13):** this run is **scoped out of the paper
> submission** — the experiment section was removed in revision; the paper's
> Limitations cite it as the fragment-boundary record (100 tasks, downgrade
> 1.000, native-Verus-verified). Everything below remains the committed
> record.

**Claim tied to:** §6.1 "end-to-end: verified-code benchmarks
(VeriContest-style stages) run through UVIL with backend-swapped
verifiers, measuring that conclusions are backend-invariant"; ADR 0009.

**Inputs:** `corpora/vericontest/` — 100 upstream task dirs (first 100
leetcode tasks in stable-id order) copied verbatim from
`HIPREL-Group/VeriContest` @ `b9657edf` (CC BY 4.0), + 6 UVIL-authored
in-subset harnesses (4 safe + 2 refutable, one fn per file).

**Method:**

```
python tools/fetch_vericontest.py      # verbatim fetch + PROVENANCE.json
python tools/gen_vericontest_slice.py  # import scan + native arm + z3 arm
pytest tests/test_vericontest.py       # offline import replay
```

**Results (fresh, 2026-09-11 — 106 real native Verus runs of the pinned
release, 106 import scans, 6 z3 re-dispatches):**

- **Ground truth (native arm):** 98 verified / 7 failed / 1
  unsupported-locally — per-task exit codes + verbatim
  `verification results::` lines recorded in `expected.json` (run records,
  never I5 proofs).
- **The honest headline (import arm):** ALL 100 sampled upstream tasks are
  out of the scalar-contract import subset — **downgrade rate 1.000**
  (every upstream proof is Seq/quantifier/loop/struct-shaped; each fails
  loud as I7 `semantic-mismatch` with the verbatim fragment). The same
  measurement holds over the full benchmark: all 1007 upstream
  `verified.rs` files were scanned at fetch time — none in-subset.
- **Construct decomposition of the 1.000** (regex scan of the 100 committed
  upstream `verified.rs`, 2026-09-11, recorded for the paper's §8
  mechanism): struct/field accesses in **100/100** files, while-loops
  **91/100**, quantifiers (forall/exists) **88/100**, ghost proof
  functions **82/100**, `Seq<...>` **75/100** — the union is 100/100, which
  is WHY the rate is 1.000: every task uses at least one construct the
  scalar-contract fragment does not model. This decomposition is the
  adapter roadmap: sequence + quantifier support faces the largest
  rescuable set.
- **Backend-invariance (the comparison):** native Verus vs UVIL z3 on the
  in-subset harnesses: **6/6 agreement** — 4× verified/discharged,
  2× failed/refuted; zero disagreements (a disagreement would be a finding
  recorded in `meta.disagreements`, which is empty).
- The re-run is deterministic: `pytest tests/test_vericontest.py` — 8
  passed; the fresh regeneration is byte-identical (`git status` clean).

**Why the claim is correct:** the comparison protocol never lets the
vendor's verdict (or its z3 4.16) contaminate UVIL's: the import arm
re-dispatches the shared-subset sequents through UVIL's OWN pinned z3
(5.1.0) under the unbounded-Int harness abstraction (`model:verus-subset.v1`
— the ESBMC precedent), and the native verdict is the COMPARED arm, not a
guarantee. The measured downgrade rate is the §6.1 honest-headline metric
doing exactly its job.

**Limitations (stated in the draft's spirit):** VeriContest is a SLICE:
100 of 946+ tasks, not all; the in-subset agreement set is carried by the
authored harnesses (the upstream in-subset set is empty — competitive-
programming proofs are loop/sequence-shaped, which is precisely the
fragment where a scalar-contract layer must honestly report a downgrade
rather than claim invariance); the harness abstraction is unbounded-Int —
bounded machine semantics are intentionally not modeled.

---

## §9 Claim → experiment matrix

| Draft claim (§3 / §6.1) | Experiment | Where the number lives |
|---|---|---|
| E1 translation collapse (the problem) — constructive counterpart: one import, measured downgrades | X2 | §2: 123 obligations, 33 attested, 28 mismatch (`0.228`) after `program_ref` unification (`23` / `0.187` pre-fix) |
| E2 siloed proofs — common-JSON feedback suffices for repair | X4a/X9a | §4: 105/105 standardized (13 LoC) vs native (76 LoC) stubs; §11: live LLM 102/105 BOTH arms, 100% claim-preserving |
| E3 single-backend agents — one consumer, many backends unchanged | X4a/X5/X9b | §4/§5: same agent interface across z3 + parser backends; walkthrough over 4 backend families; §11: same interface across 3 LLMs |
| E4 pipeline-specific glue — zero bespoke glue in UVIL | X1/X5 | §1: 3-way verdict join, 0 disagreements; §5: 7 adapters / **7568 LoC** |
| E5 IR unification feasibility | X1/X3 | §1: **641** regenerated obligations (`591` pre-fix) across 3 backends from one import; §3: exact reuse |
| E6 vendor-lowered layers — vendor-TCB caveat made explicit | X8 (+ §4 strata record) | §8: native arm is the compared arm; opaque I5 with `independent=False` |
| E7 proof-checking cost shapes agent search | X3/X4b | §3: cache-hit 0.750, control 1.000; §4b: reuse in a real loop |
| E8 type-checking ≠ semantic equivalence (BEq/R2) | X6 | §6: 65/65 (strength/shadows/roundtrip suites) |
| §6.1 fidelity (kernel-attested acceptance) | X1/X7 | §1/§13/§22: 290 Lean G3 (full) + 189/189 Lean & Isabelle curated slice; §7: offline replay ok |
| §6.1 coverage (audit-driven) | X2/X8 | externally-authored + benchmark artifacts enter through one import each |
| §6.1 guarantee downgrade rate (the honest headline) | X1/X2/X8 | §1: boundary-driven; §2: **0.228** external (`0.187` pre-fix); §8: 1.000 VeriContest (measured, never hidden) |
| §6.1 latency/throughput (cache ≥70%) | X3 | §3: 0.750, targets met |
| §6.1 end-to-end backend-invariance | X1/X8 | §1: 0 hard disagreements; §8: 6/6 on the VeriContest slice |
| AI-facing surface: live LLM repair through the harness, one interface | X9 | §11: 102/105 both arms (glm-5p3-flash), 100% claim-preserving; 3 models / one interface; standardization cost +36% prompt tok |
| §6.1 guarantee chain integrity (G3: every Lean-attested obligation's full chain sound) | X10/X18 | §12/§22: **290 G3 / 351 G1** on full 641-obligation corpus (non-circular scope: G4 withheld); zero G3 over a lossy boundary |
| §6.1 fragment-conditional completeness (G4 over the constructive scope) | X11/X18 | §13/§22: G4 **emitted** on the regenerated 194-entry curated LIA slice (**189 G3 / 5 G1**, CLI-enforced) |

*(2026-09-13: the VeriContest run X8 is scoped out of the paper submission —
the paper's experiments report X1–X7 and X9, with X8 cited in the paper's
Limitations as the fragment-boundary record. The matrix above is the
repository-level claim map, updated 2026-12-05 for Phase-1/2 fixes.)*

*(2026-09-14: the review-response record extends the map — X12 cross-
platform replay (§14), X9c multi-seed protocol (§15), X17 scaling path
(§16), X13 naive baseline (§17), X9d fix quality (§18), X14 transfer
(§19), X15 ablations (§20), X16 bespoke baselines (§21), X18 verified
classification (§22), X20 fragment extension (§23), X22 Dafny 4.9.0 &
upstream breakdown (§24); X19 (twins-vs-translation harness) is recorded in
`examples/twins_vs_translation/RESULTS.md`.)*

## §10 What UVIL does NOT claim

- **No cross-logic proof portability.** The twins are statement-level
  renders of the SAME sequent within the fragment where the systems
  provably agree; no proof term is translated between kernels (ITPEval's
  5.2% is the baseline being responded to, not a promise made).
- **VeriContest is a slice, not all 946.** The measured downgrade rate
  (1.000 on the upstream sample) is the claim: the benchmark's proofs are
  out of the scalar-contract fragment, and UVIL says so loudly instead of
  forcing them through. The 6/6 in-subset agreement number comes from the
  authored harnesses and must not be read as "UVIL verifies competitive
  programming".
- **Windows-only local execution (CI replay workflow pending push).** Every
  experiment ran on one Windows 11 x86_64 machine; no cross-platform
  execution has yet run remotely because the ubuntu `replay` job defined in
  `UVIL/.github/workflows/ci.yml` (§14) awaits pushing to GitHub.
- **Model-checking and vendor verdicts are run records, not guarantees.**
  ESBMC traces and Strata/Verus native verdicts never discharge, refute,
  or upgrade anything deductive (G-classes keep the ledger honest).
- **Single-host benchmark environment.** Baseline runs executed 2026-09-11 on
  the §0 stack, with post-audit fixes, corpus regenerations, and certified
  re-runs executed on 2026-12-05 on the same Windows host.
- **Live-LLM results are single-provider, single-run.** X9 used one
  provider (Fireworks AI), three models, temperature 0, one host/evening;
  temperature 0 is not a determinism guarantee (one entry flipped between
  runs — §11 note 2), success is the mechanical loop criterion over
  repair-shaped rewrites (weakened claims / subset re-encodings), not
  semantic fix quality, and the standardized-vs-native token/latency costs
  are one model's numbers, not a landscape claim.

---

## §11 X9 — Live LLM repair agents (Fireworks AI)

**Claim tied to:** E2's agent-facing form (common-JSON feedback suffices for
repair) measured with a REAL model instead of stubs; the M2 exit criterion
under live-LLM load; model portability of the single agent interface.

**Setup (all runs 2026-09-11, evening, after §4):**

- Provider: **Fireworks AI** (`https://api.fireworks.ai/inference/v1`,
  OpenAI-compatible), key via `FIREWORKS_API_KEY`, resolution through
  `examples/agent_loop/agent.py` `make_live_agent()`.
- Harness: `examples/repair_loop/harness.py` `run_loop` UNCHANGED — the same
  `RepairAgent` protocol the stubs implement; the live agent
  (`examples/repair_loop/llm_agents.py`) bridges it to the chat endpoint:
  one JSON object in (program + feedback), the complete repaired program
  out (markdown fences stripped), temperature 0, max_tokens 8192, transport
  retries with backoff, ≤3 loop iterations (≤3 LLM calls per entry).
- Raw records (checkpointed JSONL, one line per entry, committed):
  `examples/repair_loop/llm_runs/`. Summaries: `*-summary.json` via
  `llm_summarize.py`.

**(a) X9a — two-arm live repair, glm-5p3-flash, 105 entries** (the SAME
subset as the stub experiment: 30 generated wrong-constant z3 refutations +
75 parse-corpus entries; `parse-stray` stays out of scope, same reason):

```
python examples/repair_loop/llm_experiment.py --arm standardized \
    --out examples/repair_loop/llm_runs/x9a-standardized.jsonl
python examples/repair_loop/llm_experiment.py --arm native \
    --out examples/repair_loop/llm_runs/x9a-native.jsonl
```

| family | n | standardized | native |
|---|---|---|---|
| wrong-constant | 30 | 30 | 30 |
| parse-call | 20 | 20 | 20 |
| parse-if | 20 | 20 | 20 |
| parse-uninterp | 15 | 15 | 15 |
| parse-type | 20 | 17 | 17 |
| **total** | **105** | **102** | **102** |

- **Both arms converge to 102/105 (97.1%),** identical per-family totals —
  the standardized common-JSON interface loses NOTHING in repair success
  vs raw backend text for this model (the failed ENTRIES differ: only
  `parse-type_019` fails both arms; the arms disagree on 4 singletons).
- **Every successful repair is claim-preserving** (the final source still
  contains an assert): 102/102 both arms — the loop's "de-scoped" exit
  (claim deleted) never fired.
- **Cost of standardization, measured:** 41,225 vs 30,402 prompt tokens
  (+36%) and 19.96 vs 11.98 s/call (+67%) — common JSON is more verbose
  than raw text; that is the entire price of provenance-carrying feedback.
- Failures concentrate in `parse-type` (the model must eliminate type
  declarations to enter the subset): 3 standardized (token-cap give-ups at
  8192), 3 native (2 harness fixed-points + 1 cap).

**(b) X9b — model portability, standardized arm, 30-entry fixed subset**
(10 wrong-constant + 5 per parse family; identical protocol per model):

| model | successes /30 | prompt tok | completion tok | s/call |
|---|---|---|---|---|
| glm-5p3-flash | **30** | 11,567 | 27,043 | 10.26 |
| deepseek-v4-flash-0731 | **23** | 11,908 | 80,464 | 17.62 |
| gpt-oss-120b | **30** | 14,077 | 10,566 | 2.88 |

- The SAME one-agent interface (zero per-model code) served all three
  models; two of three repair 100% of the subset. deepseek-v4-flash's 7
  failures are ALL token-cap give-ups (its reasoning verbosity exhausts
  8192 completion tokens on 7/30 entries — completion tokens **7.6×** gpt-oss's).
- gpt-oss-120b is the efficiency outlier: 30/30 at 2.88 s/call and the
  fewest completion tokens (concise repairs, no rambling).

**Protocol honesty notes:**

1. An initial pass ran at max_tokens 4096 with no transport retry backoff;
   it produced 24 rate-limit/transport give-ups (standardized) and 10
   token-cap give-ups (native). Failed entries were pruned and re-run at
   8192 + backoff, SYMMETRICALLY in both arms; the committed JSONLs hold
   only final-protocol records.
2. temperature 0 is not a determinism guarantee: `parse-type_004`
   discharged in X9b (3,386 completion tokens) but capped in X9a's re-run
   — same model, same prompt. Single-run numbers, reported as measured.
3. Success is the harness's mechanical criterion (parses + all obligations
   discharged); repairs are repair-shaped rewrites (weakened claims,
   subset-conforming re-encodings), NOT semantic bug fixes — the corpus
   entries are refuted by construction. The claim-preservation check (no
   success via claim deletion) is reported above.
4. One provider (Fireworks AI), three models, one host, one evening —
   the same single-host scope as the rest of the record.

**Why the claim is correct:** the harness consumed only
`uvil.render.to_common_json` output (standardized arm) — no backend fields —
and the loop verdicts came from UVIL's own pinned z3 import/check path. The
live model needed zero per-family code beyond the prompt; the X4a
interface-uniformity result survives contact with a real LLM.

---

## §12 X10 — Chain integrity / G3 over the boogie corpus

**Claim tied to:** §6.1 guarantee-chain integrity (every Lean-attested
obligation's full evidence chain — kernel attestation, BEq faithfulness,
lossless SMT boundary, live D1 translator evidence — is sound and
machine-accounted); ADR 0011's G3 rule. This experiment became possible when
the G3/G4 classifier (`check/guarantees.py`) landed (ADR 0011 supersedes
ADR 0006's M5+ scheduling).

**Inputs:** `corpora/boogie/` — the regenerated **562 files / 641 obligations**
under unified `program_ref` obligation identity and WP loop-head havoc (originally
512 files / 591 obligations on 2026-09-11/13); the pinned stack of §0; a FRESH
state directory (no cache carry-over).

**Method (exact commands, fresh state 2026-09-13):**

```
uvil corpus verify corpora/boogie
uvil record-translator  --state <fresh>/x10-state
uvil check <512 files>  --discipline roundtrip --state <fresh>/x10-state
uvil check-lean <512 files> --beq             --state <fresh>/x10-state
uvil guarantees --emit --json                 --state <fresh>/x10-state
uvil ledger verify                            --state <fresh>/x10-state
```

(`record-translator` records the D1 kernel-checked I9 + G1 entry over
`lean/UVIL/Core.lean` — G3 condition 4 requires it; `check-lean --beq` is
the newly unlocked CLI path to G2 evidence.)

**Results (re-run post-Phase-1/2 on 2026-12-05 via X18 `run_x18.py`, with
2026-09-13 pre-fix baseline noted):**

- `corpus verify`: **ok — 641 identities match expected.json** (`540 discharged /
  99 refuted / 2 timeout`).
- **2026-12-05 certified classification (`x18-state-full`, non-circular `in_scope`):**
  **G1=351, G3=290** over **641** obligations (**G4 withheld**, since non-BEq /
  refuted / timeout obligations inside the constructive scope block G4).
  Zero G3 obligations carry a lossy/unverified/shadow-validated I9 — condition 3
  of the G3 rule is enforced per obligation by the classifier and pinned by tests
  (`tests/test_guarantees.py`).
- *(Pre-Phase-1/2 2026-09-13 run on 512 files / 591 obligations: SMT 513/76/2,
  Lean 284 attested / BEq, G0=0, G1=307, G3=284, G4 emitted under the former
  `beq_ok`-coupled scope definition removed in S6.)*
- **Negative control:** the 50-file out-of-subset external sample
  (`corpora/external/upstream_out/`) fails loud at import (I7 parse
  diagnostics, exit 1 — these are the corpus's loud outcomes by design); the
  classified state contains zero obligations, zero G3, and G4 is withheld
  ("empty scope"). Nothing out-of-subset reaches G3.

**Why the claim is correct:** the classifier is offline and deterministic —
it re-derives every class from the CAS + ledger + pure encoder guards (no
solver, no kernel), and refuses any class above the earned one (R1;
`verify()` catches retroactive upgrades on the hash chain). The honest
framing (from `adapters/lean/beq.py`'s own docstring, stated wherever the
number is used): M3's generated statements pass BEq **by construction**, so
X10's 1.000 validates the *plumbing and chain accounting* — the probe's
real target (hand-written / LLM-translated statements) is future work.

**Limitations:** single-host, single-day run on the §0 stack; the G3 rule's
D1 condition compares recorded vs recomputed Core.lean hashes (drift
detection without recompilation — the live recompile path is the `slow`
test); the G4 over this corpus is fragment-conditional (constructive LIA
scope), NOT a completeness claim over the full fragment space.

---

## §13 X11 — Fragment completeness / G4 over the curated LIA slice

**Claim tied to:** §6.1 coverage made precise (the completeness blind spot
explicitly narrowed, and the narrowing measured); draft §4.5's G4 row as
amended by ADR 0011 (fragment-conditional completeness, not unconditional).

**Inputs:** the regenerated curated **194-entry** whitelist
(`corpora/lean/expected.json`, families `arith-comm, divmod, minmax,
abs-bound` — **189 Lean-attested + 5 measured semantic-mismatch**) and the
**186** Boogie files it references (originally 188 entries / 180 files before
`program_ref` identity unification separated 6 previously colliding entries);
FRESH state directory.

**Method (exact commands, fresh state 2026-09-13):**

```
uvil check <180 whitelist files> --discipline roundtrip --state <fresh>/x11-state
uvil check-lean <180 whitelist files> --beq             --state <fresh>/x11-state
uvil record-translator                                  --state <fresh>/x11-state
uvil guarantees --emit --scope-manifest corpora/lean/expected.json --json \
                                                --state <fresh>/x11-state
uvil ledger verify                              --state <fresh>/x11-state
```

(The manifest resolves obligation identities → canonical artifact refs by
deterministic re-import — the same discipline as `uvil corpus verify` — and
restricts the G4 scope to the whitelist.)

**Results (re-run 2026-12-05 via X18 `run_x18.py`, with 2026-09-13 baseline noted):**

- Priming (`corpora/lean/expected.json`, 194 obligations across 186 files):
  **189 Lean-attested / 5 semantic-mismatch** (`downgrade_rate = 0.6407`
  relative to full-slice denominator); Isabelle slice (`corpora/isabelle/expected.json`)
  reproduces **189 attested / 5 semantic-mismatch** identically.
- **2026-12-05 certified classification (`x18-state-slice`):** **G1=5, G3=189**;
  **G4 emitted** over the manifest scope (the 5 semantic-mismatch entries are
  outside the constructive guard and classify `G1`; every discharged
  in-scope obligation reaches `G3`).
- *(Pre-Phase-1/2 2026-09-13 run: 188 obligations / 180 files -> `G1=5, G3=183`,
  `|S|=183`, `G4 emitted`, `ledger verify: 187 entries`.)*
- **The blind-spot complement:** in-state complement **5/194** (measured
  semantic-mismatch entries); full-corpus G1 complement **351/641**.
- **Timeout pre-flight:** the corpus's 2 z3-timeout obligations and the
  intentional timeout family sit outside the constructive guard; had one fallen
  inside, `G4` would be withheld naming the blocking obligation.

**Why the claim is correct:** G4's scope is *constructive membership* —
decidable by pure code (`to_lean_theorem` + `encode_assertions` guards,
plus the recorded lossless/faithfulness boundary evidence) — so the
completeness claim is exactly "every obligation the constructive guard
admits was decided, and every discharged one carries the full
kernel-anchored chain". The guard is recorded in the G4 attestation, not
argued; the complement is machine-counted, not hand-waved. The same BEq
by-construction caveat as §12 applies.

**Limitations:** the curated slice is LIA-only by construction; G4 is
fragment-conditional completeness under the corpus budgets (LIA is
decidable, but the recorded budgets are finite); the Isabelle chain is
excluded — no HOL BEq analogue yet (ADR 0011 names it as the next step for
the guarantee chain); single-host, single-day run on the §0 stack.

---

## §14 X12 — Cross-platform replay

> **Status: Windows half `[fast run, in-session]` (2026-09-14); ubuntu CI
> half `[ready-to-run: push to GitHub]` — the `replay` job in
> `UVIL/.github/workflows/ci.yml` produces it on the next CI run.**

**Claim tied to:** §10's non-claim "**Windows-only runs**" — this experiment
is the mechanism that retires it: the committed corpora + manifests + hash
chain are verified OFFLINE on a second OS by a CI job with no verification
backends installed.

**Design (PLAN_A_BREADTH.md A1):** a backend-free `replay` job
(ubuntu-latest, py 3.12) in the existing CI matrix. Every step is
skip-if-absent in the ADR 0002 sense; z3 arrives from the pip dev deps
(in-process, pinned `5.1.0`), Lean/Isabelle/ESBMC are NOT installed and
NOT needed:

```
uvil corpus verify corpora/boogie
pytest tests/test_external.py          # external in-subset offline replay
pytest tests/test_schemas.py           # schema byte-identity guard
uvil attest corpora/lean/uvil_obl_009401ec0ccf.lean \
    --expect-hash 49dd72f5ec8f3099edea3e90cefb6201c0d2e34eb08b64d82c844fe216db2cdd \
    --state <fresh>/x12-replay
uvil init --state <fresh>/x12-replay
uvil check corpora/boogie/arith_identities.bpl --state <fresh>/x12-replay
uvil ledger verify --state <fresh>/x12-replay
```

**Results (Windows 11 half, fresh state, 2026-09-14):**

- `corpus verify corpora/boogie`: **ok — 641 identities match expected.json** (re-verified 2026-12-05; was 591 pre-fix).
- `test_external.py` + `test_schemas.py`: **119 passed** (byte-identical
  manifests + schemas on this platform).
- `attest`: **kernel exit-0 ok / kernel hash match ok** (leanprover/lean4:
  v4.33.1) — "attestation verified; the pinned kernel accepts this proof
  file offline".
- `ledger verify` over the freshly seeded state (3-obligation check):
  **ok — 1 entry, chain verified**.

**Ubuntu CI half:** the same job definition runs on ubuntu-latest; the
green run on the next push is the recorded cross-platform result
(`[ready-to-run: git push, then record the replay-job run URL + result
here]`). The `attest` step skips cleanly (exit 0) if elan is absent on the
runner — the corpus/schema/ledger steps carry the replay independently.

**Why the claim is correct:** every replayed artifact is committed bytes
(byte-stable manifests via `.gitattributes`); the recomputed identities,
kernel hashes, and ledger chain are pure functions of those bytes + the
pinned toolchain — so agreement across OSes is the cross-platform claim,
measured rather than assumed.

**Limitations:** the job proves OFFLINE replayability on a second OS
(identities, schemas, hashes, chain), not solver/kernel *behavioral*
equivalence across platforms (the pinned z3 is the same wheel; the pinned
Lean toolchain is the same download — noted, not re-argued).

---

## §15 X9c — Paired statistics & item-clustered evaluation protocol

> **Status: Offline paired McNemar & item-level Wilson 95% CIs computed
> `[fast run, in-session]` (2026-12-05); 5× multi-seed reruns on the toy
> 105-entry corpus deferred (no live API calls).**

**Claim tied to:** §10's non-claim "**Live-LLM results are single-provider,
single-run**" and review weakness #5 (statistical uncertainty).

**Statistical method fix (`examples/repair_loop/llm_stats.py`):**
Pooling $K$ repeated runs over the *same* $N$ items into $K \cdot N$ i.i.d.
binomial trials is pseudoreplication (artificially shrinks CIs by
$\sim\sqrt{K}$). `llm_stats.py` implements Evan Miller's (2024) Law of Total
Variance clustered over unique items ($\widehat{\text{SE}} = \sqrt{s_{\text{between}}^2 / N}$),
item-level Wilson 95% score intervals over $N$ items, and **exact two-sided
McNemar's test** (`--paired`) for comparing two arms on shared items
(regression-tested in `tests/test_llm_stats.py`).

**Offline paired & item-level results on committed X9a/X9b (2026-12-05):**

```
python examples/repair_loop/llm_stats.py --paired `
    examples/repair_loop/llm_runs/x9a-standardized.jsonl `
    examples/repair_loop/llm_runs/x9a-native.jsonl `
    --out examples/repair_loop/llm_runs/x9a-paired-stats.json
```

| run / comparison | rate | item-level Wilson 95% CI | paired McNemar / notes |
|---|---|---|---|
| X9a standardized (`glm-5p3-flash`, $n=105$) | 102/105 (0.971) | `[0.9193, 0.9902]` | both pass: 100, both fail: 1 |
| X9a native (`glm-5p3-flash`, $n=105$) | 102/105 (0.971) | `[0.9193, 0.9902]` | discordant: 2 std-only, 2 native-only |
| X9a paired difference $\Delta$ | `+0.0000` | `[-0.0373, 0.0373]` | **McNemar exact $p = 1.000$** |
| X9b `glm-5p3-flash` ($n=30$) | 30/30 (1.000) | `[0.8865, 1.0000]` | 100% on 30-entry subset |
| X9b `gpt-oss-120b` ($n=30$) | 30/30 (1.000) | `[0.8865, 1.0000]` | 100% on 30-entry subset |
| X9b `deepseek-v4-flash` ($n=30$) | 23/30 (0.767) | `[0.5914, 0.8821]` | 7 token-cap give-ups |

**Statistical power & equivalence note:** With only 4 discordant pairs
(2 standardized-only, 2 native-only), the minimum achievable two-sided exact
McNemar p-value (at a 4–0 split) is $2 \cdot (0.5)^4 = 0.125 > 0.05$, so the
test has zero statistical power at $\alpha = 0.05$ to detect subtle arm
differences; equivalence between arms is therefore framed quantitatively by the
paired difference $\Delta = +0.0000$ and 95% CI $[-0.0373, 0.0373]$.

**Note on multi-seed reruns:** Because X9a is already near ceiling (97.1%) and
X9d shows 0/102 true semantic fixes on the refuted-by-construction corpus,
running 5× repeated seeds on that toy corpus is deferred in favor of a future
spec-preserving multi-backend repair benchmark (Boogie/Z3 + C/ESBMC).

---

## §16 X17 — Infrastructure scaling microbenchmark (replaces 5× ITP cloning)

> **Status: `[fast run, in-session]` (2026-12-05)** — deterministic local
> scaling benchmark in `examples/scaling_bench/experiment.py` (no repo state
> clutter; explicitly measures systems scalability, not semantic breadth).

**Claim tied to:** §10's size honesty (641 obligations is modest) — measures
how UVIL's core operations (import, obligation identity, Merkle root, and
`Certificates.lean` kernel verification) scale across 1×, 2×, and 4× corpus
sizes without claiming synthetic template cloning adds semantic diversity.

**Results (fresh, 2026-12-05; `examples/scaling_bench/RESULTS.md`):**

| scale | files | obligations | import + identity (s) | merkle root (ms) |
|---|---|---|---|---|
| 1× | 562 | 641 | 0.319 | 3.082 |
| 2× | 1101 | 1240 | 0.521 | 3.508 |
| 4× | 2179 | 2438 | 1.586 | 7.704 |

| `Certificates.lean` (`verifyCertificate` + `decide`) obligations | status | Lean kernel compile (s) |
|---|---|---|
| 100 | attested | 1.66 |
| 250 | attested | 3.48 |
| 591 | attested | 12.49 |
| 1070 | attested | 36.38 |

**Why the claim is correct:** Python import + identity hashing scales roughly
linearly (`1.586 s` at 2,438 obligations) and Merkle hashing stays sub-10 ms
(`7.704 ms`), while Lean 4 kernel `decide` compilation scales superlinearly
(`1.66 s` at 100 → `36.38 s` at 1,070 obligations) — establishing a real,
measured operational envelope for per-state certificate checking. Note that
the `1×` benchmark count (`562` files / `641` obligations) now matches the
committed `corpora/boogie/expected.json` count exactly.

---

## §17 X13 — Naive baseline (the status-quo comparison)

> **Status: [fast run, in-session] (2026-09-14)** — deterministic, z3
> in-process; commands and committed results in
> `examples/naive_baseline/` (RESULTS.md regenerated byte-stable).

**Claim tied to:** the honest-headline framing (is 0.187 good?) — answered
by building the obvious baseline and measuring what it silently misses
(review weaknesses #1/#3).

**Design (PLAN_B_BASELINES.md B1):** `examples/naive_baseline/naive.py` —
same import frontend, same pinned z3, same budgets as UVIL, differing ONLY
in the three design choices: per-procedure-NAME identity (ADR 0008's
documented hazard), no fail-loud boundary (solver rejections become bare
"unproven"), no downgrade accounting.

**Method:**

```
python examples/naive_baseline/experiment.py
```

**Results (re-run 2026-12-05 over regenerated corpora; `examples/naive_baseline/RESULTS.md`):**
over `corpora/boogie` (641 obligations) + `corpora/external/upstream` (123):

**Arm 1 — global per-procedure-name identity:**

| corpus | obligations | naive proven | reused (proven) | reused (non-proven) | refuted/unproven |
|---|---|---|---|---|---|
| boogie | 641 | 61 | 575 | 0 | 5 |
| upstream | 123 | 18 | 49 | 27 | 29 |
| **total** | **764** | **79** | **624** | **27** | **34** |

- **Reported success (global-proc): 703/764 (0.920). Reported downgrades: 0** —
  there is no accounting to report them with; UVIL's measured **0.228**
  (`28/123`) on the external slice is not a weakness UVIL has, it is a
  weakness the naive pipeline cannot SEE.
- **Unsound verdict reuse under global per-procedure identity: 624 same-name
  collisions serving stale `proven` (624 checked), of which 105 served a
  non-discharged obligation** (scored 1:1 per `(file_tag, proc_name, obl_idx)`
  against the honest Z3 verdict).
- **Arm 2 — per-file `(file, proc.name)` identity (multi-VC loop collision check):**
  **reported success 615/764 (0.805)**, **89** stale `proven` serves across
  same-file loop VCs (**89 checked, 7 unsound reuses**).
- UVIL's sequent-identity cache over the same corpora: **0 stale verdicts**
  (identity includes the canonical sequent; X3's fidelity target enforces it per
  scenario).

**Why the claim is correct:** both arms run the SAME pinned z3 on the SAME
imported obligations; the only difference is the identity key and fail-loud /
downgrade accounting — so the **105** unsound reuses (global-proc), **7**
same-file loop-VC unsound reuses (`file-proc`), and **34** silent unprovens are
attributable directly to those design choices.

**Limitations:** the naive pipeline is intentionally weak ONLY in the three
dimensions named (its z3 is identical to UVIL's); LoC/maintenance costs are
not measured here (the X16 comparison covers the pipeline-glue axis).

---

## §18 X9d — Semantic fix quality of the live-LLM repairs

> **Status: [fast run, in-session] (2026-09-14)** — offline over the
> committed X9a/X9b JSONLs (no network).

**Claim tied to:** §11's honesty note 3 ("success is the mechanical loop
criterion … NOT semantic fix quality") — the distinction is now MEASURED
(review weakness #2).

**Design (PLAN_B_BASELINES.md B2):** `examples/repair_loop/fix_quality.py`
post-pass over `llm_runs/*.jsonl` (every record carries `final_source`):

- wrong-constant: the ORIGINAL claim is re-verified against the repaired
  program's context with the pinned z3 → `true-fix` (only when
  `_context_satisfiable` confirms the repaired context is non-vacuous and the
  original claim holds under it) / `claim-weakened` / `invalid`;
- parse families: mechanical claim-text comparison (the documented proxy —
  the original does not parse, so no sequent exists) → `equivalent
  re-encoding` / `weakened` / `invalid`.

```
python examples/repair_loop/fix_quality.py        # all committed runs
python examples/repair_loop/llm_experiment.py --quality --out <jsonl>
```

**Results (fresh, 2026-09-14; committed to `llm_runs/x9d-fix-quality.json`):**

| run | true-fix | claim-weakened | equiv re-encoding | weakened | invalid | loop-fail |
|---|---|---|---|---|---|---|
| x9a-standardized (105) | 0 | 30 | 63 | 9 | 0 | 3 |
| x9a-native (105) | 0 | 30 | 56 | 16 | 0 | 3 |
| x9b-glm5p3-flash (30) | 0 | 10 | 15 | 5 | 0 | 0 |
| x9b-deepseek-v4-flash (30) | 0 | 8 | 9 | 6 | 0 | 7 |
| x9b-gpt-oss-120b (30) | 0 | 10 | 13 | 7 | 0 | 0 |

- **Every loop success is a claim-weakening or an equivalent re-encoding —
  zero true fixes, zero invalids among successes**: exactly the §11 note-3
  statement, now per-entry and machine-counted. For the
  refuted-by-construction corpus this is the CORRECT behavior: the honest
  repair of a false claim is a weaker true claim.
- The standardized and native arms agree on the wrong-constant family
  (30/30 claim-weakened each) and differ in parse-family rewrite style
  (63 vs 56 equivalent; 9 vs 16 weakened) — the interface, not the model,
  does not change fix QUALITY.

**Why the claim is correct:** the wrong-constant classification re-runs
the pinned z3 on the ORIGINAL claim under the repaired context (no LLM in
the scoring loop; `_context_satisfiable` confirms 0 vacuous-context
`true-fix` false positives); parse-family classification is textual
(documented proxy) because the original programs have no parseable sequent.

**Limitations:** the proxy for parse families is textual, not semantic
(the original text does not parse — by construction there is no sequent to
re-verify); a true-fix on this corpus would indicate a harness defect (the
claims are false by construction) — a non-zero true-fix count fails the
premise, not the model.

---

## §19 X14 — Cross-backend transfer repair (the benefit experiment)

> **Status: deterministic stub matrix [fast run, in-session] (2026-09-14);
> live-LLM transfer arm [ready-to-run: reuses the §15 protocol].**

**Claim tied to:** parity (X9's equal success) reframed as the transfer
BENEFIT (review weakness #1): with the standardized common-JSON interface,
an agent trained on backend-M's failures reaches backend-N's failures
through the SAME feedback dict — no new plumbing.

**Design (PLAN_B_BASELINES.md B3):** `examples/transfer_repair/
experiment.py` — trained-on-M/tested-on-N matrix over real failure
families (10 wrong-constant z3 refutations + 5 per parse family);
native-arm cross-applied failure rates for the bespoke readers (76 LoC).
Third family (C-harness violations via pinned ESBMC): skip-if-absent —
recorded as skipped on this host.

**Results (fresh, 2026-09-14; committed RESULTS.md):**

| agent (trained on) | parse-call/if/type/uninterp | parse-stray | wrong-constant |
|---|---|---|---|
| literal (z3-trained) | 0/5 each | 0/5 | **10/10** |
| subset (parser-trained) | **5/5 each** | 0/5 (out of contract) | 0/10 |
| stub (full common-JSON) | **5/5 each** | 0/5 (out of contract) | **10/10** |

- The single full common-JSON consumer (StubRepairer) is the ONLY arm that
  covers every in-contract family — and adding a family needs ZERO new
  plumbing (kind dispatch lives in the data).
- Native readers cross-applied: failure rate **1.00** on every foreign
  family (the raw backend-text shapes are unreadable to the other
  backend's reader) — the bespoke path cannot transfer without new code.

**Why the claim is correct:** all agents run through the SAME
`run_loop(source, agent, feedback_form)` — the harness never learns which
family or backend it is serving; the difference in the matrix is purely
what each agent can DO with the standardized dict.

**Limitations:** stub agents demonstrate interface properties, not repair
power (the X4 caveat, unchanged); the live-LLM transfer arm (prompt on
family-M failures only) is the ready-to-run extension; ESBMC's family was
skipped on this host (skip-if-absent), recorded rather than faked.

---

## §20 X15 — Ablations over design alternatives

> **Status: all three [fast run, in-session] (2026-09-14)** —
> deterministic; committed RESULTS files under `examples/ablations/`.

**Claim tied to:** review weakness #8 (no ablations) — each ablation
removes ONE design choice and measures the consequence.

**X15a — identity ablation** (`identity_ablation.py`): the ADR 0008
hazard reproduced on purpose over the 60-scenario churn corpus (every
procedure's claim flipped to its negation, procedure NAME unchanged):

- naive per-procedure-NAME cache: **240/240 unsound reuses** (a stale
  `discharged` served for every refuted sibling);
- UVIL sequent identity: **0** (every mutant is a NEW identity — 240
  recomputes, 240 refutations reported).

**X15b — fail-loud ablation** (`failloud_ablation.py`): boundary guards
off over the external corpus (123 obligations): **0 roundtrip divergences**
(the SMT boundary of the in-subset upstream files is lossless — consistent
with X2's verdict-level honesty), **8/123 (0.065) swallowed SMT-boundary
failures** (bare "unproven" — no I7, no diagnostic), and 0 reported
downgrades (whereas with guards on, SMT failures emit I7 diagnostics and the
Lean boundary separately surfaces **28/123 = 0.228** semantic mismatches).

**X15c — ledger-tamper ablation** (`ledger_tamper.py`): the chain under
attack, deterministically:

- detail tamper (claim rewritten post-hoc): **caught** (entry_hash
  mismatch, tampered entry named);
- TAIL-TRUNCATION tamper (last entry deleted): **NOT caught by
  `verify()` alone** — a shorter valid chain verifies clean. This is a
  RECORDED FINDING (the ablation failed the run loud until the mechanism
  matched the threat model), closed by adding the external-anchor
  discipline: `ledger verify --expect-head <hash>` (additive option;
  journal format unchanged, ADR 0001 intact) — **caught** (head mismatch)
  with the recorded pristine head.

**Why the claim is correct:** each ablation changes exactly one design
choice against the committed corpora and reports the delta; X15c's
undetected case is the ablation working as designed — the goal was to try
to break the chain, and the break IS the result.

**Limitations:** X15b's divergent count is corpus-conditional (the
in-subset upstream files happen to roundtrip losslessly; the 8 swallowed
are the measured loss vector); the anchor must be recorded OUTSIDE the
journal (by CI or a replay run) or it truncates with the chain.

---

## §21 X16 — Bespoke Forge-style baselines (controlled comparison)

> **Status: [fast run, in-session] (2026-09-14)** — committed RESULTS.md;
> adapter-metrics.md updated with the bespoke-baseline section.

**Claim tied to:** review weakness #7 (the Forge walkthrough is a single
subject) — the comparison is now CONTROLLED: two hand-welded
pipeline-specific integrations (Forge's construction rule: per-pipeline
copies, no shared interfaces) doing the same walkthrough jobs.

**Design (PLAN_B_BASELINES.md B5):** `examples/bespoke_baselines/` —
`BespokeEsbmcPipeline` (C → pinned ESBMC) and `BespokeTwinPipeline`
(Boogie → z3 + Lean render), measured for LoC (inspect.getsource
discipline) + cross-fed failure modes.

**Results (re-run 2026-12-05; `examples/bespoke_baselines/RESULTS.md`):**

| pipeline | LoC | cross-fed failure mode (other pipeline's input) |
|---|---|---|
| BespokeEsbmcPipeline | 18 | `RuntimeError: ESBMC exited 6 without a verdict on clamp.bpl` (no I7, no common record) |
| BespokeTwinPipeline | 30 | bare `BoogieParseError: line 1: unexpected character '#' outside the accepted subset` (no I7, no common record) |

- **48 LoC (`18 + 30`) buys 2 pipelines × 1 subject each, with uncaught
  tool-specific crashes on cross-fed input** (`clamp.c` properly returns
  `{"tool": "esbmc", "verdict": "violated", "traces": 1}`, and `clamp.bpl`
  returns `{"twins": [{"proc": "clamp10", "z3": "refuted", "lean": "failed"}]}`);
  the UVIL adapter path (**5,311 LoC** for `boogie+esbmc+lean+smt`;
  **7,568 LoC** total across all 7 adapters) buys reusable multi-backend
  orchestration with classified I7/I9/G-class failure modes.
- The verdicts agree where both paths apply (same pinned backends) — the
  comparison is about glue cost and failure MODES, not verdict strength.

**Why the claim is correct:** the bespoke pipelines duplicate the glue
deliberately (the committed source IS the construction rule), so the LoC
ratio and the silent-false-result are reproducible artifacts, not
narrative.

**Limitations:** two pipelines, one subject each (the walkthrough's clamp
pair); the UVIL-side LoC is the committed adapter count (not re-fitted to
the two-pipeline subset).

---

## §22 X18 — Verified classification: kernel-checked G3/G4 certificates

> **Status: [fast run, in-session] (2026-09-14)** — the Lean compile is one
> small dependency-free module + the concrete cert instance (~25-35 s per
> state, including the `maxRecDepth`-raised `decide`).

**Claim tied to:** review weakness #4 ("who verifies the classifier?") —
the TCB is now SPLIT: the Python classifier produces a structured
certificate (the five ADR 0011 G3 conditions as data); the pinned Lean
kernel verifies the RULE (earned-class derivation + the no-upgrade
invariant) and rejects any claim above the earned class.

**Design (PLAN_C_SOUNDCORE.md C1; ADR 0012):**

- producer: `src/uvil/check/certificates.py` (`emit_certificate`,
  `certify`); verifier: `lean/UVIL/Certificates.lean`
  (`verifyCertificate`, dependency-free, same style as `Core.lean`);
- CLI: `uvil guarantees --certify` (skip-if-absent without elan; HARD
  ERROR on kernel rejection); ledger discipline: G1 entry committing to
  `sha256(verifier+cert bytes + toolchain id)` — the D1 hash precedent;
- mirror parity: `certificate_ok` (Python) <==> kernel verdict, pinned on
  BOTH sides by `tests/test_certificates.py` (accept the honest cert;
  reject dropped-D1 / dirty-chain / contradiction / class-upgrade
  tampers).

**Method (exact commands, fresh states 2026-09-14):**

```
uvil check <corpus files> --discipline roundtrip --state <fresh>/x18-state
uvil check-lean <corpus files> --beq             --state <fresh>/x18-state
uvil record-translator                           --state <fresh>/x18-state
uvil guarantees --certify --emit --json          --state <fresh>/x18-state
```

(the in-session driver `examples/certify_x18/run_x18.py` runs the same
code paths in-process over BOTH states: the X10 full corpus and the X11
manifest-restricted slice).

**Results (re-run 2026-12-05 after Phase-1/2 soundness fixes; both certificates kernel-ACCEPTED):**

| state | files | obligations | classes | G4 | certify (Lean) | cert digest |
|---|---|---|---|---|---|---|
| x18-state-full (the X10 state) | 562 | 641 | G1=351 G3=290 | withheld | 35.1s | `b5168f6f86c97399…` |
| x18-state-slice (the X11 state) | 186 | 194 | G1=5 G3=189 | emitted (manifest scope) | 8.5s | `3a0268e4bb03bc09…` |

- **Non-circular `in_scope` + full ADR 0011/0012 G4 rule enforced**: over
  `x18-state-full` (`562` files, `641` obligations), removing the circular
  `beq_ok` filter from `in_scope` causes G4 to be honestly **withheld**
  (non-BEq / refuted / timeout in-scope obligations block G4); over the curated
  LIA slice `x18-state-slice` (`186` files, `194` obligations), **G3=189,
  G1=5** and **G4 is emitted** over the manifest scope. Additionally,
  `Certificates.lean` and `certificates.py` now encode `smtRefuted` /
  `hasWitness` so in-scope SMT refutations with I6 witnesses verify under the
  full ADR 0011 `g4BarConsistent` rule (`x18_certify_RESULTS.md`).
- Negative controls (kernel-REJECTED, pinned by tests): claim G3 with the
  D1 condition dropped; with a dirty chain; with a consistency
  contradiction; a G2 claim with no Lean arm — every tamper fails the
  compile (fail loud, R3); nothing is recorded.
- `ledger verify`: clean (the certificate G1 entries hash into the chain).

**Why the claim is correct:** the verifier derives the class from the
condition DATA the producer records — the producer cannot claim above the
earned class without the compiled check failing, and the recorded hash
binds the acceptance to the exact verifier + certificate bytes (offline
replay: compile `lean/UVIL/Certificates.lean` + the recorded instance
under `leanprover/lean4:v4.33.1`).

**Limitations:** the kernel verifies the RULE over the recorded condition
data; the DATA's faithfulness to the ledger remains the Python walk's job
(pinned by tests, not kernel-checked — re-implementing the CAS in Lean is
recorded future work in ADR 0012); the certificate is per-state (one
compile), so the kernel check amortizes over the corpus.

---

## §23 X20 — Fragment extension: bounded quantifiers over Int ranges

> **Status: [fast run, in-session] (2026-09-14)** — generation + encoder
> runs + the external re-measure; the full-corpus ITP re-run is
> `[ready-to-run: the §23 commands]` (Lean arm ≈ 5 min/corpus).

**Claim tied to:** review weakness #9 (narrow fragment) — the fragment
grows by exactly the ADR 0012 §5 scope rule: decidable constructs, both
encoders, fail-loud beyond bounds; upgrades of the downgrade rates are
EARNED on the pinned tools, never asserted.

**Design (PLAN_C_SOUNDCORE.md C3):** bounded `forall` over constant Int
ranges (`0 <= i && i < U ==> P i`, goal and hypothesis positions) in the
Lean/omega encoder (`adapters/lean/encode.py`); the SMT arm needed NO
change (`to_smt` renders quantifiers; the encoder guards were the
bottleneck). Measured omega boundaries found during the extension (live
kernel, pinned by `tests/test_fragment_extension.py`):

- **variable bounds** (`n <= i && i < n + 5`) are omega-invisible inside
  nested quantifiers ("no usable constraints found") — unsupported, fail
  loud, never approximated;
- **bounded exists** (`0 <= i && i < 10 && P i`) is omega-invisible — the
  single-comparison ∃ shape keeps working; bounded ∃ stays out.

**Method + results:**

```
python tools/gen_corpus.py --fragment-ext --out corpora/boogie_ext
uvil corpus verify corpora/boogie_ext
pytest tests/test_fragment_extension.py
python tools/gen_external_slice.py   # the before/after re-measure
```

- the new `bounded-quant` family (**30** unique files/obligations: 10 goal-
  position, 10 hypothesis-position, 10 refutable) generated into the NEW corpus
  `corpora/boogie_ext` (**671** identities with the ext family, `corpus verify`
  ok); **all 30 render in the extended Lean encoder (0 mismatches)** and the
  goal theorems attest through the pinned kernel (`tests/test_fragment_extension.py`);
- **End-to-end X20 check (`examples/certify_x18/run_x20_ext.py`, `x20_ext_RESULTS.md`, 2026-12-05):**
  - Z3 (`--discipline roundtrip`): **20 discharged, 10 refuted** (0.9s);
  - Lean 4 (`--beq`): **10 kernel-attested, 0 BEq kernel-checked, 0
    semantic-mismatch, 20 unproved** (10 refutable + 10 hypothesis-position
    `omega` boundary, 73.6s). Crucially, `omega` refuses `↔` over inner
    `∀` quantifiers in `lean/beq.py`, so BEq honestly returns `lossy`;
  - Isabelle2025: **0 attested / 30 semantic-mismatch** (quantifiers remain
    outside Isabelle's HOL boundary, 2.47s);
  - `Certificates.lean` kernel check (non-circular S6 scope): **G1=30, G3=0,
    `scope=|S|=30`, `g4_emitted=False`, `g4_blockers=20`** accepted in **1.38s**
    (`d4eb6762b47c976a…`) — demonstrating non-circular G4 scope + R1/R4 in
    action: bounded-quantifier obligations stay at G1 without BEq, and G4 is
    honestly withheld with 20 blockers instead of vacuously passing `|S|=0`;
- **before/after external downgrade: 0.228 → 0.228** (28/123
  semantic-mismatch after `program_ref` unification). The honest reading: the
  upstream in-subset mismatches are array/seq/multi-var shaped (the §8
  decomposition's finding) — scalar bounded quantifiers rescue NONE of the
  current mismatch set. The extension's value is the FAMILY it adds (the
  88/100-upstream quantifier tasks need arrays/seq too), measured here as
  the extension that works, with its omega and BEq boundaries pinned.

**Why the claim is correct:** the new family's verdicts are designed AND
z3-verified at generation time (`check_designed` discipline); the rendered
theorems are kernel-attested; the fail-loud negatives (unbounded, one-
sided, variable bounds, bounded-∃) are unit-pinned — no silent
approximation anywhere in the extension.

**Limitations:** constant bounds only (the variable-bound case is a
recorded omega boundary — flattening nested binders is named future work);
because `lean/beq.py` relies on `omega` which refuses `↔` over inner `∀`
binders, bounded-`forall` obligations stay at G1 rather than upgrading to G3.

---

## §24 X22 — External breadth: Dafny 4.9.0 ingestion + upstream out-of-subset breakdown

> **Status: `[fast run, in-session]` (2026-12-05)** — live Dafny 4.9.0, Z3
> 5.1.0, Lean 4.33.1, Isabelle2025, and `Certificates.lean` across 18 `.dfy`
> programs (`tools/gen_dafny_corpus.py`, `corpora/dafny/RESULTS.md`) plus
> construct/diagnostic analysis of the 50 committed upstream Boogie
> out-of-subset files (`tools/analyze_external_out.py`).

**(a) Dafny 4.9.0 multi-program ingestion (`corpora/dafny/`):**

- **Inputs:** 18 `.dfy` programs: 8 straight-line scalar methods (6 valid +
  2 intentional refutable) and 10 out-of-subset Dafny programs (`LitInt`
  divmod wrapper, `if`-lowering of short-circuit `&&`/conditionals,
  `array<int>`+loop, `seq<int>`, heap `class`+`modifies this`, unbounded
  array `forall`, recursive `function`, `set<int>`).
- **Results:**
  - Native `dafny verify` (4.9.0): 16 verified / 2 failed.
  - `subset_slice` dropped **312** memory-model boilerplate lines across the
    18 programs (measured, never hidden).
  - UVIL import: **8/18 imported** cleanly (8 obligations), **10/18 failed
    loud as `I7` parse diagnostics** (measured Dafny→UVIL import downgrade
    rate **10/18 = 0.5556**).
  - Native Dafny vs UVIL Z3: **0 disagreements** (6 verified/discharged, 2
    failed/refuted).
  - Lean 4 (`--beq`): **6 kernel-attested, 6 BEq kernel-checked, 0 mismatch**.
  - Isabelle2025: **6 HOL-attested, 0 mismatch, 2 unproved** (refutable).
  - `Certificates.lean`: accepted `G3=6, G1=2` (`6fcfd6faa6b80f6f…`).

**(b) Upstream Boogie out-of-subset breakdown (`corpora/external/OUT_OF_SUBSET_BREAKDOWN.md`):**

- Across the 50 committed sorted sample files in `corpora/external/upstream_out/`
  (of the 637 out-of-subset files out of 765 scanned upstream `Test/**/*.bpl`),
  `import_module` emits **345 `I7` `parse` diagnostics** (208 unsupported
  types such as `bv32`/`name`, 73 unsupported subset constructs/characters, 37
  unsupported declarations/statements, 3 unsupported expression operators, 1
  unsupported lexical token, 23 other parse diagnostics), matching source
  constructs including `var` (41/50), `call`/`async`/`yield` (26/50),
  `type`/`const` (16/50), `goto` (14/50), maps/arrays (14/50), `if` (13/50),
  quantifiers (12/50), bitvectors (11/50), `while` (10/50), and
  `axiom`/`function` (8/50).

*(Note on X19 & unused X21 slot: `examples/twins_vs_translation/RESULTS.md`
records X19 Arm (a) offline replay over the regenerated curated LIA slice:
**189/194 attested (`0.974`)**, `5` measured semantic-mismatch, offline kernel
replay ok across all 189 twins. `examples/twins_vs_translation/experiment.py`
was also fixed on 2026-12-05 to eliminate a proof data leak where
`entry["theorem"]` carried `':= by omega'` and to enforce `lemma ... oops` for
Isabelle Arm (b); its `--live` BEq faithfulness audit protocol feeds only the
source Boogie procedure and scores both native compile and Lean/Isabelle BEq
probes, ready-to-run when live LLM testing is enabled. Numbering jumps from X20
to X22 (`X21` intentionally unused).)*
