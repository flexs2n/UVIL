"""Unified VC-extraction drivers for external verifiers (Dafny, Verus, ESBMC, Boogie, SMT2).

Bridges real-world codebases into UVIL by extracting solver-level SMT-LIB2 VC
dumps from pinned external verifiers (when available) or ingesting pre-dumped
`.smt2` files/directories, while preserving the existing core-AST subset
importers when sources stay in-subset.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from ..artifacts.diagnostic import Diagnostic, DiagnosticKind, Loc
from ._common import ImportResult
from .boogie.dafny import (
    DafnyFrontend,
    DafnyNotInstalled,
    DafnyTranslateError,
    DafnyVersionMismatch,
)
from .boogie.lower import import_module as import_boogie
from .esbmc.backend import EsbmcBackend, EsbmcNotInstalled, EsbmcVersionMismatch
from .smt.session import import_smt2_session
from .verus.importer import (
    VerusVersionMismatch,
    find_verus,
    import_verus,
    verify_verus_version,
)


def _error_result(filename: str, kind: str, message: str, line: int | None = None) -> ImportResult:
    diag_kind: DiagnosticKind = "semantic-mismatch" if kind == "semantic-mismatch" else "parse"
    return ImportResult(
        filename=filename,
        diagnostics=[
            Diagnostic(
                obligation_ref=None,
                kind=diag_kind,
                loc=Loc(file=filename, line=line),
                native_message=message,
            )
        ],
    )


def _merge_import_results(filename: str, parts: Sequence[ImportResult]) -> ImportResult:
    merged = ImportResult(filename=filename)
    used: dict[str, int] = {}
    for part in parts:
        merged.diagnostics.extend(part.diagnostics)
        for name, proc in part.procedures.items():
            count = used.get(name, 0) + 1
            used[name] = count
            unique = name if count == 1 else f"{name}_{count}"
            merged.procedures[unique] = proc
    return merged


def _import_smt2_path(path: Path, *, allow_raw: bool) -> ImportResult:
    if path.is_dir():
        smt_files = sorted(path.rglob("*.smt2"))
        if not smt_files:
            return _error_result(path.name, "parse", f"no .smt2 files found in directory {path}")
        parts = [
            import_smt2_session(
                f.read_text(encoding="utf-8", errors="replace"),
                filename=f.name,
                allow_raw=allow_raw,
            )
            for f in smt_files
        ]
        return _merge_import_results(path.name, parts)
    return import_smt2_session(
        path.read_text(encoding="utf-8", errors="replace"),
        filename=path.name,
        allow_raw=allow_raw,
    )


def _import_verus_vcs(path: Path, *, allow_raw: bool, extra_args: Sequence[str]) -> ImportResult:
    if path.suffix.lower() == ".smt2" or path.is_dir():
        return _import_smt2_path(path, allow_raw=allow_raw)
    source = path.read_text(encoding="utf-8", errors="replace")
    subset_res = import_verus(source, filename=path.name)
    if subset_res.ok and subset_res.procedures:
        return subset_res

    exe = find_verus()
    if exe is None:
        return subset_res
    try:
        verify_verus_version(exe)
    except VerusVersionMismatch as e:
        return _error_result(path.name, "semantic-mismatch", str(e))

    with tempfile.TemporaryDirectory(prefix="uvil-verus-smt-") as tmp:
        log_dir = Path(tmp) / "smt-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(
            [exe, "--log", "smt", "--log-dir", str(log_dir), *extra_args, str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=180,
        )
        smt_files = sorted(log_dir.rglob("*.smt2"))
        if not smt_files:
            msg = (proc.stderr or proc.stdout).strip() or "verus emitted no .smt2 VC logs"
            return _error_result(path.name, "parse", msg)
        parts = [
            import_smt2_session(
                f.read_text(encoding="utf-8", errors="replace"),
                filename=f"{path.name}:{f.name}",
                allow_raw=allow_raw,
            )
            for f in smt_files
        ]
        return _merge_import_results(path.name, parts)


def _import_esbmc_vcs(path: Path, *, allow_raw: bool, extra_args: Sequence[str]) -> ImportResult:
    if path.suffix.lower() == ".smt2" or path.is_dir():
        return _import_smt2_path(path, allow_raw=allow_raw)
    try:
        backend = EsbmcBackend()
    except (EsbmcNotInstalled, EsbmcVersionMismatch) as e:
        return _error_result(path.name, "semantic-mismatch", str(e))

    with tempfile.TemporaryDirectory(prefix="uvil-esbmc-smt-") as tmp:
        workdir = Path(tmp)
        smt_out = workdir / "vc.smt2"
        args = [
            backend.executable,
            "--smt-formula-only",
            "--output",
            str(smt_out),
            *extra_args,
            str(path.resolve()),
        ]
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=180,
            cwd=workdir,
        )
        if smt_out.exists() and smt_out.stat().st_size > 0:
            return import_smt2_session(
                smt_out.read_text(encoding="utf-8", errors="replace"),
                filename=path.name,
                allow_raw=allow_raw,
            )
        # Some ESBMC builds write to stdout when --smt-formula-only is passed
        combined = (proc.stdout or "").strip()
        if "(assert" in combined or "(declare-" in combined:
            return import_smt2_session(combined, filename=path.name, allow_raw=allow_raw)
        msg = (proc.stderr or proc.stdout).strip() or "esbmc emitted no SMT-LIB2 formula"
        return _error_result(path.name, "parse", msg)


def _import_boogie_vcs(path: Path, *, allow_raw: bool, extra_args: Sequence[str]) -> ImportResult:
    if path.suffix.lower() == ".smt2" or path.is_dir():
        return _import_smt2_path(path, allow_raw=allow_raw)
    source = path.read_text(encoding="utf-8", errors="replace")
    subset_res = import_boogie(source, filename=path.name)
    if subset_res.ok and subset_res.procedures:
        return subset_res

    boogie_exe = shutil.which("boogie")
    if boogie_exe is None:
        return subset_res
    with tempfile.TemporaryDirectory(prefix="uvil-boogie-smt-") as tmp:
        smt_out = Path(tmp) / "boogie.smt2"
        proc = subprocess.run(
            [boogie_exe, "/nologo", f"/proverLog:{smt_out}", *extra_args, str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=180,
        )
        if smt_out.exists() and smt_out.stat().st_size > 0:
            return import_smt2_session(
                smt_out.read_text(encoding="utf-8", errors="replace"),
                filename=path.name,
                allow_raw=allow_raw,
            )
        msg = (proc.stderr or proc.stdout).strip() or "boogie emitted no proverLog"
        return _error_result(path.name, "parse", msg)


def import_vc_source(
    path: Path,
    *,
    source_format: str = "auto",
    allow_raw: bool = True,
    extra_args: Sequence[str] = (),
) -> ImportResult:
    """Import VCs from `.smt2`, `.dfy`, `.bpl`, `.rs`, `.c`, or an `.smt2` directory.

    `source_format` may be `"auto"`, `"smt2"`, `"dafny"`, `"boogie"`, `"verus"`,
    or `"esbmc"`.
    """
    fmt = source_format.lower().strip()
    if fmt == "auto":
        if path.is_dir():
            fmt = "smt2"
        else:
            ext = path.suffix.lower()
            ext_map = {
                ".smt2": "smt2",
                ".dfy": "dafny",
                ".bpl": "boogie",
                ".rs": "verus",
                ".c": "esbmc",
            }
            fmt = ext_map.get(ext, "")
            if not fmt:
                return _error_result(
                    path.name,
                    "parse",
                    f"unsupported VC source extension {ext!r} for {path}",
                )

    if fmt == "smt2":
        return _import_smt2_path(path, allow_raw=allow_raw)
    if fmt == "dafny":
        if path.suffix.lower() == ".smt2" or path.is_dir():
            return _import_smt2_path(path, allow_raw=allow_raw)
        try:
            return DafnyFrontend().extract_vcs(path, allow_raw=allow_raw)
        except (DafnyNotInstalled, DafnyVersionMismatch, DafnyTranslateError) as e:
            kind = "semantic-mismatch" if isinstance(e, DafnyVersionMismatch) else "parse"
            return _error_result(path.name, kind, str(e))
    if fmt == "verus":
        return _import_verus_vcs(path, allow_raw=allow_raw, extra_args=extra_args)
    if fmt == "esbmc":
        return _import_esbmc_vcs(path, allow_raw=allow_raw, extra_args=extra_args)
    if fmt == "boogie":
        return _import_boogie_vcs(path, allow_raw=allow_raw, extra_args=extra_args)
    return _error_result(
        path.name,
        "parse",
        f"unknown VC source format {source_format!r} (expected auto/smt2/dafny/boogie/verus/esbmc)",
    )
