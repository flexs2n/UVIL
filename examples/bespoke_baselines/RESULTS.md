# X16: bespoke Forge-style baselines (controlled comparison)

Two hand-welded, pipeline-specific integrations doing the X5(a)
walkthrough jobs - built the way Forge's paper builds its glue
(duplicated, per-pipeline; no shared interfaces). The measurement is
the glue cost and the failure modes, not the verdicts (identical
verdicts are expected: same pinned backends underneath).

## LoC (inspect.getsource discipline, X4a convention)

- bespoke ESBMC pipeline: 18 LoC
- bespoke twin pipeline (z3+Lean render): 30 LoC
- **bespoke total: 48 LoC for 2 pipelines / 2 subjects**
- UVIL adapter path (committed counts, docs/adapter-metrics.md):
  boogie 1685 + esbmc 1417 + lean 1259 + smt 950 = 5311 LoC (7568 total
  across all 7 adapters) for pipeline-agnostic adapters with I7/I9/G-class
  provenance (any future pipeline reuses them; bespoke LoC scales per pipeline)

## Failure modes (cross-fed inputs)

- C pipeline fed a .bpl: **RuntimeError: ESBMC exited 6 without a verdict on clamp.bpl**
- twin pipeline fed a .c: **BoogieParseError: line 1: unexpected character '#' outside the accepted subset** (bare error - no I7, no common record; the UVIL path classifies the input instead)
- ESBMC walkthrough job on clamp.c: {"tool": "esbmc", "verdict": "violated", "traces": 1} (esbmc installed)
- twin walkthrough job on clamp.bpl: {"twins": [{"proc": "clamp10", "z3": "refuted", "lean": "failed"}]}
