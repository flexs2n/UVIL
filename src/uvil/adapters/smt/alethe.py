"""Alethe proof certificates (cvc5) + independent Carcara proof checker.

Upgrades cvc5 `unsat` runs from solver-verdict G1 to independently verified
Alethe proof certificates (`checker.independent=True`, `kernel_hash` pinned
to problem + proof + Carcara version) when Carcara is installed, or records
unchecked Alethe payloads (`checker.independent=False`, `kernel_hash=None`)
when Carcara is absent (skip-if-absent, fail-loud on version mismatch or proof
rejection).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from ...artifacts import Diagnostic, Obligation, Proof, artifact_id, sha256_hex
from ...artifacts.proof import BackendDescriptor, Checker, ProofPayload

CARCARA_ENV_VAR = "UVIL_CARCARA"
PINNED_CARCARA = "1.1.0"
ALETHE_PROOF_FORMAT = "alethe"


class CarcaraNotInstalled(RuntimeError):
    """Carcara is not installed on this machine (skip-if-absent paths)."""


class CarcaraVersionMismatch(RuntimeError):
    """Present-but-unpinned Carcara binary (fail loud, ADR 0002)."""


@dataclass(frozen=True)
class CarcaraVerdict:
    valid: bool
    status: str  # "valid" | "holey" | "invalid" | "error" | "timeout"
    output: str
    version: str
    time_ms: int


def find_carcara(executable: str | None = None) -> str | None:
    """Locate Carcara via explicit path, `UVIL_CARCARA`, or PATH."""
    if executable:
        return executable if Path(executable).exists() else None
    override = os.environ.get(CARCARA_ENV_VAR)
    if override:
        if Path(override).exists():
            return override
        raise CarcaraNotInstalled(
            f"{CARCARA_ENV_VAR} points at a missing binary: {override} (pin: {PINNED_CARCARA})"
        )
    return shutil.which("carcara")


def parse_carcara_version(output: str) -> str:
    """Extract `major.minor.patch` from `carcara --version` output."""
    m = re.search(r"(\d+\.\d+\.\d+)", output)
    if m is None:
        raise CarcaraVersionMismatch(f"cannot determine carcara version from: {output!r}")
    return m.group(1)


def alethe_kernel_hash(problem_smt2: str, alethe_proof: str, checker_version: str) -> str:
    """Content hash binding problem SMT-LIB2 bytes, Alethe proof bytes, and Carcara version."""
    blob = (
        problem_smt2 + "\n---ALETHE---\n" + alethe_proof + "\n---CARCARA---\n" + checker_version
    ).encode("utf-8")
    return sha256_hex(blob)


class CarcaraChecker:
    """Pinned Carcara proof checker wrapper (`carcara check`)."""

    def __init__(self, executable: str | None = None) -> None:
        resolved = find_carcara(executable)
        if resolved is None:
            raise CarcaraNotInstalled(
                f"carcara is not installed (set {CARCARA_ENV_VAR} or install "
                f"carcara {PINNED_CARCARA})"
            )
        self.executable = resolved
        self.carcara_version = self._verify_version()

    def _verify_version(self) -> str:
        proc = subprocess.run(
            [self.executable, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=30,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        version = parse_carcara_version(out)
        if proc.returncode != 0 or version != PINNED_CARCARA:
            raise CarcaraVersionMismatch(
                f"carcara {version} is installed but the pin requires {PINNED_CARCARA} "
                "(docs/decisions/0002-tool-pinning.md)"
            )
        return version

    def verify(
        self, problem_smt2: str, alethe_proof: str, timeout_s: float = 60.0
    ) -> CarcaraVerdict:
        """Check an Alethe proof against its SMT-LIB2 problem file."""
        with tempfile.TemporaryDirectory(prefix="uvil-carcara-") as tmp:
            workdir = Path(tmp)
            problem_path = workdir / "problem.smt2"
            proof_path = workdir / "proof.alethe"
            problem_path.write_text(problem_smt2, encoding="utf-8", newline="\n")
            proof_path.write_text(alethe_proof, encoding="utf-8", newline="\n")
            start = time.perf_counter()
            try:
                proc = subprocess.run(
                    [self.executable, "check", str(proof_path), str(problem_path)],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                    timeout=timeout_s,
                )
            except subprocess.TimeoutExpired:
                return CarcaraVerdict(
                    valid=False,
                    status="timeout",
                    output=f"carcara exceeded {timeout_s}s timeout",
                    version=self.carcara_version,
                    time_ms=int((time.perf_counter() - start) * 1000),
                )
            elapsed_ms = int((time.perf_counter() - start) * 1000)
            output = (proc.stdout + "\n" + proc.stderr).strip()
            lowered = output.lower()
            if "holey" in lowered:
                return CarcaraVerdict(
                    valid=False,
                    status="holey",
                    output=output,
                    version=self.carcara_version,
                    time_ms=elapsed_ms,
                )
            if "invalid" in lowered:
                return CarcaraVerdict(
                    valid=False,
                    status="invalid",
                    output=output,
                    version=self.carcara_version,
                    time_ms=elapsed_ms,
                )
            if proc.returncode == 0 and "valid" in lowered:
                return CarcaraVerdict(
                    valid=True,
                    status="valid",
                    output=output,
                    version=self.carcara_version,
                    time_ms=elapsed_ms,
                )
            return CarcaraVerdict(
                valid=False,
                status="error",
                output=output or f"carcara exited {proc.returncode}",
                version=self.carcara_version,
                time_ms=elapsed_ms,
            )


def build_alethe_proof_artifact(
    obl: Obligation,
    *,
    solver_version: str,
    problem_smt2: str,
    alethe_proof: str,
    carcara: CarcaraChecker | None = None,
) -> tuple[Proof | None, Diagnostic | None]:
    """Build an I5 `Proof` for a cvc5 Alethe proof, checking with Carcara if provided.

    - If `carcara` is provided and accepts (`valid`), returns `(Proof(independent=True), None)`.
    - If `carcara` is provided and rejects (`holey`/`invalid`/`error`/`timeout`), fails loud
      with `(None, Diagnostic(kind="semantic-mismatch", ...))`.
    - If `carcara` is `None` (not installed), returns
      `(Proof(independent=False, kernel_hash=None), None)`.
    """
    obl_ref = artifact_id(obl)
    problem_hash = sha256_hex(problem_smt2.encode("utf-8"))
    if carcara is not None:
        verdict = carcara.verify(problem_smt2, alethe_proof)
        if not verdict.valid:
            return None, Diagnostic(
                obligation_ref=obl_ref,
                kind="semantic-mismatch",
                native_message=(
                    f"carcara rejected Alethe proof ({verdict.status}): {verdict.output[:300]}"
                ),
            )
        khash = alethe_kernel_hash(problem_smt2, alethe_proof, verdict.version)
        return (
            Proof(
                obligation_ref=obl_ref,
                backend=BackendDescriptor(name="cvc5", version=solver_version, kernel_hash=khash),
                payload=ProofPayload(
                    format=ALETHE_PROOF_FORMAT,
                    inline=alethe_proof,
                    metadata={
                        "problem_smt2": problem_smt2,
                        "problem_sha256": problem_hash,
                        "carcara_status": "valid",
                        "carcara_time_ms": verdict.time_ms,
                    },
                ),
                checker=Checker(entry="carcara check", independent=True, version=verdict.version),
            ),
            None,
        )

    return (
        Proof(
            obligation_ref=obl_ref,
            backend=BackendDescriptor(name="cvc5", version=solver_version, kernel_hash=None),
            payload=ProofPayload(
                format=ALETHE_PROOF_FORMAT,
                inline=alethe_proof,
                metadata={
                    "problem_smt2": problem_smt2,
                    "problem_sha256": problem_hash,
                    "carcara_status": "unchecked",
                },
            ),
            checker=Checker(entry="carcara check", independent=False, version=None),
        ),
        None,
    )
