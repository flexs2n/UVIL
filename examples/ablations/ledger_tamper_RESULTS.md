# X15c: ledger-tamper ablation (the chain under attack)

- fresh state: 2 entries, `verify()` clean
- detail tamper (claim rewritten post-hoc): **1 defect(s) caught** (entry_hash mismatch - the tampered entry is named)
- entry deletion of the TAIL entry, no anchor: **0 defect(s) caught** - a truncated chain still verifies clean: the chain requires an EXTERNAL head anchor for truncation evidence
- entry deletion with the `--expect-head` anchor (the recorded pristine head): **1 defect(s) caught** (head mismatch)
Finding (recorded, not hidden): `verify()` alone detects mid-chain
tampering but not TAIL TRUNCATION; truncation evidence requires an
external anchor (`ledger verify --expect-head <hash>`, added with
this ablation; journal format unchanged).
