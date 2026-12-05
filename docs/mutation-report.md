# Mutation Testing Report

Generated on **2026-12-05** by `python tools/mutation_check.py --write-report`.

- **Overall mutation score:** **53 / 64 (82.8%)**
- Scope: verdict-mapping functions (`verdict_status`, `esbmc_status`, `lean_status`, `isabelle_status`), obligation identity (`obligation_identity`, `obligation_identity_for`), and capture-avoiding VC substitution (`substitute`).

## Per-Module Summary

| Module | Functions | Mutants | Killed | Survived | Score |
|---|---|---:|---:|---:|---:|
| `uvil/adapters/smt/backends.py` | `verdict_status` | 7 | 7 | 0 | 100.0% |
| `uvil/adapters/esbmc/backend.py` | `esbmc_status` | 7 | 7 | 0 | 100.0% |
| `uvil/adapters/lean/backend.py` | `lean_status` | 5 | 5 | 0 | 100.0% |
| `uvil/adapters/isabelle/backend.py` | `isabelle_status` | 5 | 5 | 0 | 100.0% |
| `uvil/store/identity.py` | `obligation_identity, obligation_identity_for` | 8 | 3 | 5 | 37.5% |
| `uvil/adapters/boogie/vcgen.py` | `substitute` | 32 | 26 | 6 | 81.2% |

## Surviving Mutants

- `uvil/store/identity.py:44` (`obligation_identity`): str 'spec' -> 'spec_mut'
- `uvil/store/identity.py:45` (`obligation_identity`): str 'semantics_model' -> 'semantics_model_mut'
- `uvil/store/identity.py:46` (`obligation_identity`): str 'program_fragment' -> 'program_fragment_mut'
- `uvil/store/identity.py:47` (`obligation_identity`): str 'profile_version' -> 'profile_version_mut'
- `uvil/store/identity.py:48` (`obligation_identity`): str 'sequent' -> 'sequent_mut'
- `uvil/adapters/boogie/vcgen.py:96` (`substitute`): flip Or
- `uvil/adapters/boogie/vcgen.py:92` (`substitute`): flip And
- `uvil/adapters/boogie/vcgen.py:93` (`substitute`): int 1 -> 0
- `uvil/adapters/boogie/vcgen.py:94` (`substitute`): int 2 -> 0
- `uvil/adapters/boogie/vcgen.py:98` (`substitute`): flip IsNot
- `uvil/adapters/boogie/vcgen.py:92` (`substitute`): int 0 -> 1
