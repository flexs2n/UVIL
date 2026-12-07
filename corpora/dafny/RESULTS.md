# X22: Dafny 4.9.0 Multi-Program Ingestion Results

- Dafny pin: `4.9.0`, total `.dfy` files: **18** (**8** imported cleanly, **10** failed loud as `I7`)
- Measured Dafny->UVIL import downgrade rate: **10/18 = 0.5556**
- Total `subset_slice` dropped memory-model boilerplate lines (counted, never hidden): **311**
- Imported obligations: **9**
- Native Dafny vs UVIL Z3 disagreements: **0** (6 verified/discharged, 2 failed/refuted)
- Lean 4 (`--beq`): **7** kernel-attested, **7** BEq kernel-checked, **0** semantic-mismatch
- Isabelle2025: **7** HOL-attested, **0** semantic-mismatch, **2** unproved
- Guarantee classification: `{'G0': 0, 'G1': 2, 'G2': 0, 'G3': 7}`, `Certificates.lean` kernel-checked (9 obligations, digest `181398ab8f52ba25...`)

| file | expected subset | native Dafny | dropped lines | UVIL outcome | obligations | Z3 / diagnostic |
|---|---|---|---|---|---|---|
| `affine_shift.dfy` | out-of-subset | verified | 11 | out-of-subset | 0 | parse: `'if' is outside the accepted M1 subset (straight-line + while only)` |
| `arith_assoc.dfy` | in-subset | verified | 11 | imported | 1 | discharged |
| `arith_comm.dfy` | in-subset | verified | 11 | imported | 1 | discharged |
| `array_sum.dfy` | out-of-subset | verified | 41 | out-of-subset | 0 | parse: `type 'ref' is outside the accepted subset (use int/bool/real/[T]T/seq<T>)` |
| `bounded_step.dfy` | out-of-subset | verified | 13 | out-of-subset | 0 | parse: `unknown identifier 'nextPos_0' (not declared in the accepted subset)` |
| `cancel_add.dfy` | in-subset | verified | 11 | imported | 1 | discharged |
| `clamp_if.dfy` | out-of-subset | verified | 12 | out-of-subset | 0 | parse: `'if' is outside the accepted M1 subset (straight-line + while only)` |
| `divmod_const.dfy` | out-of-subset | verified | 11 | out-of-subset | 0 | parse: `unknown function 'LitInt' in expression` |
| `forall_array.dfy` | out-of-subset | verified | 32 | out-of-subset | 0 | parse: `type 'ref' is outside the accepted subset (use int/bool/real/[T]T/seq<T>)` |
| `heap_counter.dfy` | out-of-subset | verified | 57 | out-of-subset | 0 | parse: `type 'ref' is outside the accepted subset (use int/bool/real/[T]T/seq<T>)` |
| `recursive_sum.dfy` | out-of-subset | verified | 17 | out-of-subset | 0 | parse: `line 7: unexpected character '#' outside the accepted subset` |
| `refutable_bound.dfy` | in-subset | failed | 11 | imported | 1 | refuted |
| `refutable_step.dfy` | in-subset | failed | 11 | imported | 1 | refuted |
| `seq_append.dfy` | out-of-subset | verified | 14 | out-of-subset | 0 | parse: `line 4: unexpected character '#' outside the accepted subset` |
| `set_cardinality.dfy` | out-of-subset | verified | 14 | out-of-subset | 0 | parse: `line 4: unexpected character '#' outside the accepted subset` |
| `swap_assert.dfy` | in-subset | verified | 11 | imported | 1 | discharged |
| `triangle_bound.dfy` | in-subset | verified | 11 | imported | 1 | discharged |
| `vec_push.dfy` | in-subset | verified | 12 | imported | 2 | discharged, discharged |
