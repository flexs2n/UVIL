# X19: twins vs statement translation (the ITPEval engagement)

## Arm (a): statement-level twins (committed slice, offline replay)

- curated LIA slice: **189/194 attested (0.974)**; 5 measured semantic-mismatch
- offline kernel replay of the committed twin files: ok (189 files)

## Arm (b): LLM statement-translation faithfulness audit

- skipped (arm b needs --live + API key; protocol pinned in module docstring: Boogie source -> LLM statement -> native compile + BEq faithfulness audit)
- protocol (leak-free, pinned in advance): feed ONLY the source Boogie
  procedure (never the rendered Lean twin) to the LLM; temperature 0;
  score candidate statement with BOTH native kernel syntax/type-checking
  and UVIL's BEq probe (`lean_beq` / `isabelle_beq`). ITPEval's 54.0%
  statement-fidelity baseline is the reference point; UVIL's BEq probe
  catches compiled-but-unfaithful drift deterministically.
