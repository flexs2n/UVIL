## Summary

<!-- Describe what this PR changes and why. -->

## Soundness & Invariants Checklist

- [ ] No silent semantic loss (unsupported constructs emit `I7` or `lossy` `I9`)
- [ ] Total verdict mappings preserve no-upgrade invariants (`unknown`/`timeout`/model-checking never discharge/refute)
- [ ] Tool pinning respected (skip-if-absent, hard-error on version mismatch)
- [ ] Added unit and/or regression tests covering the change
- [ ] Updated `CHANGELOG.md` (and `docs/` / ADRs if architecture or CLI changed)

## Verification

```sh
ruff check src tools tests
ruff format --check src tools tests
mypy src
pytest
```
