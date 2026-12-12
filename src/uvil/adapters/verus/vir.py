"""Real Verus VIR and `--log smt` ingestion (`import_verus_smt_logs`).

Instead of relying solely on the hand-rolled scalar Rust subset parser in
`adapters/verus/importer.py`, this module ingests solver-level SMT-LIB2 logs
emitted by `verus --log smt` (and optional VIR metadata from `--log vir` or
JSON summaries):
- Extracts function names (`; Function-Def <path>`), VIR metadata, and source
  file/line hints.
- Slices stateful `push`/`pop`/`check-sat` logs via `import_smt2_session`:
  - Pure BitVec/Int/Bool/Array/Seq VCs lower into core-AST `SMTLIB2_V1`
    obligations (supporting Lean 4 `bv_decide` / `omega` / `grind` escalation).
  - VCs with Verus polynomial/fuel/trait axioms travel as SHA-256-pinned
    `SMTLIB2_RAW_V1` passthrough obligations with Verus SSA counterexample
    back-mapping (`x~0` -> `x`, `fuel%` filtered).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from ...artifacts import artifact_id
from ...artifacts.diagnostic import Diagnostic, Loc
from .._common import ImportResult, ProcedureImport
from ..smt.session import import_smt2_session
from ..smt.source_map import extract_smt2_source_hints

_SPAN_LINE_RE = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::\d+)?$")
_VIR_FN_HEADER_RE = re.compile(
    r"^\s*(?:(?P<mode>spec|proof|exec)\s+)?(?:function|fn)\s+(?P<name>[A-Za-z_][A-Za-z0-9_:]*)"
)
_VIR_SPAN_COMMENT_RE = re.compile(
    r"(?:^//\s*|\bspan\s*:\s*)(?P<file>[^\s:\n][^\n:]*\.\w+):(?P<line>\d+)\b"
)


@dataclass(frozen=True)
class VerusFunctionMeta:
    """Function metadata recovered from a Verus VIR text or JSON dump."""

    name: str
    module: str | None = None
    file: str | None = None
    line: int | None = None
    mode: str = "exec"


def _sanitize_proc_name(name: str) -> str:
    """Normalize a Verus path or SMT filename into a UVIL identifier."""
    collapsed = re.sub(r"[^A-Za-z0-9_]+", "_", name).strip("_")
    return collapsed or "verus_fn"


def _parse_span(entry: dict[str, object]) -> tuple[str | None, int | None]:
    file_val = entry.get("file")
    line_val = entry.get("line")
    src_file = file_val.strip() if isinstance(file_val, str) and file_val.strip() else None
    src_line = line_val if isinstance(line_val, int) and not isinstance(line_val, bool) else None

    span = entry.get("span")
    if isinstance(span, dict):
        if src_file is None:
            sf = span.get("file")
            if isinstance(sf, str) and sf.strip():
                src_file = sf.strip()
        if src_line is None:
            sl = span.get("line")
            if isinstance(sl, int) and not isinstance(sl, bool):
                src_line = sl
    elif isinstance(span, str):
        m = _SPAN_LINE_RE.match(span.strip())
        if m is not None:
            if src_file is None:
                src_file = m.group("file").strip()
            if src_line is None:
                src_line = int(m.group("line"))
    return src_file, src_line


def _extract_entry_name(entry: dict[str, object]) -> str | None:
    for key in ("name", "path", "fun"):
        val = entry.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    inner = entry.get("x")
    if isinstance(inner, dict):
        for key in ("name", "path"):
            val = inner.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return None


def _index_meta(out: dict[str, VerusFunctionMeta], meta: VerusFunctionMeta) -> None:
    out[meta.name] = meta
    sanitized = _sanitize_proc_name(meta.name)
    out.setdefault(sanitized, meta)
    leaf = meta.name.split("::")[-1]
    if leaf:
        out.setdefault(leaf, meta)


def _parse_vir_json(text: str) -> dict[str, VerusFunctionMeta]:
    try:
        loaded: object = json.loads(text)
    except json.JSONDecodeError:
        return {}

    raw_items: list[object] = []
    if isinstance(loaded, list):
        raw_items = loaded
    elif isinstance(loaded, dict):
        funcs = loaded.get("functions")
        if isinstance(funcs, list):
            raw_items = funcs
        else:
            krate = loaded.get("krate")
            if isinstance(krate, dict) and isinstance(krate.get("functions"), list):
                raw_items = krate["functions"]

    out: dict[str, VerusFunctionMeta] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        name = _extract_entry_name(item)
        if name is None:
            continue
        mod_val = item.get("module")
        module = mod_val.strip() if isinstance(mod_val, str) and mod_val.strip() else None
        if module is None and "::" in name:
            module = name.rsplit("::", 1)[0]
        mode_val = item.get("mode")
        mode = mode_val.strip() if isinstance(mode_val, str) and mode_val.strip() else "exec"
        src_file, src_line = _parse_span(item)
        _index_meta(
            out,
            VerusFunctionMeta(
                name=name,
                module=module,
                file=src_file,
                line=src_line,
                mode=mode,
            ),
        )
    return out


def _parse_vir_text(text: str) -> dict[str, VerusFunctionMeta]:
    out: dict[str, VerusFunctionMeta] = {}
    pending_file: str | None = None
    pending_line: int | None = None
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        span_m = _VIR_SPAN_COMMENT_RE.search(line)
        if span_m is not None:
            pending_file = span_m.group("file").strip()
            pending_line = int(span_m.group("line"))
        fn_m = _VIR_FN_HEADER_RE.match(line)
        if fn_m is None:
            continue
        name = fn_m.group("name").strip()
        mode = (fn_m.group("mode") or "exec").strip()
        src_file = pending_file
        src_line = pending_line
        if src_file is None:
            for lookahead in lines[idx + 1 : idx + 4]:
                la_m = _VIR_SPAN_COMMENT_RE.search(lookahead)
                if la_m is not None:
                    src_file = la_m.group("file").strip()
                    src_line = int(la_m.group("line"))
                    break
        module = name.rsplit("::", 1)[0] if "::" in name else None
        _index_meta(
            out,
            VerusFunctionMeta(
                name=name,
                module=module,
                file=src_file,
                line=src_line,
                mode=mode,
            ),
        )
        pending_file = None
        pending_line = None
    return out


def parse_verus_vir(vir_path: Path) -> dict[str, VerusFunctionMeta]:
    """Parse a Verus `--log vir` text dump or JSON VIR summary into function metadata."""
    if not vir_path.is_file():
        return {}
    text = vir_path.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return {}
    if text[0] in ("{", "["):
        return _parse_vir_json(text)
    return _parse_vir_text(text)


def _discover_vir_file(log_dir: Path) -> Path | None:
    for pattern in ("*.vir", "*vir*.json"):
        matches = sorted(log_dir.rglob(pattern))
        if matches:
            return matches[0]
    return None


def _lookup_vir_meta(
    vir_meta: dict[str, VerusFunctionMeta],
    procedure_hint: str | None,
    smt_stem: str,
) -> VerusFunctionMeta | None:
    if not vir_meta:
        return None
    candidates: list[str] = []
    if procedure_hint:
        candidates.append(procedure_hint)
        candidates.append(_sanitize_proc_name(procedure_hint))
        candidates.append(procedure_hint.split("::")[-1])
    candidates.append(smt_stem)
    candidates.append(_sanitize_proc_name(smt_stem))
    for cand in candidates:
        if cand in vir_meta:
            return vir_meta[cand]
    return None


def _format_source_ref(src_file: str, src_line: int | None) -> str:
    if src_line is not None:
        return f"{src_file}:{src_line}"
    return src_file


def import_verus_smt_logs(
    path: Path,
    *,
    allow_raw: bool = True,
    vir_path: Path | None = None,
) -> ImportResult:
    """Ingest a Verus `--log smt` `.smt2` file or directory with optional VIR metadata."""
    if path.is_dir():
        smt_files = sorted(path.rglob("*.smt2"))
        if not smt_files:
            return ImportResult(
                filename=path.name,
                diagnostics=[
                    Diagnostic(
                        obligation_ref=None,
                        kind="parse",
                        loc=Loc(file=path.name, line=None),
                        native_message=f"no .smt2 files found in directory {path}",
                    )
                ],
            )
        resolved_vir = vir_path if vir_path is not None else _discover_vir_file(path)
    else:
        smt_files = [path]
        resolved_vir = vir_path

    vir_meta = (
        parse_verus_vir(resolved_vir) if resolved_vir is not None and resolved_vir.exists() else {}
    )

    merged = ImportResult(filename=path.name)
    used_names: dict[str, int] = {}

    for smt_file in smt_files:
        text = smt_file.read_text(encoding="utf-8", errors="replace")
        hints = extract_smt2_source_hints(text)
        part = import_smt2_session(text, filename=smt_file.name, allow_raw=allow_raw)
        meta = _lookup_vir_meta(vir_meta, hints.procedure, smt_file.stem)

        src_file = (
            (meta.file if meta is not None and meta.file else None) or hints.file or smt_file.name
        )
        src_line = meta.line if meta is not None and meta.line is not None else hints.line
        source_ref = _format_source_ref(src_file, src_line)

        if meta is not None:
            base_proc = _sanitize_proc_name(meta.name)
        elif hints.procedure:
            base_proc = _sanitize_proc_name(hints.procedure)
        else:
            base_proc = _sanitize_proc_name(smt_file.stem)

        proc_items = list(part.procedures.items())
        multi_vc = len(proc_items) > 1
        for idx, (_vc_name, proc) in enumerate(proc_items, start=1):
            candidate = f"{base_proc}_{idx}" if multi_vc else base_proc
            count = used_names.get(candidate, 0) + 1
            used_names[candidate] = count
            unique_name = candidate if count == 1 else f"{candidate}_{count}"

            # Preserve proc.program.fragment verbatim so SMTLIB2_RAW_V1 SHA-256 hashes stay valid.
            prog = proc.program.model_copy(update={"source_ref": source_ref, "symbol": unique_name})
            spec = proc.spec.model_copy(update={"subject": unique_name})
            prog_id = artifact_id(prog)
            spec_id = artifact_id(spec)
            obls = [
                obl.model_copy(update={"program_ref": prog_id, "spec_ref": spec_id})
                for obl in proc.obligations
            ]
            merged.procedures[unique_name] = ProcedureImport(
                name=unique_name,
                program=prog,
                spec=spec,
                obligations=obls,
            )

        merged.diagnostics.extend(part.diagnostics)

    return merged
