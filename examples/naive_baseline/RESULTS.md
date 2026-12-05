# X13: naive baseline vs UVIL (deterministic, in-session)

The naive pipeline is the status-quo baseline: per-procedure-name
identity (both global `proc.name` and per-file `(file, proc.name)`), no
fail-loud boundary, no downgrade accounting. Same import frontend, same
pinned z3, same budgets as UVIL.

## Arm 1: global per-procedure-name identity

| corpus | obligations | naive proven | reused (proven) | reused (non-proven) | refuted/unproven |
|---|---|---|---|---|---|
| boogie | 641 | 61 | 575 | 0 | 5 |
| upstream | 123 | 18 | 49 | 27 | 29 |
| **total** | **764** | **79** | **624** | **27** | **34** |

Reported success (global-proc): 703/764 (0.920) - naive pipeline reports **0** downgrades.
- same-name collisions serving stale 'proven': **624** (checked=624, **unsound reuses=105**)

## Arm 2: per-file `(file, proc.name)` identity (multi-VC loop collision check)

Reported success (file-proc): 615/764 (0.805), stale 'proven' serves across same-file loop VCs: **89** (checked=89, **unsound reuses=7**)
- UVIL's sequent-identity cache over the same corpora: **0 stale verdicts** (identity includes the canonical sequent - ADR 0008).
