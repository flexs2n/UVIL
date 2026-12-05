# X20 end-to-end: `bounded-quant` family (`corpora/boogie_ext`)

- files: 30, obligations: 30
- Z3 (`--discipline roundtrip`): {'discharged': 20, 'refuted': 10} (0.9s)
- Lean 4 (`--beq`): 10 kernel-attested, 0 BEq kernel-checked, 0 semantic-mismatch, 20 unproved (incl. 10 refutable + hyp if omega-incomplete) (73.6s)
- Isabelle2025: 0 attested / 30 semantic-mismatch / 0 unproved (2.47s)
- Guarantee classification: counts={'G0': 0, 'G1': 30, 'G2': 0, 'G3': 0}, scope=|S|=30, g4_emitted=False, g4_blockers=20
- `Certificates.lean` kernel check: accepted 30 obligations (1.38s, digest `d4eb6762b47c976a...`)
