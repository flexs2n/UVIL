# Frozen Artifact Schemas (`I1`–`I9`)

Every UVIL artifact is serialized canonically (UTF-8 JSON, sorted keys, no extra whitespace), content-addressed by SHA-256 (`uvil:<kind>@1:<hex>`), and validated against a frozen JSON Schema (`docs/decisions/0001-versioning-policy.md`).

Inspect any schema from the CLI:

```sh
uvil schema obligation
uvil schema proof
```

| ID | Artifact | Schema File | Role |
|---|---|---|---|
| **I1** | Intent | `src/uvil/schemas/uvil.intent.schema.json` | Informal requirement + provenance anchor |
| **I2** | Specification | `src/uvil/schemas/uvil.specification.schema.json` | Contracts, target profile, semantics model |
| **I3** | Program | `src/uvil/schemas/uvil.program.schema.json` | Source language fragment + semantics model |
| **I4** | Obligation | `src/uvil/schemas/uvil.obligation.schema.json` | Sequent (`context ⊢ goal`), sorts, budget, status |
| **I5** | Proof / Certificate | `src/uvil/schemas/uvil.proof.schema.json` | Native proof / kernel hash / opaque state payload |
| **I6** | Counterexample | `src/uvil/schemas/uvil.counterexample.schema.json` | SMT valuation, ESBMC trace, or scenario witness |
| **I7** | Diagnostic | `src/uvil/schemas/uvil.diagnostic.schema.json` | Fail-loud parse, semantic-mismatch, unproved, timeout |
| **I8** | Verification Run | `src/uvil/schemas/uvil.run.schema.json` | Tool descriptor, config, ordered verdicts, stats |
| **I9** | Translation | `src/uvil/schemas/uvil.translation.schema.json` | Boundary crossing, soundness discipline, residuals |

Schema byte-identity is enforced by `tests/test_schemas.py`.
