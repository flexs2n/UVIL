"""Solver backends: in-process z3 (pinned) and optional subprocess cvc5.

Verdict mapping is total and fail-loud: `unsat -> discharged`, `sat -> refuted`,
`unknown -> unknown` (+ I7), `timeout -> timeout` (+ I7). **No code path may
upgrade an unknown/timeout verdict to discharged** - `verdict_status` is the
single mapping point and is unit-tested for that invariant.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from ...artifacts import ObligationStatus

if TYPE_CHECKING:
    from ...artifacts import Obligation

CVC5_ENV_VAR = "UVIL_CVC5"

# Hard pin per docs/decisions/0002-tool-pinning.md (z3-solver pip wheel).
PINNED_Z3 = "5.1.0"
PINNED_CVC5 = "1.2.1"

VerdictStatus = Literal["unsat", "sat", "unknown", "timeout"]


class Cvc5VersionMismatch(RuntimeError):
    """A present-but-unpinned cvc5 binary - hard error, never a warning."""


@dataclass(frozen=True)
class SmtVerdict:
    status: VerdictStatus
    model: str | None
    solver_version: str
    time_ms: int | None
    proof: str | None = None


class SmtProcessError(ValueError):
    """The solver could not process the obligation (e.g. an ill-sorted script).

    A ValueError so `check()`'s existing I7 handler records the failure and
    keeps the obligation open - externally-authored input must fail loud, not
    crash the run.
    """


def verdict_status(verdict: SmtVerdict) -> ObligationStatus:
    """The single verdict->status mapping point. Unknown/timeout never discharge.

    `unknown` maps to `open` (the I4 model has no unknown status): the obligation
    stays open and an I7 diagnostic of kind=unknown travels with it.
    """
    mapping: dict[VerdictStatus, ObligationStatus] = {
        "unsat": "discharged",
        "sat": "refuted",
        "unknown": "open",
        "timeout": "timeout",
    }
    return mapping[verdict.status]


class Z3Backend:
    name = "z3"

    def __init__(self) -> None:
        import z3  # type: ignore[import-untyped]

        version = z3.get_version_string()
        if version != PINNED_Z3:
            raise RuntimeError(
                f"z3-solver {version} is installed but the pin requires {PINNED_Z3} "
                "(docs/decisions/0002-tool-pinning.md)"
            )
        self._z3 = z3

    def run(
        self,
        assertions: str,
        solver_ms: int | None = None,
        *,
        produce_proof: bool = False,
    ) -> SmtVerdict:
        import time

        z3 = self._z3
        start = time.perf_counter()
        if produce_proof:
            ctx = z3.Context(proof=True)
            solver = z3.Solver(ctx=ctx)
        else:
            solver = z3.Solver()
        if solver_ms is not None:
            solver.set("timeout", solver_ms)
        proof_text: str | None = None
        try:
            solver.from_string(assertions)
            result = solver.check()
            model = str(solver.model().sexpr()) if result == z3.sat else None
            if result == z3.unsat and produce_proof:
                proof_text = str(solver.proof().sexpr())
            if result == z3.sat:
                reason = ""
            else:
                reason = str(solver.reason_unknown())
        except z3.Z3Exception as e:
            # ill-sorted/out-of-theory scripts (external input) fail loud here
            # and map to an I7 in check(); the obligation never crashes a run
            raise SmtProcessError(str(e)) from e
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        if result == z3.sat:
            status: VerdictStatus = "sat"
        elif result == z3.unsat:
            status = "unsat"
        else:
            status = "timeout" if "timeout" in reason.lower() else "unknown"
        return SmtVerdict(
            status=status,
            model=model,
            solver_version=z3.get_version_string(),
            time_ms=elapsed_ms,
            proof=proof_text,
        )


class Cvc5Backend:
    name = "cvc5"

    def __init__(self, executable: str | None = None) -> None:
        resolved = executable or os.environ.get(CVC5_ENV_VAR)
        if not resolved:
            raise RuntimeError(
                f"cvc5 backend is optional: set {CVC5_ENV_VAR} to a pinned cvc5 binary"
            )
        self.executable = resolved
        self.cvc5_version = self._verify_version()

    def _verify_version(self) -> str:
        proc = subprocess.run(
            [self.executable, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        for token in (proc.stdout + proc.stderr).split():
            if token and token[0].isdigit():
                if token != PINNED_CVC5:
                    raise Cvc5VersionMismatch(
                        f"cvc5 {token} is installed but the pin requires {PINNED_CVC5} "
                        "(docs/decisions/0002-tool-pinning.md)"
                    )
                return token
        raise Cvc5VersionMismatch(
            f"cannot determine cvc5 version from: {(proc.stdout + proc.stderr)!r}"
        )

    def version(self) -> str:
        return self.cvc5_version

    def run(
        self,
        script: str,
        solver_ms: int | None = None,
        *,
        produce_proof: bool = False,
    ) -> SmtVerdict:
        import time

        args = [self.executable, "--produce-models", "--force-logic=ALL"]
        if produce_proof:
            args.extend(
                [
                    "--produce-proofs",
                    "--dump-proofs",
                    "--proof-format-mode=alethe",
                    "--proof-granularity=theory-rewrite",
                ]
            )
        timeout_s: float | None = None
        if solver_ms is not None:
            args.append(f"--tlimit={solver_ms}")
            timeout_s = max(5.0, (solver_ms / 1000.0) + 5.0)
        with tempfile.NamedTemporaryFile("w", suffix=".smt2", delete=False, encoding="utf-8") as f:
            f.write(script)
            path = Path(f.name)
        try:
            start = time.perf_counter()
            try:
                proc = subprocess.run(
                    [*args, str(path)],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=timeout_s,
                )
            except subprocess.TimeoutExpired:
                return SmtVerdict(
                    status="timeout",
                    model=None,
                    solver_version=self.cvc5_version,
                    time_ms=int((time.perf_counter() - start) * 1000),
                )
            elapsed_ms = int((time.perf_counter() - start) * 1000)
        finally:
            path.unlink(missing_ok=True)
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        return self._parse_output(combined, elapsed_ms, produce_proof=produce_proof)

    def _parse_output(
        self, output: str, elapsed_ms: int, *, produce_proof: bool = False
    ) -> SmtVerdict:
        lines = [
            ln.strip() for ln in output.splitlines() if ln.strip() and not ln.startswith("cvc5")
        ]
        for i, line in enumerate(lines):
            if line in ("sat", "unsat", "unknown"):
                status: VerdictStatus = line  # type: ignore[assignment]
                model = self._extract_model(lines[i + 1 :]) if line == "sat" else None
                proof: str | None = None
                if line == "unsat" and produce_proof:
                    tail = lines[i + 1 :]
                    if tail:
                        proof = "\n".join(tail)
                return SmtVerdict(
                    status=status,
                    model=model,
                    solver_version=self.cvc5_version,
                    time_ms=elapsed_ms,
                    proof=proof,
                )
        if "timeout" in output.lower() or "interrupted" in output.lower():
            return SmtVerdict(
                status="timeout",
                model=None,
                solver_version=self.cvc5_version,
                time_ms=elapsed_ms,
            )
        # no verdict line at all: treat as unknown, never as success
        return SmtVerdict(
            status="unknown", model=None, solver_version=self.cvc5_version, time_ms=elapsed_ms
        )

    @staticmethod
    def _extract_model(lines: list[str]) -> str:
        return "\n".join(lines) if lines else "(model unavailable)"


class SmtBackend:
    """Minimal common interface so check/strength probes need no per-backend branching."""

    def __init__(self, backend: str) -> None:
        if backend == "z3":
            self._z3: Z3Backend | None = Z3Backend()
            self._cvc5: Cvc5Backend | None = None
            self.version = PINNED_Z3
        elif backend == "cvc5":
            self._z3 = None
            self._cvc5 = Cvc5Backend()
            self.version = self._cvc5.version()
        else:
            raise ValueError(f"unknown backend: {backend!r} (expected 'z3' or 'cvc5')")

    def run(
        self,
        obl: Obligation,
        budget: int | None,
        *,
        raw_script: str | None = None,
        produce_proof: bool = False,
    ) -> SmtVerdict:
        from .encode import encode_assertions, encode_script

        if raw_script is not None:
            if self._z3 is not None:
                return self._z3.run(raw_script, solver_ms=budget, produce_proof=produce_proof)
            assert self._cvc5 is not None
            filtered_lines = [
                ln for ln in raw_script.splitlines() if not ln.lstrip().startswith("(set-option ")
            ]
            script = "\n".join(filtered_lines).rstrip() + "\n(check-sat)\n(get-model)\n"
            return self._cvc5.run(script, solver_ms=budget, produce_proof=produce_proof)

        if self._z3 is not None:
            return self._z3.run(
                encode_assertions(obl), solver_ms=budget, produce_proof=produce_proof
            )
        assert self._cvc5 is not None
        return self._cvc5.run(encode_script(obl), solver_ms=budget, produce_proof=produce_proof)
