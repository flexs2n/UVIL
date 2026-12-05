# X15b: fail-loud ablation (boundary guards off, external corpus)

- obligations: 123
- guards-off reported success (discharged): 70
- **silent boundary losses (roundtrip DIVERGES, verdict reported anyway): 0** - of which discharged on the unfaithful encoding: 0
- swallowed SMT-boundary failures (bare 'unproven', no I7, no mismatch record): 8/123 (0.065)
- with guards ON every one of these SMT-boundary failures is surfaced as an I7
  diagnostic, while Lean-boundary checks separately surface 28/123 (0.228) as
  measured semantic-mismatch / lossy I9s (X2).

Divergence samples:
