# Upstream Boogie Out-of-Subset Diagnostic Breakdown

- Upstream scan (`PROVENANCE.json`, commit `bb44ad35`): **765** scanned (`Test/**/*.bpl`) → **50** in-subset (all committed) / **637** out-of-subset.
- Analyzed sample on disk: **50** deterministic sorted files in `upstream_out/`.

## Source constructs present in the 50 committed out-of-subset files

| construct | files (/50) |
|---|---|
| `global_var_decl` | 41 |
| `procedure_call_or_yield` | 26 |
| `type_or_const_decl` | 16 |
| `goto_or_label` | 14 |
| `map_or_array_syntax` | 14 |
| `if_branch` | 13 |
| `quantifier_forall_exists` | 12 |
| `bitvector_type_or_lit` | 11 |
| `while_loop` | 10 |
| `axiom_or_function_decl` | 8 |

## Importer fail-loud I7 diagnostics

| diagnostic kind / bucket | count |
|---|---|
| kind `parse` | 345 |
| unsupported type (e.g., bv32, name, custom types) | 208 |
| unsupported construct/character outside accepted subset | 73 |
| unsupported Boogie declaration/statement grammar (var/type/const/axiom/call/goto/if) | 37 |
| other parse/import diagnostic | 23 |
| unsupported expression operator (e.g., *, bitvec/map ops) | 3 |
| unsupported lexical token / syntax | 1 |

## Sample first-diagnostic lines (first 15 files)

- `aitest0__constants.bpl` (`parse`): `expected ':', found ','`
- `aitest0__Intervals.bpl` (`parse`): `expected ':', found ','`
- `aitest0__Issue25.bpl` (`parse`): `expected ':', found ','`
- `aitest1__Bound.bpl` (`parse`): `type 'name' is outside the accepted subset (use int/bool/real/[T]T/seq<T>)`
- `aitest1__ineq.bpl` (`parse`): `expected ':=', found 'test'`
- `aitest1__Linear4.bpl` (`parse`): `expected ':=', found 'B'`
- `aitest1__Linear5.bpl` (`parse`): `expected ':=', found 'B'`
- `aitest1__Linear6.bpl` (`parse`): `expected ':=', found 'B'`
- `aitest1__Linear7.bpl` (`parse`): `expected ':=', found 'B'`
- `aitest1__Linear8.bpl` (`parse`): `expected ':=', found 'B'`
- `aitest1__Linear9.bpl` (`parse`): `expected ':=', found 'exit'`
- `aitest9__TestIntervals.bpl` (`parse`): `expression token '*' is outside the accepted subset`
- `aitest9__VarMapFixpoint.bpl` (`parse`): `expected ':=', found 'LoopHead'`
- `bitvectors__arrays.bpl` (`parse`): `expected ':', found 'f1'`
- `bitvectors__bv0.bpl` (`parse`): `type 'bv32' is outside the accepted subset (use int/bool/real/[T]T/seq<T>)`
