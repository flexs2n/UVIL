# Infrastructure Scaling Microbenchmark

Systems scalability across corpus scale factors 1x, 2x, 4x (not semantic breadth).

## Import + Obligation Identity + Merkle Root

| scale | files | obligations | import + identity (s) | merkle root (ms) |
|---|---|---|---|---|
| 1x | 562 | 641 | 0.319 | 3.082 |
| 2x | 1101 | 1240 | 0.521 | 3.508 |
| 4x | 2179 | 2438 | 1.586 | 7.704 |

## `Certificates.lean` (`verifyCertificate` + `decide`) Kernel Check Scaling

| obligations in cert | status | kernel compile (s) |
|---|---|---|
| 100 | attested | 1.66 |
| 250 | attested | 3.48 |
| 591 | attested | 12.49 |
| 1070 | attested | 36.38 |
