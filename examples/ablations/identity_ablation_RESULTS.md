# X15a: identity ablation (naive per-procedure name vs UVIL sequent identity)

- scenarios measured: 60 (60-scenario churn corpus,
  every procedure's claim flipped to its negation, name unchanged)
- naive per-proc-NAME cache: stale verdicts served **240**;
  **unsound reuses (discharged served for a refuted sibling): 240**
- UVIL sequent identity: cache misses 240 (every mutant
  is a NEW identity) -> the refutation is reported: 240
