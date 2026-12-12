"""Unified offline proof attestation replay (`lean-proof-term`, `isabelle-theory`, `alethe`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..artifacts import Proof, sha256_hex
from ..store import ContentStore


@dataclass(frozen=True)
class AttestOutcome:
    skipped: bool
    passed: bool
    toolchain_label: str
    proof_format: str
    computed_hash: str = ""
    recorded_hash: str | None = None
    expect_hash: str | None = None
    checks: list[tuple[str, bool]] = field(default_factory=list)
    output: str = ""
    skip_reason: str | None = None


def replay_proof(
    target: str,
    *,
    state: Path,
    expect_hash: str | None = None,
    problem_path: Path | None = None,
) -> AttestOutcome:
    """Replay a stored I5 proof artifact or `.lean` / `.thy` / `.alethe` file offline."""
    from ..adapters.isabelle.backend import (
        ISABELLE_VERSION_ID,
        IsabelleBackend,
        IsabelleNotInstalled,
    )
    from ..adapters.isabelle.backend import kernel_hash as isabelle_kernel_hash
    from ..adapters.lean.backend import TOOLCHAIN_ID, LeanBackend, LeanNotInstalled, kernel_hash
    from ..adapters.smt.alethe import (
        ALETHE_PROOF_FORMAT,
        CarcaraChecker,
        CarcaraNotInstalled,
        alethe_kernel_hash,
    )

    path = Path(target)
    inline: str
    recorded: str | None = None
    problem_smt2: str | None = None
    proof_format = "lean-proof-term"

    if path.exists() and path.suffix in (".lean", ".thy", ".alethe"):
        inline = path.read_text(encoding="utf-8")
        if path.suffix == ".lean":
            if inline.endswith("\n") and not (
                expect_hash is not None and kernel_hash(inline) == expect_hash
            ):
                inline = inline[:-1]
            proof_format = "lean-proof-term"
        elif path.suffix == ".thy":
            proof_format = "isabelle-theory"
        else:
            proof_format = ALETHE_PROOF_FORMAT
            if problem_path is None:
                raise ValueError("--problem <file.smt2> is required when replaying an .alethe file")
            problem_smt2 = problem_path.read_text(encoding="utf-8")
    else:
        store = ContentStore(state)
        model = store.get_artifact(target)
        if not isinstance(model, Proof):
            raise ValueError(f"attest requires a proof artifact, got {type(model).__name__}")
        if model.payload.inline is None or model.payload.format not in (
            "lean-proof-term",
            "isabelle-theory",
            ALETHE_PROOF_FORMAT,
        ):
            raise ValueError(
                "only lean-proof-term / isabelle-theory / alethe inline payloads are "
                f"replayable, got format={model.payload.format!r}"
            )
        proof_format = model.payload.format
        inline = model.payload.inline
        recorded = model.backend.kernel_hash
        if proof_format == ALETHE_PROOF_FORMAT:
            meta_problem = model.payload.metadata.get("problem_smt2")
            meta_hash = model.payload.metadata.get("problem_sha256")
            if problem_path is not None:
                problem_smt2 = problem_path.read_text(encoding="utf-8")
            elif isinstance(meta_problem, str):
                problem_smt2 = meta_problem
            else:
                raise ValueError(
                    "stored Alethe proof has no embedded problem_smt2; pass --problem <file.smt2>"
                )
            if isinstance(meta_hash, str) and sha256_hex(problem_smt2.encode("utf-8")) != meta_hash:
                raise ValueError("problem_smt2 SHA-256 does not match stored problem_sha256")

    if proof_format == "isabelle-theory":
        try:
            isa_backend = IsabelleBackend()
        except IsabelleNotInstalled as e:
            return AttestOutcome(
                skipped=True,
                passed=False,
                toolchain_label=ISABELLE_VERSION_ID,
                proof_format=proof_format,
                skip_reason=str(e),
            )
        exit0, output, _ = isa_backend.replay(inline)
        computed = isabelle_kernel_hash(inline)
        toolchain_label = ISABELLE_VERSION_ID
    elif proof_format == ALETHE_PROOF_FORMAT:
        assert problem_smt2 is not None
        try:
            carcara = CarcaraChecker()
        except CarcaraNotInstalled as e:
            return AttestOutcome(
                skipped=True,
                passed=False,
                toolchain_label="carcara",
                proof_format=proof_format,
                skip_reason=str(e),
            )
        verdict = carcara.verify(problem_smt2, inline)
        exit0 = verdict.valid
        output = verdict.output
        computed = alethe_kernel_hash(problem_smt2, inline, verdict.version)
        toolchain_label = f"carcara-{verdict.version}"
    else:
        try:
            backend = LeanBackend()
        except LeanNotInstalled as e:
            return AttestOutcome(
                skipped=True,
                passed=False,
                toolchain_label=TOOLCHAIN_ID,
                proof_format=proof_format,
                skip_reason=str(e),
            )
        exit0, output = backend.replay(inline)
        computed = kernel_hash(inline)
        toolchain_label = TOOLCHAIN_ID

    checks: list[tuple[str, bool]] = [("kernel exit-0", exit0)]
    if recorded is not None:
        checks.append(("kernel hash match", computed == recorded))
    if expect_hash is not None:
        checks.append(("expected hash match", computed == expect_hash))

    return AttestOutcome(
        skipped=False,
        passed=all(ok for _, ok in checks),
        toolchain_label=toolchain_label,
        proof_format=proof_format,
        computed_hash=computed,
        recorded_hash=recorded,
        expect_hash=expect_hash,
        checks=checks,
        output=output or "",
    )
