# Walk-through Examples

All examples start from a fresh workspace (`uvil init`). Reproduce them automatically with `make demo` (or `python tools/repro_demo.py`).

## Example 1: Check a Boogie program, then re-check incrementally

Input, `corpora/boogie/mod_reasoning.bpl`:

```boogie
// mod reasoning family
procedure mod_self(a: int, b: int)
  requires b == 3
{
  assert (a + b) % b == a % b;
}

procedure mod_double(a: int, b: int)
  requires b > 0
{
  assert (2 * a) % b == (a + a) % b;
}
```

`uvil check` imports the file (two procedures, one obligation each), encodes each sequent as SMT-LIB2 (`context` as assertions, negated `goal` on top), and asks Z3:

```text
$ uvil check corpora/boogie/mod_reasoning.bpl
            verdicts (z3)
┌──────────────────┬────────────┬────┐
│ obligation       │ status     │ ms │
├──────────────────┼────────────┼────┤
│ 5efc7895755ebcd9 │ discharged │ 5  │
│ e3eb36c25d03bea1 │ discharged │ 0  │
└──────────────────┴────────────┴────┘
run stored; ledger G1 appended (discharged=2)
```

For both obligations `context ∧ ¬goal` returned `unsat`, producing `discharged`. The as-imported and post-check obligations, the `I8` run, and a `G1` ledger entry (`z3 5.1.0`) are stored in the content-addressed store.

Running `uvil check --incremental` computes each obligation's identity, checks the cache (miss on first run, hit on second):

```text
$ uvil check corpora/boogie/mod_reasoning.bpl --incremental
incremental: 0 reused / 2 recomputed (merkle 8df6585bee7da045 -> 44d9137a9df06a2f)
...
$ uvil check corpora/boogie/mod_reasoning.bpl --incremental
incremental: 2 reused / 0 recomputed (merkle 44d9137a9df06a2f -> 44d9137a9df06a2f)
                 verdicts (z3)
┌───────────────────────────┬────────────┬────┐
│ obligation                │ status     │ ms │
├───────────────────────────┼────────────┼────┤
│ 5efc7895755ebcd9 (cached) │ discharged │ -  │
│ e3eb36c25d03bea1 (cached) │ discharged │ -  │
└───────────────────────────┴────────────┴────┘
run stored; ledger G1 appended (discharged=2)
```

Only an exact identity match reuses a verdict, and only `discharged` verdicts are cached.

## Example 2: Attest a Lean twin, then replay offline

```text
$ uvil check-lean corpora/boogie/mod_reasoning.bpl --timeout-s 60
                  verdicts (lean4 4.33.1)
┌──────────────────┬────────────┬──────┬──────────────────┐
│ obligation       │ status     │ ms   │ kernel           │
├──────────────────┼────────────┼──────┼──────────────────┤
│ 5efc7895755ebcd9 │ discharged │ 1060 │ 1a583cd09d676420 │
│ e3eb36c25d03bea1 │ open       │ -    │ -                │
└──────────────────┴────────────┴──────┴──────────────────┘
run stored; ledger G1 appended (1 kernel-attested; 0 kernel-checked BEq I9(s); semantic-mismatch=1)
proof: uvil:proof@1:7985d405a0822ae92d55e87a651dd0efaef40456b4a16a78e50c6050b967aa2f
```

The first obligation lowers to the `omega`-provable subset (its `%` divisor is pinned to constant `3`) and is accepted by Lean 4.33.1. The second has a variable divisor `b`, so the encoder emits a `semantic-mismatch` diagnostic (`open`) instead of hiding or fabricating a result.

Anyone with the pinned Lean toolchain can replay the attestation offline—no UVIL code participates in verification:

```text
$ uvil attest uvil:proof@1:7985d405a0822ae92d55e87a651dd0efaef40456b4a16a78e50c6050b967aa2f
                     attestation replay (leanprover/lean4:v4.33.1)
┌───────────────────┬──────────────────────────────────────────────────────────────────┐
│ check             │ result                                                           │
├───────────────────┼──────────────────────────────────────────────────────────────────┤
│ kernel exit-0     │ ok                                                               │
│ kernel hash match │ ok                                                               │
│ kernel_hash       │ 1a583cd09d676420744821c016fa30dc4cb4ae85f17f261383d231b8fe0cf33b │
└───────────────────┴──────────────────────────────────────────────────────────────────┘
attestation verified; the pinned kernel accepts this proof file offline
```

## Example Directories & Corpora

- End-to-end runnable demos live in `examples/`: `vec_push`, `dafny_to_cvc5`, `lean_attest`, `repair_loop`, `forge_on_uvil`, `agent_loop`, `naive_baseline`, `bespoke_baselines`, `transfer_repair`, `ablations`, `certify_x18`, `scaling_bench`, `twins_vs_translation`.
- Versioned corpora are documented in `corpora/README.md`.
