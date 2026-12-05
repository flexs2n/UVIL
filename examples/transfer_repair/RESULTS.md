# X14: cross-backend transfer repair (deterministic stubs)

Trained-on-M, tested-on-N through the standardized common-JSON
interface. The transfer claim: the interface, not the agent, is what
the standardized arm unifies - a family-specific agent reaches another
family's failures through the SAME feedback dict (the kind dispatch is
in the data), while the native per-backend readers cannot even parse a
foreign backend's feedback shape.

## Standardized arm: trained-on-M, tested-on-N success rates

| agent (trained on) | parse-call | parse-if | parse-stray | parse-type | parse-uninterp | wrong-constant |
|---|---|---|---|---|---|---|
| literal (z3-trained) | 0/5 (0.00) | 0/5 (0.00) | 0/5 (0.00) | 0/5 (0.00) | 0/5 (0.00) | 10/10 (1.00) |
| subset (parser-trained) | 5/5 (1.00) | 5/5 (1.00) | 0/5 (0.00) | 5/5 (1.00) | 5/5 (1.00) | 0/10 (0.00) |
| stub (full common-JSON) | 5/5 (1.00) | 5/5 (1.00) | 0/5 (0.00) | 5/5 (1.00) | 5/5 (1.00) | 10/10 (1.00) |

## Native arm: cross-applied failure rates (foreign feedback shapes)

| reader | tested family | n | successes | cross-applied failure rate |
|---|---|---|---|---|
| native-z3 reader | parse-call | 5 | 0 | 1.00 |
| native-z3 reader | parse-if | 5 | 0 | 1.00 |
| native-z3 reader | parse-stray | 5 | 0 | 1.00 |
| native-z3 reader | parse-type | 5 | 0 | 1.00 |
| native-z3 reader | parse-uninterp | 5 | 0 | 1.00 |
| native-z3 reader | wrong-constant | 10 | 10 | 0.00 |
| native-boogie reader | parse-call | 5 | 5 | 0.00 |
| native-boogie reader | parse-if | 5 | 5 | 0.00 |
| native-boogie reader | parse-stray | 5 | 0 | 1.00 |
| native-boogie reader | parse-type | 5 | 5 | 0.00 |
| native-boogie reader | parse-uninterp | 5 | 5 | 0.00 |
| native-boogie reader | wrong-constant | 10 | 0 | 1.00 |

Third family (C-harness violations via pinned ESBMC v8.5): DEFERRED -
ESBMC v8.5 is installed on this host, while the deterministic Boogie
stub matrix covers the two Boogie-facing families (z3 + parser);
live C-harness cross-paradigm repair is deferred with live LLM testing.
