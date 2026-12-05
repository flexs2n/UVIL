# Security & Soundness Disclosure Policy

UVIL is verification infrastructure. A **soundness bug** — any bug that can cause an invalid or unproved obligation to be marked `discharged`, upgrade a guarantee class (`G0`–`G4`), forge/bypass a kernel attestation or ledger hash, or silently weaken a specification — is treated with the same severity as a critical security vulnerability.

## Supported Versions

| Version | Supported |
|---|---|
| `0.2.x` | Yes |
| `< 0.2.0` | No (upgrade to `>= 0.2.0` for capture-avoiding VC substitution and CAS obligation fixes) |

## Reporting a Soundness Bug or Security Vulnerability

**Please do NOT file public GitHub issues for unpatched soundness exploits, kernel-attestation bypasses, or security vulnerabilities.**

Instead, report privately through either channel:

1. **GitHub Private Vulnerability Reporting** (preferred): open a private advisory at `https://github.com/flexs2n/UVIL/security/advisories/new`.
2. **Direct email**: send a minimal reproducer (`.bpl`, `.c`, `.dfy`, `.st`, `.rs`, or Python snippet) plus observed vs. expected verdicts to **balajianandganesh123@gmail.com** with subject `[UVIL Soundness/Security] <short summary>`.

### What counts as a Soundness / Security report?

- **Critical (Soundness)**: False `discharged` or false `refuted`, variable capture in VC/substitution, silent dropping of assumptions/specs, guarantee-class over-claim (`G1`/`G2`/`G3`/`G4` without required evidence), or `unknown`/`timeout` upgraded to a decided verdict.
- **High (Integrity)**: Ledger hash-chain bypass, canonical serialization / CAS hash collision, kernel-hash mismatch accepted by `uvil attest`, or bypassed tool-version pinning.
- **Medium/Low**: Unhandled crashes on malformed inputs (prefer I7 `parse` diagnostic), path traversal or unsafe subprocess invocation in adapters.

### Response Timeline

- **Acknowledgment**: within 48 hours.
- **Triage & minimal fix plan**: within 5 business days.
- **Coordinated disclosure**: once a patch and regression test are merged and released (target <= 14 days for soundness bugs), we will credit the reporter in `CHANGELOG.md` and the GitHub Security Advisory (unless anonymity is requested).
