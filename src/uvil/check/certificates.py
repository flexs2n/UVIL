"""Kernel-checked G3/G4 guarantee certificates (ADR 0012): compute/verify split.

The Python classifier (`check/guarantees.py`) PRODUCES a structured
certificate - the five ADR 0011 G3 conditions as data, per obligation,
plus the claimed class and the G4 claim - and the pinned Lean kernel
VERIFIES it: `lean/UVIL/Certificates.lean` recomputes the earned class
from the condition data (`expectedClass`) and rejects any claim above it
(the no-upgrade invariant, kernel-checked via `decide`).

No artifact-type or schema change (ADR 0001 freeze): a certificate is a
plain dataclass serialized to a STATE FILE (beside the ledger, like
`guarantees-summary.json`) and committed to the ledger only through an
`Attestation.detail`/`kernel_hash` payload - never a new artifact type.

Parity discipline: `certificate_ok` is the Python MIRROR of the Lean
`verifyCertificate` (same rule, same earned-class derivation); the mirror
is pinned to the kernel by tests (`tests/test_certificates.py`: every
mirror-accepted certificate must kernel-accept, every mirror-rejected one
must kernel-reject - live cases skip-if-absent). The kernel, not the
mirror, is the verifier of record.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

from ..adapters.lean.backend import TOOLCHAIN_ID
from ..artifacts import sha256_hex
from .guarantees import CLASSIFIER_VERSION, ChainClassification

CERTIFICATES_TARGET_KIND = "lean4-guarantee-checker"
CERTIFICATES_LEAN = "lean/UVIL/Certificates.lean"


@dataclass
class ObligationCert:
    """Per-obligation certificate: the ADR 0011 conditions as data + the claim."""

    ref: str
    claimed_class: str
    has_evidence: bool
    lean_attested: bool
    beq_kernel_checked: bool
    smt_discharged: bool
    roundtrip_validated: bool
    chain_clean: bool
    d1_live: bool
    consistent: bool
    in_scope: bool
    smt_refuted: bool = False
    has_witness: bool = False


@dataclass
class GuaranteeCert:
    """The run-level certificate (producer output; kernel input)."""

    classifier_version: str
    obligations: list[ObligationCert] = field(default_factory=list)
    g4_claimed: bool = False
    # the producer-side summary of the decided/witnessed split (the kernel
    # checks the class-carrying part via the per-obligation G3 claims)
    g4_bar_met: bool = False

    def to_json(self) -> dict[str, object]:
        data: dict[str, object] = asdict(self)
        return data

    def to_json_text(self) -> str:
        return json.dumps(self.to_json(), sort_keys=True, indent=2) + "\n"


def emit_certificate(classification: ChainClassification) -> GuaranteeCert:
    """Produce the certificate from a classification (no re-walk: the
    per-entry `conditions` dict IS the evidence bucket summary)."""
    obligations = [
        ObligationCert(
            ref=e.ref,
            claimed_class=e.cls,
            has_evidence=e.conditions.get("has_evidence", False),
            lean_attested=e.lean_attested,
            beq_kernel_checked=e.conditions.get("beq_kernel_checked", False),
            smt_discharged=e.smt_status == "discharged",
            smt_refuted=e.smt_status == "refuted",
            has_witness=e.conditions.get("has_witness", False),
            roundtrip_validated=e.conditions.get("roundtrip_validated", False),
            chain_clean=e.conditions.get("chain_clean", False),
            d1_live=e.conditions.get("d1_live", False),
            consistent=e.conditions.get("consistent", False),
            in_scope=e.scope,
        )
        for e in classification.entries
    ]
    return GuaranteeCert(
        classifier_version=CLASSIFIER_VERSION,
        obligations=obligations,
        g4_claimed=classification.g4_emitted,
        g4_bar_met=classification.g4_emitted,
    )


# --- the Python mirror of lean/UVIL/Certificates.lean --------------------------


def expected_class(o: ObligationCert) -> str:
    if not o.has_evidence:
        return "G0"
    if not o.chain_clean or not o.consistent:
        return "G1"
    if o.lean_attested and o.beq_kernel_checked:
        if o.smt_discharged and o.roundtrip_validated and o.d1_live:
            return "G3"
        return "G2"
    return "G1"


def obligation_ok(o: ObligationCert) -> bool:
    return expected_class(o) == o.claimed_class


def g4_bar_consistent(c: GuaranteeCert) -> bool:
    in_scope = [o for o in c.obligations if o.in_scope]
    return not c.g4_claimed or (
        bool(in_scope)
        and all(
            o.consistent
            and (
                (o.smt_discharged and o.claimed_class == "G3")
                or (o.smt_refuted and o.has_witness and not o.smt_discharged)
            )
            for o in in_scope
        )
    )


def certificate_ok(c: GuaranteeCert) -> bool:
    """The Python mirror of `verifyCertificate` (the kernel is the verifier
    of record; this mirror exists for no-elan shape tests and fast negatives)."""
    return all(obligation_ok(o) for o in c.obligations) and g4_bar_consistent(c)


# --- kernel checking ------------------------------------------------------------


def certificates_lean_path() -> Path:
    """The verifier module source; prefers the in-repo Lake module, falling
    back to the wheel-bundled `uvil.lean_sources` resource (R5)."""
    from ..lean_sources import resolve_lean_resource

    here = Path(__file__).resolve()
    return resolve_lean_resource(
        here.parents[3] / "lean" / "UVIL" / "Certificates.lean", "Certificates.lean"
    )


def read_certificates_lean() -> str:
    """Read `Certificates.lean` safely within `open_lean_resource` lifetime."""
    from ..lean_sources import read_lean_resource

    here = Path(__file__).resolve()
    return read_lean_resource(
        here.parents[3] / "lean" / "UVIL" / "Certificates.lean", "Certificates.lean"
    )


def render_lean_check(cert: GuaranteeCert) -> str:
    """The standalone .lean file that kernel-checks one certificate: the
    verifier module + the concrete instance + a `decide`-closed theorem.
    A rejected claim compiles to an ERROR - that is the fail-loud path."""

    def lean_str(s: str) -> str:
        # Lean string literals are double-quoted; JSON's escaping rules
        # coincide for the characters these refs contain (ASCII + no controls)
        return json.dumps(s)

    terms = ", ".join(
        f"{{ ref := {lean_str(o.ref)}, claimedClass := {lean_str(o.claimed_class)}, "
        f"hasEvidence := {_bool(o.has_evidence)}, "
        f"leanAttested := {_bool(o.lean_attested)}, "
        f"beqKernelChecked := {_bool(o.beq_kernel_checked)}, "
        f"smtDischarged := {_bool(o.smt_discharged)}, "
        f"smtRefuted := {_bool(o.smt_refuted)}, "
        f"hasWitness := {_bool(o.has_witness)}, "
        f"roundtripValidated := {_bool(o.roundtrip_validated)}, "
        f"chainClean := {_bool(o.chain_clean)}, d1Live := {_bool(o.d1_live)}, "
        f"consistent := {_bool(o.consistent)}, inScope := {_bool(o.in_scope)} }}"
        for o in cert.obligations
    )
    return (
        read_certificates_lean()
        + "\nopen Uvil\n\n"
        + "-- decide's evaluation recurses over the obligation list; the default\n"
        + "-- recursion depth caps out around ~400 entries (X18's 591-obligation\n"
        + "-- certificate). Raising it is an ELABORATOR setting: the proof term\n"
        + "-- is still decided by the kernel, not trusted.\n"
        + "set_option maxRecDepth 100000\n\n"
        + f"def cert : Cert := {{ obligations := [{terms}], "
        f"g4Claimed := {_bool(cert.g4_claimed)}, g4BarMet := {_bool(cert.g4_bar_met)} }}\n"
        + "theorem cert_ok : verifyCertificate cert = true := by decide\n"
    )


def _bool(b: bool) -> str:
    return "true" if b else "false"


def certificates_kernel_hash(source: str) -> str:
    """sha256(combined verifier+cert source bytes + toolchain id) - the
    recorded attestation (same discipline as the D1 translator hash)."""
    return sha256_hex(source.encode("utf-8") + TOOLCHAIN_ID.encode("utf-8"))


def certify(
    classification: ChainClassification,
) -> tuple[GuaranteeCert, str, str]:
    """Kernel-check the certificate for a classification; returns
    (certificate, lean_source, kernel_hash).

    Raises `adapters.lean.backend.LeanNotInstalled` when elan is absent
    (skip-if-absent) and a hard RuntimeError when the kernel REJECTS the
    certificate (a rejected classification is never recorded - fail loud).
    The mirror must agree before the kernel is invoked (a mirror/kernel
    disagreement is a producer bug - fail loud, never paper over)."""
    from ..adapters.lean.backend import LeanBackend

    cert = emit_certificate(classification)
    if not certificate_ok(cert):
        raise RuntimeError(
            "the certificate mirror rejected the classification (producer "
            "bug - the claimed classes exceed the earned ones); refusing to "
            "record evidence (fail loud, R1)"
        )
    source = render_lean_check(cert)
    verdict = LeanBackend().check_batch([source])[0]
    if verdict.status != "attested":
        raise RuntimeError(
            "the pinned Lean kernel REJECTED the guarantee certificate "
            f"({verdict.status}) - refusing to record evidence (fail loud, R3)"
        )
    return cert, source, certificates_kernel_hash(source)
