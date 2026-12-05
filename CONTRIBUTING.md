# Contributing to UVIL

Thank you for your interest in contributing to **UVIL** (Universal Verification Interchange Layer). Because UVIL sits underneath multiple verification backends, **soundness and fail-loud behavior come first**.

## Soundness & Design Rules (Non-Negotiable)

Before proposing a change, please review [docs/draft.md](docs/draft.md) and the Architecture Decision Records in [docs/decisions/](docs/decisions/):

1. **Fail loud on semantic loss (R3)**: Unsupported constructs must produce an explicit `I7` diagnostic (`parse` or `semantic-mismatch`) or a `lossy` `I9` translation with residual obligations — never silently drop assumptions or weaken specifications.
2. **Total verdict mappings (R1)**: No adapter may upgrade `unknown`, `timeout`, or model-checking results to `discharged` or `refuted`.
3. **Strict tool pinning**: Backends enforce pinned versions (`docs/decisions/0002-tool-pinning.md`). Skip cleanly when a tool is absent; hard-error when a present tool has the wrong version.
4. **Frozen artifact schemas**: Schemas `I1`–`I9` follow `docs/decisions/0001-versioning-policy.md`. Any schema change requires a version bump and byte-identity test updates.

> [!CAUTION]
> **Found a soundness bug** (e.g., a false `discharged`, variable capture, silently weakened spec, or guarantee-class upgrade)? Please follow our responsible-disclosure policy in [SECURITY.md](SECURITY.md) rather than posting a live exploit in a public issue.

## Development Setup

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip install -e ".[dev]"
pre-commit install
```

## Verification Checks

All pull requests must pass the full check suite:

```sh
ruff check src tools tests
ruff format --check src tools tests
mypy src
pytest
```

Optional backend suites (`lean`, `isabelle`, `esbmc`, `cvc5`, `dafny`, `strata`, `verus`) run automatically when the pinned binary is present and skip cleanly when absent.

## Pull Request Guidelines

- Add regression tests for every bug fix (especially soundness, VC generation, and CAS/ledger invariants).
- Keep functions small and single-purpose; reuse existing artifact models and CAS helpers.
- Update `CHANGELOG.md` under `[Unreleased]` for user-visible changes, fixes, or new ADRs.
- If your change alters an architectural boundary or guarantee rule, add a numbered ADR in `docs/decisions/`.
