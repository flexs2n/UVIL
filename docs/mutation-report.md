# Mutation Testing Report

Generated on **2026-12-07** by `python tools/mutation_check.py --write-report`.

- **Overall mutation score:** **122 / 168 (72.6%)**
- Scope: verdict-mapping functions (`verdict_status`, `esbmc_status`, `lean_status`, `isabelle_status`), obligation identity (`obligation_identity`, `obligation_identity_for`), and capture-avoiding VC substitution (`substitute`).

## Per-Module Summary

| Module | Functions | Mutants | Killed | Survived | Score |
|---|---|---:|---:|---:|---:|
| `uvil/adapters/smt/backends.py` | `verdict_status` | 7 | 7 | 0 | 100.0% |
| `uvil/adapters/esbmc/backend.py` | `esbmc_status` | 7 | 7 | 0 | 100.0% |
| `uvil/adapters/lean/backend.py` | `lean_status` | 5 | 5 | 0 | 100.0% |
| `uvil/adapters/isabelle/backend.py` | `isabelle_status` | 5 | 5 | 0 | 100.0% |
| `uvil/store/identity.py` | `obligation_identity, obligation_identity_for` | 7 | 7 | 0 | 100.0% |
| `uvil/adapters/_common.py` | `substitute` | 32 | 26 | 6 | 81.2% |
| `uvil/adapters/smt/strength.py` | `check_spec_strength_semantic` | 5 | 3 | 2 | 60.0% |
| `uvil/check/guarantees.py` | `_classify_one, classify_state` | 83 | 54 | 29 | 65.1% |
| `uvil/adapters/esbmc/import_c.py` | `_iteration_count` | 17 | 8 | 9 | 47.1% |

## Surviving Mutants

- `uvil/adapters/_common.py:78` (`substitute`): flip Or
- `uvil/adapters/_common.py:74` (`substitute`): flip And
- `uvil/adapters/_common.py:75` (`substitute`): int 1 -> 0
- `uvil/adapters/_common.py:76` (`substitute`): int 2 -> 0
- `uvil/adapters/_common.py:80` (`substitute`): flip IsNot
- `uvil/adapters/_common.py:74` (`substitute`): int 0 -> 1
- `uvil/adapters/smt/strength.py:166` (`check_spec_strength_semantic`): flip In
- `uvil/adapters/smt/strength.py:166` (`check_spec_strength_semantic`): str 'timeout' -> 'discharged'
- `uvil/check/guarantees.py:349` (`_classify_one`): flip And
- `uvil/check/guarantees.py:349` (`_classify_one`): drop unary not
- `uvil/check/guarantees.py:349` (`_classify_one`): flip IsNot
- `uvil/check/guarantees.py:353` (`_classify_one`): flip Or
- `uvil/check/guarantees.py:354` (`_classify_one`): flip And
- `uvil/check/guarantees.py:356` (`_classify_one`): flip And
- `uvil/check/guarantees.py:359` (`_classify_one`): flip And
- `uvil/check/guarantees.py:361` (`_classify_one`): drop unary not
- `uvil/check/guarantees.py:282` (`_classify_one`): flip And
- `uvil/check/guarantees.py:286` (`_classify_one`): flip And
- `uvil/check/guarantees.py:356` (`_classify_one`): flip Eq
- `uvil/check/guarantees.py:359` (`_classify_one`): drop unary not
- `uvil/check/guarantees.py:359` (`_classify_one`): flip NotEq
- `uvil/check/guarantees.py:361` (`_classify_one`): flip And
- `uvil/check/guarantees.py:269` (`_classify_one`): bool False -> True
- `uvil/check/guarantees.py:273` (`_classify_one`): bool False -> True
- `uvil/check/guarantees.py:301` (`_classify_one`): flip NotIn
- `uvil/check/guarantees.py:356` (`_classify_one`): str 'discharged' -> 'open'
- `uvil/check/guarantees.py:361` (`_classify_one`): flip In
- `uvil/check/guarantees.py:361` (`_classify_one`): flip In
- `uvil/check/guarantees.py:361` (`_classify_one`): str 'discharged' -> 'open'
- `uvil/check/guarantees.py:361` (`_classify_one`): str 'refuted' -> 'open'
- `uvil/check/guarantees.py:419` (`classify_state`): str 'refuted' -> 'open'
- `uvil/check/guarantees.py:412` (`classify_state`): int 1 -> 0
- `uvil/check/guarantees.py:412` (`classify_state`): int 1 -> 0
- `uvil/check/guarantees.py:416` (`classify_state`): int 1 -> 0
- `uvil/check/guarantees.py:416` (`classify_state`): int 1 -> 0
- `uvil/check/guarantees.py:421` (`classify_state`): int 1 -> 0
- `uvil/check/guarantees.py:421` (`classify_state`): int 1 -> 0
- `uvil/adapters/esbmc/import_c.py:997` (`_iteration_count`): flip Eq
- `uvil/adapters/esbmc/import_c.py:999` (`_iteration_count`): int 0 -> 1
- `uvil/adapters/esbmc/import_c.py:1000` (`_iteration_count`): int 0 -> 1
- `uvil/adapters/esbmc/import_c.py:1009` (`_iteration_count`): flip Eq
- `uvil/adapters/esbmc/import_c.py:1011` (`_iteration_count`): int 0 -> 1
- `uvil/adapters/esbmc/import_c.py:1020` (`_iteration_count`): flip Eq
- `uvil/adapters/esbmc/import_c.py:1007` (`_iteration_count`): int 1 -> 0
- `uvil/adapters/esbmc/import_c.py:1020` (`_iteration_count`): int 1 -> 0
- `uvil/adapters/esbmc/import_c.py:1020` (`_iteration_count`): int 1 -> 0
