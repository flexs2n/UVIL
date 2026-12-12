"""Project-level configuration, discovery, git-diff filtering, verification, and SARIF output."""

from __future__ import annotations

import fnmatch
import json
import shlex
import subprocess
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .adapters._common import ImportResult
from .adapters.boogie.dafny import (
    DafnyFrontend,
    DafnyNotInstalled,
    DafnyTranslateError,
    DafnyVersionMismatch,
    subset_slice,
)
from .adapters.boogie.lower import import_module as import_boogie
from .adapters.boogie.parser import BoogieParseError
from .adapters.esbmc.import_c import import_c
from .adapters.lean.backend import LeanNotInstalled
from .adapters.smt.session import collect_raw_scripts, import_smt2_session, is_raw_smt2_obligation
from .adapters.strata.importer import import_strata
from .adapters.vc_drivers import import_vc_source
from .adapters.verus.importer import import_verus
from .artifacts import Counterexample, Diagnostic, Obligation, Proof, artifact_id
from .artifacts.diagnostic import DiagnosticKind, Loc
from .check.core import check, record
from .check.lean import check_lean, record_lean
from .ledger import Ledger
from .protocol import check_incremental
from .render import to_common_json
from .store import ContentStore

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".uvil",
        ".venv",
        "venv",
        "target",
        "build",
        "node_modules",
        "__pycache__",
        ".mypy_cache",
    }
)
_SUPPORTED_EXTS = frozenset({".bpl", ".dfy", ".st", ".rs", ".c", ".smt2"})


@dataclass(frozen=True)
class ProjectConfig:
    name: str = "uvil-project"
    state: Path = Path(".uvil")
    backend: str = "z3"
    incremental: bool = True
    discipline: str = "none"
    timeout_s: float | None = None
    proofs: bool = False
    escalate_lean: bool = False
    dafny_mode: str = "auto"  # "auto" | "subset" | "prover-log"
    include: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    compile_commands: str | None = None


def render_default_uvil_toml(name: str = "uvil-project") -> str:
    """Render a clean starter `uvil.toml` manifest."""
    return (
        "[project]\n"
        f'name = "{name}"\n'
        'state = ".uvil"\n\n'
        "[verify]\n"
        'backend = "z3"\n'
        "incremental = true\n"
        'discipline = "none"\n'
        "proofs = false\n"
        "escalate_lean = false\n"
        'dafny_mode = "auto"\n'
        "# timeout_s = 5.0\n"
        '# include = ["src/**", "verify/**"]\n'
        '# exclude = ["**/target/**"]\n'
        '# compile_commands = "build/compile_commands.json"\n'
    )


def load_project_config(root: Path) -> ProjectConfig:
    """Load `root / 'uvil.toml'` if present, validating all settings fail-loud."""
    cfg_path = root / "uvil.toml"
    if not cfg_path.exists():
        return ProjectConfig(name=root.resolve().name or "uvil-project")
    raw = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    proj = raw.get("project", {})
    ver = raw.get("verify", {})
    if not isinstance(proj, dict) or not isinstance(ver, dict):
        raise ValueError(f"{cfg_path}: [project] and [verify] sections must be tables")

    name = str(proj.get("name", root.resolve().name or "uvil-project"))
    state_raw = proj.get("state", ".uvil")
    state = Path(str(state_raw))

    backend = str(ver.get("backend", "z3"))
    if backend not in ("z3", "cvc5"):
        raise ValueError(
            f"{cfg_path}: invalid verify.backend {backend!r} (expected 'z3' or 'cvc5')"
        )
    discipline = str(ver.get("discipline", "none"))
    if discipline not in ("none", "roundtrip"):
        raise ValueError(
            f"{cfg_path}: invalid verify.discipline {discipline!r} (expected 'none' or 'roundtrip')"
        )
    dafny_mode = str(ver.get("dafny_mode", "auto"))
    if dafny_mode not in ("auto", "subset", "prover-log"):
        raise ValueError(
            f"{cfg_path}: invalid verify.dafny_mode {dafny_mode!r} "
            "(expected 'auto', 'subset', or 'prover-log')"
        )
    timeout_raw = ver.get("timeout_s")
    timeout_s: float | None = None
    if timeout_raw is not None:
        timeout_s = float(timeout_raw)
        if timeout_s <= 0:
            raise ValueError(f"{cfg_path}: verify.timeout_s must be positive")

    include_raw = ver.get("include", [])
    exclude_raw = ver.get("exclude", [])
    if not isinstance(include_raw, list) or not isinstance(exclude_raw, list):
        raise ValueError(f"{cfg_path}: verify.include and verify.exclude must be lists")

    cc_raw = ver.get("compile_commands")
    return ProjectConfig(
        name=name,
        state=state,
        backend=backend,
        incremental=bool(ver.get("incremental", True)),
        discipline=discipline,
        timeout_s=timeout_s,
        proofs=bool(ver.get("proofs", False)),
        escalate_lean=bool(ver.get("escalate_lean", False)),
        dafny_mode=dafny_mode,
        include=tuple(str(x) for x in include_raw),
        exclude=tuple(str(x) for x in exclude_raw),
        compile_commands=str(cc_raw) if cc_raw is not None else None,
    )


def load_compile_commands(cc_path: Path) -> dict[Path, list[str]]:
    """Parse a Clang/CMake `compile_commands.json` into `{source_path: [flags...]}`."""
    data = json.loads(cc_path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{cc_path}: compile_commands.json root must be a JSON array")
    out: dict[Path, list[str]] = {}
    for entry in data:
        if not isinstance(entry, dict):
            continue
        directory = Path(str(entry.get("directory", cc_path.parent)))
        file_str = entry.get("file")
        if not isinstance(file_str, str):
            continue
        src_path = Path(file_str)
        if not src_path.is_absolute():
            src_path = (directory / src_path).resolve()
        else:
            src_path = src_path.resolve()
        raw_args = entry.get("arguments")
        if isinstance(raw_args, list):
            tokens = [str(a) for a in raw_args]
        elif isinstance(entry.get("command"), str):
            tokens = shlex.split(entry["command"])
        else:
            tokens = []
        flags: list[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok.startswith(("-I", "-D")) and len(tok) > 2:
                flags.append(tok)
            elif tok in ("-I", "-D", "-isystem") and i + 1 < len(tokens):
                flags.extend([tok, tokens[i + 1]])
                i += 1
            i += 1
        out[src_path] = flags
    return out


def git_changed_files(root: Path, git_ref: str | None = None) -> set[Path]:
    """Return resolved paths of modified/added/untracked files under `root`."""
    resolved_root = root.resolve()
    changed: set[Path] = set()
    ref = git_ref or "HEAD"
    diff_proc = subprocess.run(
        ["git", "-C", str(resolved_root), "diff", "--name-only", "--diff-filter=ACMRT", ref],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    if diff_proc.returncode == 0:
        for line in diff_proc.stdout.splitlines():
            p = line.strip()
            if p:
                changed.add((resolved_root / p).resolve())
    status_proc = subprocess.run(
        ["git", "-C", str(resolved_root), "status", "--porcelain"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    if status_proc.returncode == 0:
        for line in status_proc.stdout.splitlines():
            if len(line) < 4:
                continue
            raw_path = line[3:].strip()
            if " -> " in raw_path:
                raw_path = raw_path.split(" -> ", 1)[1]
            if raw_path:
                changed.add((resolved_root / raw_path).resolve())
    return changed


def _matches_patterns(rel_posix: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(rel_posix, pat) for pat in patterns)


def _is_verus_rust_file(path: Path) -> bool:
    try:
        return "verus!" in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def _is_c_harness(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return "__VERIFIER_assert" in text or "assert(" in text


def discover_targets(
    root: Path,
    config: ProjectConfig,
    *,
    paths: Sequence[Path] | None = None,
    changed: bool = False,
    git_ref: str | None = None,
    compile_commands_path: Path | None = None,
) -> tuple[list[Path], dict[Path, list[str]]]:
    """Discover verifiable source files and any per-file C compile flags."""
    resolved_root = root.resolve()
    cc_flags: dict[Path, list[str]] = {}
    cc_candidate = compile_commands_path
    if cc_candidate is None and config.compile_commands is not None:
        cc_candidate = (
            Path(config.compile_commands)
            if Path(config.compile_commands).is_absolute()
            else resolved_root / config.compile_commands
        )
    if cc_candidate is not None and cc_candidate.exists():
        cc_flags = load_compile_commands(cc_candidate)

    explicit_files: set[Path] = set()
    candidates: list[Path] = []
    if paths:
        for p in paths:
            rp = p if p.is_absolute() else (resolved_root / p)
            if rp.is_file():
                resolved = rp.resolve()
                explicit_files.add(resolved)
                candidates.append(resolved)
            elif rp.is_dir():
                for child in sorted(rp.rglob("*")):
                    if (
                        child.is_file()
                        and child.suffix.lower() in _SUPPORTED_EXTS
                        and not any(part in _SKIP_DIRS for part in child.parts)
                    ):
                        candidates.append(child.resolve())
            else:
                raise FileNotFoundError(f"target path does not exist: {p}")
    else:
        for child in sorted(resolved_root.rglob("*")):
            if not child.is_file() or child.suffix.lower() not in _SUPPORTED_EXTS:
                continue
            try:
                rel_parts = child.relative_to(resolved_root).parts
            except ValueError:
                rel_parts = child.parts
            if any(part in _SKIP_DIRS for part in rel_parts):
                continue
            candidates.append(child.resolve())
        for c_path in sorted(cc_flags):
            if c_path.exists() and c_path not in candidates:
                candidates.append(c_path)

    deduped: list[Path] = []
    seen: set[Path] = set()
    for c in candidates:
        if c not in seen:
            seen.add(c)
            deduped.append(c)

    changed_set: set[Path] | None = None
    if changed or git_ref is not None:
        changed_set = git_changed_files(resolved_root, git_ref=git_ref)

    filtered: list[Path] = []
    for path in deduped:
        if changed_set is not None and path not in changed_set:
            continue
        if path not in explicit_files:
            try:
                rel_posix = path.relative_to(resolved_root).as_posix()
            except ValueError:
                rel_posix = path.as_posix()
            if config.include and not _matches_patterns(rel_posix, config.include):
                continue
            if config.exclude and _matches_patterns(rel_posix, config.exclude):
                continue
            if path.suffix.lower() == ".rs" and not _is_verus_rust_file(path):
                continue
            if path.suffix.lower() == ".c" and not _is_c_harness(path):
                continue
        filtered.append(path)
    return filtered, cc_flags


def _import_single_file(
    path: Path, *, dafny_mode: str, c_flags: Sequence[str]
) -> tuple[ImportResult, int | None]:
    ext = path.suffix.lower()
    if ext == ".bpl":
        return (
            import_boogie(path.read_text(encoding="utf-8", errors="replace"), filename=path.name),
            None,
        )
    if ext == ".st":
        return (
            import_strata(path.read_text(encoding="utf-8", errors="replace"), filename=path.name),
            None,
        )
    if ext == ".smt2":
        return (
            import_smt2_session(
                path.read_text(encoding="utf-8", errors="replace"),
                filename=path.name,
                allow_raw=True,
            ),
            None,
        )
    if ext == ".rs":
        return import_vc_source(path, source_format="verus", allow_raw=True), None
    if ext == ".c":
        c_res = import_c(path.read_text(encoding="utf-8", errors="replace"), filename=path.name)
        if c_res.ok and c_res.harnesses:
            from .adapters._common import ProcedureImport

            return (
                ImportResult(
                    filename=path.name,
                    procedures={
                        h.name: ProcedureImport(
                            name=h.name, program=h.program, spec=h.spec, obligations=h.obligations
                        )
                        for h in c_res.harnesses
                    },
                ),
                None,
            )
        if c_flags:
            return (
                import_vc_source(path, source_format="esbmc", allow_raw=True, extra_args=c_flags),
                None,
            )
        return ImportResult(filename=path.name, diagnostics=list(c_res.diagnostics)), None
    if ext == ".dfy":
        frontend = DafnyFrontend()
        if dafny_mode == "prover-log":
            smt2_text, dfy_errors, _mv = frontend.dump_prover_log_with_hints(path)
            hint_line = dfy_errors[0].line if dfy_errors else None
            return (
                import_smt2_session(smt2_text, filename=path.name, allow_raw=True),
                hint_line,
            )
        try:
            boogie_text = frontend.translate(path)
            sliced, _dropped = subset_slice(boogie_text)
            subset_res = import_boogie(sliced, filename=path.name)
        except (DafnyNotInstalled, DafnyVersionMismatch) as e:
            kind: DiagnosticKind = (
                "semantic-mismatch" if isinstance(e, DafnyVersionMismatch) else "parse"
            )
            return (
                ImportResult(
                    filename=path.name,
                    diagnostics=[
                        Diagnostic(
                            obligation_ref=None,
                            kind=kind,
                            loc=Loc(file=path.name),
                            native_message=str(e),
                        )
                    ],
                ),
                None,
            )
        except (DafnyTranslateError, BoogieParseError) as e:
            if dafny_mode == "subset":
                return (
                    ImportResult(
                        filename=path.name,
                        diagnostics=[
                            Diagnostic(
                                obligation_ref=None,
                                kind="parse",
                                loc=Loc(file=path.name),
                                native_message=str(e),
                            )
                        ],
                    ),
                    None,
                )
            smt2_text, dfy_errors, _mv = frontend.dump_prover_log_with_hints(path)
            hint_line = dfy_errors[0].line if dfy_errors else None
            return import_smt2_session(smt2_text, filename=path.name, allow_raw=True), hint_line

        if subset_res.ok and subset_res.procedures:
            return subset_res, None
        if dafny_mode == "auto":
            smt2_text, dfy_errors, _mv = frontend.dump_prover_log_with_hints(path)
            hint_line = dfy_errors[0].line if dfy_errors else None
            return import_smt2_session(smt2_text, filename=path.name, allow_raw=True), hint_line
        return subset_res, None
    return import_verus(
        path.read_text(encoding="utf-8", errors="replace"), filename=path.name
    ), None


@dataclass
class FileVerificationReport:
    path: str
    obligations: int = 0
    discharged: int = 0
    refuted: int = 0
    open: int = 0
    timeout: int = 0
    reused: int = 0
    recomputed: int = 0
    lean_attested: int = 0
    proofs: int = 0
    diagnostics: list[dict[str, Any]] = field(default_factory=list)
    counterexamples: list[dict[str, Any]] = field(default_factory=list)
    verdicts: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ProjectReport:
    root: str
    backend: str
    incremental: bool
    files: list[FileVerificationReport] = field(default_factory=list)
    total_obligations: int = 0
    discharged: int = 0
    refuted: int = 0
    open: int = 0
    timeout: int = 0
    reused: int = 0
    recomputed: int = 0
    proofs: int = 0
    lean_attested: int = 0
    lean_skipped: bool = False
    merkle: dict[str, object] = field(default_factory=dict)
    ledger_head: str | None = None
    ledger_entries: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "root": self.root,
            "backend": self.backend,
            "incremental": self.incremental,
            "ok": self.refuted == 0
            and self.open == 0
            and self.timeout == 0
            and all(not f.diagnostics for f in self.files),
            "summary": {
                "files": len(self.files),
                "obligations": self.total_obligations,
                "discharged": self.discharged,
                "refuted": self.refuted,
                "open": self.open,
                "timeout": self.timeout,
                "reused": self.reused,
                "recomputed": self.recomputed,
                "proofs": self.proofs,
                "lean_attested": self.lean_attested,
                "lean_skipped": self.lean_skipped,
            },
            "merkle": self.merkle,
            "ledger": {
                "head": self.ledger_head,
                "entries": self.ledger_entries,
            },
            "files": [
                {
                    "path": f.path,
                    "obligations": f.obligations,
                    "discharged": f.discharged,
                    "refuted": f.refuted,
                    "open": f.open,
                    "timeout": f.timeout,
                    "reused": f.reused,
                    "recomputed": f.recomputed,
                    "lean_attested": f.lean_attested,
                    "proofs": f.proofs,
                    "verdicts": f.verdicts,
                    "counterexamples": f.counterexamples,
                    "diagnostics": f.diagnostics,
                }
                for f in self.files
            ],
        }


def verify_project(
    root: Path = Path("."),
    *,
    paths: Sequence[Path] | None = None,
    changed: bool = False,
    git_ref: str | None = None,
    backend: str | None = None,
    incremental: bool | None = None,
    discipline: str | None = None,
    timeout_s: float | None = None,
    proofs: bool | None = None,
    escalate_lean: bool | None = None,
    dafny_mode: str | None = None,
    compile_commands: Path | None = None,
    state: Path | None = None,
) -> ProjectReport:
    """Discover and verify all matching targets under `root`, recording into CAS/ledger."""
    resolved_root = root.resolve()
    config = load_project_config(resolved_root)

    eff_backend = backend or config.backend
    eff_incremental = config.incremental if incremental is None else incremental
    eff_discipline = discipline or config.discipline
    eff_timeout_s = config.timeout_s if timeout_s is None else timeout_s
    eff_proofs = config.proofs if proofs is None else proofs
    eff_escalate_lean = config.escalate_lean if escalate_lean is None else escalate_lean
    eff_dafny_mode = dafny_mode or config.dafny_mode
    eff_state = state or (
        config.state if config.state.is_absolute() else (resolved_root / config.state)
    )
    timeout_ms = int(eff_timeout_s * 1000) if eff_timeout_s is not None else None

    targets, cc_flags = discover_targets(
        resolved_root,
        config,
        paths=paths,
        changed=changed,
        git_ref=git_ref,
        compile_commands_path=compile_commands,
    )

    store = ContentStore(eff_state)
    ledger = Ledger(eff_state / "ledger.jsonl")
    ledger.path.touch(exist_ok=True)

    file_reports: dict[str, FileVerificationReport] = {}
    file_hint_lines: dict[str, int] = {}
    obl_to_file: dict[str, str] = {}
    all_obligations: list[Obligation] = []
    all_raw_scripts: dict[str, str] = {}

    for target in targets:
        try:
            rel_str = target.relative_to(resolved_root).as_posix()
        except ValueError:
            rel_str = target.as_posix()
        rep = FileVerificationReport(path=rel_str)
        file_reports[rel_str] = rep
        imported, hint_line = _import_single_file(
            target, dafny_mode=eff_dafny_mode, c_flags=cc_flags.get(target, ())
        )
        if hint_line is not None:
            file_hint_lines[rel_str] = hint_line
        for diag in imported.diagnostics:
            rep.diagnostics.append(to_common_json(diag))
        for proc in imported.procedures.values():
            store.put_artifact(proc.program)
            store.put_artifact(proc.spec)
            for obl in proc.obligations:
                store.put_artifact(obl)
                all_obligations.append(obl)
                obl_to_file[artifact_id(obl)] = rel_str
                rep.obligations += 1
        all_raw_scripts.update(collect_raw_scripts(imported))

    report = ProjectReport(
        root=str(resolved_root),
        backend=eff_backend,
        incremental=eff_incremental,
        files=list(file_reports.values()),
        total_obligations=len(all_obligations),
    )

    if all_obligations:
        if eff_incremental:
            inc = check_incremental(
                all_obligations,
                store,
                ledger,
                backend=eff_backend,
                timeout_ms=timeout_ms,
                discipline=eff_discipline,
                raw_scripts=all_raw_scripts,
                produce_proofs=eff_proofs,
            )
            chk = inc.result
            reused_set = set(inc.reused)
            report.reused = len(inc.reused)
            report.recomputed = len(inc.recomputed)
            report.merkle = dict(inc.merkle)
        else:
            chk = check(
                all_obligations,
                backend=eff_backend,
                timeout_ms=timeout_ms,
                discipline=eff_discipline,
                store=store,
                raw_scripts=all_raw_scripts,
                produce_proofs=eff_proofs,
            )
            record(chk, store, ledger)
            reused_set = set()
            report.recomputed = len(all_obligations)

        assert chk.run is not None
        cex_by_obl: dict[str, list[Counterexample]] = {}
        for cex in chk.counterexamples:
            cex_by_obl.setdefault(cex.obligation_ref, []).append(cex)
        proof_by_obl: dict[str, list[Proof]] = {}
        for proof in chk.proofs:
            proof_by_obl.setdefault(proof.obligation_ref, []).append(proof)
        diag_by_obl: dict[str, list[Diagnostic]] = {}
        for diag in chk.diagnostics:
            if diag.obligation_ref:
                diag_by_obl.setdefault(diag.obligation_ref, []).append(diag)

        for verdict in chk.run.verdicts:
            rel_str = obl_to_file[verdict.obligation_ref]
            rep = file_reports[rel_str]
            is_cached = verdict.obligation_ref in reused_set
            if is_cached:
                rep.reused += 1
            else:
                rep.recomputed += 1
            rep.verdicts.append(
                {
                    "obligation_ref": verdict.obligation_ref,
                    "status": verdict.status,
                    "time_ms": verdict.time_ms,
                    "cached": is_cached,
                }
            )
            if verdict.status == "discharged":
                rep.discharged += 1
                report.discharged += 1
            elif verdict.status == "refuted":
                rep.refuted += 1
                report.refuted += 1
            elif verdict.status == "timeout":
                rep.timeout += 1
                report.timeout += 1
            else:
                rep.open += 1
                report.open += 1
            for cex in cex_by_obl.get(verdict.obligation_ref, []):
                rep.counterexamples.append(to_common_json(cex))
            for diag in diag_by_obl.get(verdict.obligation_ref, []):
                diag_json = to_common_json(diag)
                if (
                    rel_str in file_hint_lines
                    and isinstance(diag_json.get("loc"), dict)
                    and diag_json["loc"].get("line") is None
                ):
                    diag_json["loc"]["line"] = file_hint_lines[rel_str]
                rep.diagnostics.append(diag_json)
            for _proof in proof_by_obl.get(verdict.obligation_ref, []):
                rep.proofs += 1
                report.proofs += 1

        if eff_escalate_lean:
            discharged_core = [
                obl
                for obl in all_obligations
                if not is_raw_smt2_obligation(obl)
                and any(
                    v.obligation_ref == artifact_id(obl) and v.status == "discharged"
                    for v in chk.run.verdicts
                )
            ]
            if discharged_core:
                try:
                    lean_res = check_lean(discharged_core, check_timeout_s=eff_timeout_s, beq=True)
                    record_lean(lean_res, store, ledger)
                    for p in lean_res.proofs:
                        rel_str = obl_to_file[p.obligation_ref]
                        file_reports[rel_str].lean_attested += 1
                        report.lean_attested += 1
                except LeanNotInstalled:
                    report.lean_skipped = True

    entries = ledger.entries()
    report.ledger_entries = len(entries)
    report.ledger_head = entries[-1].entry_hash if entries else None
    return report


def to_sarif(report: ProjectReport) -> dict[str, Any]:
    """Convert a `ProjectReport` to a SARIF 2.1.0 log object."""
    rules = [
        {
            "id": "UVIL-REFUTED",
            "name": "ObligationRefuted",
            "shortDescription": {"text": "Verification obligation refuted with counterexample"},
            "defaultConfiguration": {"level": "error"},
        },
        {
            "id": "UVIL-DIAGNOSTIC",
            "name": "VerificationDiagnostic",
            "shortDescription": {
                "text": "Parse, semantic-mismatch, timeout, or unknown diagnostic"
            },
            "defaultConfiguration": {"level": "error"},
        },
    ]
    results: list[dict[str, Any]] = []
    for f in report.files:
        for cex in f.counterexamples:
            summary = cex.get("human_summary") or cex.get("smt_lib_valuation") or "counterexample"
            results.append(
                {
                    "ruleId": "UVIL-REFUTED",
                    "level": "error",
                    "message": {
                        "text": f"Refuted obligation {cex.get('obligation_ref')}: {summary}"
                    },
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": f.path},
                                "region": {"startLine": 1},
                            }
                        }
                    ],
                }
            )
        for diag in f.diagnostics:
            kind = str(diag.get("kind", "parse"))
            if kind == "unproved" and f.counterexamples:
                continue  # already represented with the richer counterexample message
            level = "warning" if kind in ("timeout", "unknown") else "error"
            loc = diag.get("loc") or {}
            line = int(loc.get("line") or 1)
            results.append(
                {
                    "ruleId": "UVIL-DIAGNOSTIC",
                    "level": level,
                    "message": {"text": f"[{kind}] {diag.get('native_message', '')}"},
                    "locations": [
                        {
                            "physicalLocation": {
                                "artifactLocation": {"uri": f.path},
                                "region": {"startLine": max(1, line)},
                            }
                        }
                    ],
                }
            )
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "UVIL",
                        "version": "0.2.0",
                        "informationUri": "https://github.com/flexs2n/UVIL",
                        "rules": rules,
                    }
                },
                "results": results,
            }
        ],
    }
