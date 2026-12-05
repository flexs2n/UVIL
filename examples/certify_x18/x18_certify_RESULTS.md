# X18: kernel-checked guarantee certificates (ADR 0012)

| state | files | obligations | classes | G4 | certify (Lean) | cert digest |
|---|---|---|---|---|---|---|
| x18-state-full | 562 | 641 | G1=351 G3=290 | withheld | 35.1s | b5168f6f86c97399… |
| x18-state-slice | 186 | 194 | G1=5 G3=189 | emitted | 8.5s | 3a0268e4bb03bc09… |

Every classification was emitted as a structured certificate (the five
ADR 0011 G3 conditions as data) and ACCEPTED by the pinned Lean kernel
(`verifyCertificate` + `decide`; lean4-guarantee-checker). The
certificates reproduce the X10/X12 and X11 classifications exactly:
G3 = 290 over the full corpus (G4 withheld); G3 = 189 over the curated slice
(G4 emitted over the manifest scope). `ledger verify`: clean (including the
certificate G1 entries).
