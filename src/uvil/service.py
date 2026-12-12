"""Unified service facade (`UvilService`) shared by CLI `--json`, MCP, and HTTP APIs."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .adapters._common import ImportResult, ProcedureImport
from .adapters.boogie.dafny import (
    DafnyFrontend,
    DafnyNotInstalled,
    DafnyVersionMismatch,
    subset_slice,
)
from .adapters.boogie.lower import import_module as import_boogie
from .adapters.esbmc.import_c import import_c
from .adapters.isabelle.backend import (
    PINNED_ISABELLE,
    IsabelleBackend,
    IsabelleNotInstalled,
    IsabelleVersionMismatch,
)
from .adapters.lean.backend import (
    PINNED_LEAN,
    LeanBackend,
    LeanNotInstalled,
    LeanVersionMismatch,
)
from .adapters.smt.alethe import (
    PINNED_CARCARA,
    CarcaraChecker,
    CarcaraNotInstalled,
    CarcaraVersionMismatch,
)
from .adapters.smt.backends import (
    PINNED_CVC5,
    PINNED_Z3,
    Cvc5Backend,
    Cvc5VersionMismatch,
    Z3Backend,
)
from .adapters.smt.session import collect_raw_scripts, import_smt2_session, is_raw_smt2_obligation
from .adapters.strata.importer import import_strata
from .adapters.vc_drivers import import_vc_source
from .adapters.verus.importer import (
    PINNED_VERUS_TAG,
    VerusVersionMismatch,
    find_verus,
    import_verus,
    verify_verus_version,
)
from .artifacts import (
    Obligation,
    Specification,
    artifact_id,
    parse_artifact,
    validate_artifact_registries,
)
from .check.attest import replay_proof
from .check.core import check as run_smt_check
from .check.core import record as record_smt
from .check.guarantees import classify_state, record_chain
from .check.isabelle import check_isabelle as run_isabelle_check
from .check.isabelle import record_isabelle
from .check.lean import check_lean as run_lean_check
from .check.lean import record_lean
from .check.shadows import evaluate_shadows
from .ledger import Attestation, Ledger
from .project import load_project_config, render_default_uvil_toml, to_sarif, verify_project
from .protocol import check_incremental
from .render import to_common_json
from .store import ContentStore, merkle_root, obligation_identity_for

_LANG_ALIASES = {
    "bpl": "bpl",
    "boogie": "bpl",
    "dfy": "dfy",
    "dafny": "dfy",
    "st": "st",
    "strata": "st",
    "rs": "rs",
    "verus": "rs",
    "c": "c",
    "smt2": "smt2",
    "smt-lib2": "smt2",
}


class UvilService:
    """High-level programmatic facade over UVIL CAS, ledger, checks, and project verification."""

    def __init__(self, state: Path = Path(".uvil")) -> None:
        self.state = Path(state)

    def _store(self) -> ContentStore:
        return ContentStore(self.state)

    def _ledger(self) -> Ledger:
        ledger = Ledger(self.state / "ledger.jsonl")
        ledger.path.touch(exist_ok=True)
        return ledger

    def init(self, *, project_root: Path | None = None) -> dict[str, Any]:
        store = self._store()
        ledger = self._ledger()
        out: dict[str, Any] = {
            "state": str(store.root.resolve()),
            "ledger": str(ledger.path.resolve()),
        }
        if project_root is not None:
            cfg_path = project_root / "uvil.toml"
            if not cfg_path.exists():
                cfg_path.write_text(
                    render_default_uvil_toml(project_root.resolve().name or "uvil-project"),
                    encoding="utf-8",
                )
            out["uvil_toml"] = str(cfg_path.resolve())
        return out

    def capabilities(self) -> dict[str, Any]:
        """Probe available backends and pinned versions without mutating workspace state."""
        tools: dict[str, dict[str, Any]] = {}
        try:
            Z3Backend()
            tools["z3"] = {"status": "available", "pin": PINNED_Z3, "version": PINNED_Z3}
        except Exception as e:
            tools["z3"] = {"status": "unavailable", "pin": PINNED_Z3, "detail": str(e)}

        try:
            cvc5 = Cvc5Backend()
            tools["cvc5"] = {"status": "available", "pin": PINNED_CVC5, "version": cvc5.version()}
        except Cvc5VersionMismatch as e:
            tools["cvc5"] = {"status": "version-mismatch", "pin": PINNED_CVC5, "detail": str(e)}
        except Exception as e:
            tools["cvc5"] = {"status": "unavailable", "pin": PINNED_CVC5, "detail": str(e)}

        try:
            carcara = CarcaraChecker()
            tools["carcara"] = {
                "status": "available",
                "pin": PINNED_CARCARA,
                "version": carcara.carcara_version,
            }
        except CarcaraNotInstalled as e:
            tools["carcara"] = {"status": "unavailable", "pin": PINNED_CARCARA, "detail": str(e)}
        except CarcaraVersionMismatch as e:
            tools["carcara"] = {
                "status": "version-mismatch",
                "pin": PINNED_CARCARA,
                "detail": str(e),
            }

        try:
            LeanBackend()
            tools["lean4"] = {"status": "available", "pin": PINNED_LEAN, "version": PINNED_LEAN}
        except LeanNotInstalled as e:
            tools["lean4"] = {"status": "unavailable", "pin": PINNED_LEAN, "detail": str(e)}
        except LeanVersionMismatch as e:
            tools["lean4"] = {"status": "version-mismatch", "pin": PINNED_LEAN, "detail": str(e)}

        try:
            IsabelleBackend()
            tools["isabelle"] = {
                "status": "available",
                "pin": PINNED_ISABELLE,
                "version": PINNED_ISABELLE,
            }
        except IsabelleNotInstalled as e:
            tools["isabelle"] = {"status": "unavailable", "pin": PINNED_ISABELLE, "detail": str(e)}
        except IsabelleVersionMismatch as e:
            tools["isabelle"] = {
                "status": "version-mismatch",
                "pin": PINNED_ISABELLE,
                "detail": str(e),
            }

        try:
            dfy = DafnyFrontend()
            ver = dfy.version()
            tools["dafny"] = {"status": "available", "pin": "4.9.0", "version": ver}
        except DafnyNotInstalled as e:
            tools["dafny"] = {"status": "unavailable", "pin": "4.9.0", "detail": str(e)}
        except DafnyVersionMismatch as e:
            tools["dafny"] = {"status": "version-mismatch", "pin": "4.9.0", "detail": str(e)}

        from .adapters.esbmc.backend import (
            PINNED_ESBMC,
            EsbmcBackend,
            EsbmcNotInstalled,
            EsbmcVersionMismatch,
        )

        try:
            EsbmcBackend()
            tools["esbmc"] = {"status": "available", "pin": PINNED_ESBMC, "version": PINNED_ESBMC}
        except EsbmcNotInstalled as e:
            tools["esbmc"] = {"status": "unavailable", "pin": PINNED_ESBMC, "detail": str(e)}
        except EsbmcVersionMismatch as e:
            tools["esbmc"] = {
                "status": "version-mismatch",
                "pin": PINNED_ESBMC,
                "detail": str(e),
            }

        verus_exe = find_verus()
        if verus_exe is None:
            tools["verus"] = {
                "status": "unavailable",
                "pin": PINNED_VERUS_TAG,
                "detail": "UVIL_VERUS unset and verus not on PATH",
            }
        else:
            try:
                v_out = verify_verus_version(verus_exe)
                tools["verus"] = {"status": "available", "pin": PINNED_VERUS_TAG, "version": v_out}
            except VerusVersionMismatch as e:
                tools["verus"] = {
                    "status": "version-mismatch",
                    "pin": PINNED_VERUS_TAG,
                    "detail": str(e),
                }

        return {"uvil_version": "0.2.0", "state": str(self.state.resolve()), "tools": tools}

    def _import_inline(
        self, source: str, language: str, filename: str | None = None
    ) -> ImportResult:
        lang = _LANG_ALIASES.get(language.lower().strip())
        if lang is None:
            raise ValueError(f"unsupported language {language!r} (expected bpl/dfy/st/rs/c/smt2)")
        fname = filename or f"inline.{lang}"
        if lang == "bpl":
            return import_boogie(source, filename=fname)
        if lang == "st":
            return import_strata(source, filename=fname)
        if lang == "rs":
            return import_verus(source, filename=fname)
        if lang == "smt2":
            return import_smt2_session(source, filename=fname, allow_raw=True)
        if lang == "c":
            c_res = import_c(source, filename=fname)
            if c_res.ok and c_res.harnesses:
                return ImportResult(
                    filename=fname,
                    procedures={
                        h.name: ProcedureImport(
                            name=h.name,
                            program=h.program,
                            spec=h.spec,
                            obligations=h.obligations,
                        )
                        for h in c_res.harnesses
                    },
                )
            return ImportResult(filename=fname, diagnostics=list(c_res.diagnostics))
        # Inline Dafny requires a temporary file for DafnyFrontend
        import tempfile

        with tempfile.TemporaryDirectory(prefix="uvil-inline-dfy-") as tmp:
            p = Path(tmp) / fname
            p.write_text(source, encoding="utf-8")
            return self._import_file(p, dafny_mode="auto")

    def _import_file(self, path: Path, *, dafny_mode: str = "auto") -> ImportResult:
        ext = path.suffix.lower()
        if ext == ".bpl":
            return import_boogie(path.read_text(encoding="utf-8"), filename=path.name)
        if ext == ".st":
            return import_strata(path.read_text(encoding="utf-8"), filename=path.name)
        if ext == ".rs":
            return import_vc_source(path, source_format="verus", allow_raw=True)
        if ext == ".smt2":
            return import_smt2_session(
                path.read_text(encoding="utf-8"), filename=path.name, allow_raw=True
            )
        if ext == ".c":
            c_res = import_c(path.read_text(encoding="utf-8"), filename=path.name)
            if c_res.ok and c_res.harnesses:
                return ImportResult(
                    filename=path.name,
                    procedures={
                        h.name: ProcedureImport(
                            name=h.name,
                            program=h.program,
                            spec=h.spec,
                            obligations=h.obligations,
                        )
                        for h in c_res.harnesses
                    },
                )
            return ImportResult(filename=path.name, diagnostics=list(c_res.diagnostics))
        if ext == ".dfy":
            frontend = DafnyFrontend()
            if dafny_mode == "prover-log":
                return import_vc_source(path, source_format="dafny", allow_raw=True)
            boogie = frontend.translate(path)
            sliced, _dropped = subset_slice(boogie)
            res = import_boogie(sliced, filename=path.name)
            if (not res.ok or not res.procedures) and dafny_mode == "auto":
                return import_vc_source(path, source_format="dafny", allow_raw=True)
            return res
        raise ValueError(f"unsupported input extension {ext!r} for {path}")

    def _load_bundle(
        self,
        *,
        targets: Sequence[str] | None = None,
        source: str | None = None,
        language: str | None = None,
        filename: str | None = None,
        dafny_mode: str = "auto",
    ) -> tuple[list[Obligation], dict[str, str], list[dict[str, Any]]]:
        store = self._store()
        obligations: list[Obligation] = []
        raw_scripts: dict[str, str] = {}
        import_diagnostics: list[dict[str, Any]] = []

        def absorb_import(imp: ImportResult) -> None:
            for d in imp.diagnostics:
                import_diagnostics.append(to_common_json(d))
            for proc in imp.procedures.values():
                store.put_artifact(proc.program)
                store.put_artifact(proc.spec)
                for obl in proc.obligations:
                    store.put_artifact(obl)
                    obligations.append(obl)
            raw_scripts.update(collect_raw_scripts(imp))

        if source is not None:
            if not language:
                raise ValueError("language is required when source is provided")
            absorb_import(self._import_inline(source, language, filename=filename))

        for target in targets or ():
            if target.startswith("uvil:"):
                model = store.get_artifact(target)
                if not isinstance(model, Obligation):
                    raise ValueError(
                        f"{target}: expected obligation artifact, got {model.uvil_type!r}"
                    )
                obligations.append(model)
                continue
            path = Path(target)
            if not path.exists():
                raise FileNotFoundError(f"input not found: {target}")
            if path.suffix.lower() == ".json":
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "artifact" in data:
                    obl_model = parse_artifact(data, expected_type="obligation")
                elif isinstance(data, dict):
                    obl_model = Obligation.model_validate(data)
                else:
                    raise ValueError(f"{path}: JSON root must be an object")
                assert isinstance(obl_model, Obligation)
                obligations.append(obl_model)
                continue
            absorb_import(self._import_file(path, dafny_mode=dafny_mode))

        for obl in obligations:
            validate_artifact_registries(obl)
        return obligations, raw_scripts, import_diagnostics

    def check(
        self,
        targets: Sequence[str] | None = None,
        *,
        source: str | None = None,
        language: str | None = None,
        filename: str | None = None,
        backend: str = "z3",
        incremental: bool = True,
        discipline: str = "none",
        timeout_s: float | None = None,
        proofs: bool = False,
        escalate_lean: bool = False,
        dafny_mode: str = "auto",
    ) -> dict[str, Any]:
        """Import and verify obligations, returning structured JSON verdicts, I6, I7, and proofs."""
        obligations, raw_scripts, import_diags = self._load_bundle(
            targets=targets,
            source=source,
            language=language,
            filename=filename,
            dafny_mode=dafny_mode,
        )
        if not obligations:
            return {
                "ok": False,
                "backend": backend,
                "verdicts": [],
                "counterexamples": [],
                "diagnostics": import_diags,
                "proofs": [],
                "error": "no obligations produced from input",
            }

        store = self._store()
        ledger = self._ledger()
        timeout_ms = int(timeout_s * 1000) if timeout_s is not None else None
        inc_meta: dict[str, Any] | None = None
        if incremental:
            inc = check_incremental(
                obligations,
                store,
                ledger,
                backend=backend,
                timeout_ms=timeout_ms,
                discipline=discipline,
                raw_scripts=raw_scripts,
                produce_proofs=proofs,
            )
            chk = inc.result
            cached_refs = set(inc.reused)
            inc_meta = {
                "reused": len(inc.reused),
                "recomputed": len(inc.recomputed),
                "merkle": dict(inc.merkle),
            }
        else:
            chk = run_smt_check(
                obligations,
                backend=backend,
                timeout_ms=timeout_ms,
                discipline=discipline,
                store=store,
                raw_scripts=raw_scripts,
                produce_proofs=proofs,
            )
            record_smt(chk, store, ledger)
            cached_refs = set()

        assert chk.run is not None
        obl_by_ref = {artifact_id(o): o for o in obligations}
        verdicts_out = [
            {
                "obligation_ref": v.obligation_ref,
                "oblid": obligation_identity_for(obl_by_ref[v.obligation_ref])
                if v.obligation_ref in obl_by_ref
                else None,
                "status": v.status,
                "time_ms": v.time_ms,
                "cached": v.obligation_ref in cached_refs,
            }
            for v in chk.run.verdicts
        ]
        cexs_out = [
            {
                **to_common_json(c),
                "artifact_id": artifact_id(c),
                "human_summary": c.shared_render.human_summary,
            }
            for c in chk.counterexamples
        ]
        diags_out = import_diags + [
            {**to_common_json(d), "artifact_id": artifact_id(d)} for d in chk.diagnostics
        ]
        proofs_out = [
            {
                "artifact_id": artifact_id(p),
                "obligation_ref": p.obligation_ref,
                "backend": p.backend.name,
                "format": p.payload.format,
                "independent": p.checker.independent,
                "kernel_hash": p.backend.kernel_hash,
            }
            for p in chk.proofs
        ]

        lean_out: dict[str, Any] | None = None
        if escalate_lean:
            discharged_core = [
                o
                for o in obligations
                if not is_raw_smt2_obligation(o)
                and any(
                    v.obligation_ref == artifact_id(o) and v.status == "discharged"
                    for v in chk.run.verdicts
                )
            ]
            if discharged_core:
                try:
                    lean_res = run_lean_check(discharged_core, check_timeout_s=timeout_s, beq=True)
                    record_lean(lean_res, store, ledger)
                    lean_out = {
                        "skipped": False,
                        "attested": len(lean_res.proofs),
                        "proofs": [
                            {
                                "artifact_id": artifact_id(p),
                                "obligation_ref": p.obligation_ref,
                                "kernel_hash": p.backend.kernel_hash,
                            }
                            for p in lean_res.proofs
                        ],
                    }
                except LeanNotInstalled as e:
                    lean_out = {"skipped": True, "reason": str(e), "attested": 0, "proofs": []}
            else:
                lean_out = {"skipped": False, "attested": 0, "proofs": []}

        entries = ledger.entries()
        counts: dict[str, int] = {}
        for v in chk.run.verdicts:
            counts[v.status] = counts.get(v.status, 0) + 1

        payload: dict[str, Any] = {
            "ok": not import_diags and all(v.status == "discharged" for v in chk.run.verdicts),
            "backend": backend,
            "run_ref": artifact_id(chk.run),
            "counts": counts,
            "verdicts": verdicts_out,
            "counterexamples": cexs_out,
            "diagnostics": diags_out,
            "proofs": proofs_out,
            "ledger": {
                "entries": len(entries),
                "head": entries[-1].entry_hash if entries else None,
            },
        }
        if inc_meta is not None:
            payload["incremental"] = inc_meta
        if lean_out is not None:
            payload["lean_escalation"] = lean_out
        return payload

    def check_lean(
        self,
        targets: Sequence[str] | None = None,
        *,
        source: str | None = None,
        language: str | None = None,
        filename: str | None = None,
        beq: bool = False,
        warm: bool = False,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        obligations, _raw, import_diags = self._load_bundle(
            targets=targets, source=source, language=language, filename=filename
        )
        if not obligations:
            return {"ok": False, "skipped": False, "proofs": [], "diagnostics": import_diags}
        try:
            res = run_lean_check(obligations, check_timeout_s=timeout_s, beq=beq, warm=warm)
        except LeanNotInstalled as e:
            return {
                "ok": False,
                "skipped": True,
                "skip_reason": str(e),
                "proofs": [],
                "diagnostics": import_diags,
            }
        store = self._store()
        ledger = self._ledger()
        record_lean(res, store, ledger)
        assert res.run is not None
        entries = ledger.entries()
        return {
            "ok": not import_diags and len(res.proofs) == len(obligations),
            "skipped": False,
            "run_ref": artifact_id(res.run),
            "verdicts": [
                {"obligation_ref": v.obligation_ref, "status": v.status, "time_ms": v.time_ms}
                for v in res.run.verdicts
            ],
            "proofs": [
                {
                    "artifact_id": artifact_id(p),
                    "obligation_ref": p.obligation_ref,
                    "kernel_hash": p.backend.kernel_hash,
                }
                for p in res.proofs
            ],
            "diagnostics": import_diags
            + [{**to_common_json(d), "artifact_id": artifact_id(d)} for d in res.diagnostics],
            "ledger": {
                "entries": len(entries),
                "head": entries[-1].entry_hash if entries else None,
            },
        }

    def check_isabelle(
        self,
        targets: Sequence[str] | None = None,
        *,
        source: str | None = None,
        language: str | None = None,
        filename: str | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        obligations, _raw, import_diags = self._load_bundle(
            targets=targets, source=source, language=language, filename=filename
        )
        if not obligations:
            return {"ok": False, "skipped": False, "proofs": [], "diagnostics": import_diags}
        try:
            res = run_isabelle_check(obligations, check_timeout_s=timeout_s)
        except IsabelleNotInstalled as e:
            return {
                "ok": False,
                "skipped": True,
                "skip_reason": str(e),
                "proofs": [],
                "diagnostics": import_diags,
            }
        store = self._store()
        ledger = self._ledger()
        record_isabelle(res, store, ledger)
        assert res.run is not None
        entries = ledger.entries()
        return {
            "ok": not import_diags and len(res.proofs) == len(obligations),
            "skipped": False,
            "run_ref": artifact_id(res.run),
            "verdicts": [
                {"obligation_ref": v.obligation_ref, "status": v.status, "time_ms": v.time_ms}
                for v in res.run.verdicts
            ],
            "proofs": [
                {
                    "artifact_id": artifact_id(p),
                    "obligation_ref": p.obligation_ref,
                    "kernel_hash": p.backend.kernel_hash,
                }
                for p in res.proofs
            ],
            "diagnostics": import_diags
            + [{**to_common_json(d), "artifact_id": artifact_id(d)} for d in res.diagnostics],
            "ledger": {
                "entries": len(entries),
                "head": entries[-1].entry_hash if entries else None,
            },
        }

    def import_vc(
        self,
        path: Path | None = None,
        *,
        source: str | None = None,
        filename: str = "input.smt2",
        source_format: str = "auto",
        allow_raw: bool = True,
    ) -> dict[str, Any]:
        if path is not None:
            imp = import_vc_source(path, source_format=source_format, allow_raw=allow_raw)
        elif source is not None:
            imp = import_smt2_session(source, filename=filename, allow_raw=allow_raw)
        else:
            raise ValueError("provide either path or source")

        store = self._store()
        stored_obligations: list[dict[str, Any]] = []
        for proc in imp.procedures.values():
            prog_ref = store.put_artifact(proc.program)
            spec_ref = store.put_artifact(proc.spec)
            for obl in proc.obligations:
                obl_ref = store.put_artifact(obl)
                stored_obligations.append(
                    {
                        "procedure": proc.name,
                        "obligation_ref": obl_ref,
                        "oblid": obligation_identity_for(obl),
                        "program_ref": prog_ref,
                        "spec_ref": spec_ref,
                        "semantics_model": obl.semantics_model,
                    }
                )
        return {
            "ok": imp.ok,
            "filename": imp.filename,
            "obligations": stored_obligations,
            "diagnostics": [to_common_json(d) for d in imp.diagnostics],
        }

    def verify_project(
        self,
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
        sarif_out: Path | None = None,
    ) -> dict[str, Any]:
        report = verify_project(
            root,
            paths=paths,
            changed=changed,
            git_ref=git_ref,
            backend=backend,
            incremental=incremental,
            discipline=discipline,
            timeout_s=timeout_s,
            proofs=proofs,
            escalate_lean=escalate_lean,
            dafny_mode=dafny_mode,
            compile_commands=compile_commands,
            state=self.state,
        )
        payload = report.to_dict()
        if sarif_out is not None:
            sarif = to_sarif(report)
            sarif_out.parent.mkdir(parents=True, exist_ok=True)
            sarif_out.write_text(json.dumps(sarif, indent=2, sort_keys=True), encoding="utf-8")
            payload["sarif_file"] = str(sarif_out.resolve())
        return payload

    def inspect_artifact(self, artifact_ref: str) -> dict[str, Any]:
        store = self._store()
        model = store.get_artifact(artifact_ref)
        return {
            "artifact_id": artifact_ref,
            "uvil_type": model.uvil_type,
            "schema_version": model.schema_version,
            "artifact": model.model_dump(mode="json"),
        }

    def guarantees(self, *, emit: bool = False, certify: bool = False) -> dict[str, Any]:
        store = self._store()
        ledger = self._ledger()
        classification = classify_state(store, ledger)
        cert_digest: str | None = None
        if certify:
            from .adapters.lean.backend import PINNED_LEAN
            from .artifacts.translation import Residuals, Translation
            from .check.certificates import CERTIFICATES_TARGET_KIND
            from .check.certificates import certify as run_certify

            cert, cert_source, cert_digest = run_certify(classification)
            (self.state / "guarantees-cert.json").write_text(cert.to_json_text(), encoding="utf-8")
            (self.state / "guarantees-cert.lean").write_text(
                cert_source, encoding="utf-8", newline="\n"
            )
            cert_i9 = Translation(
                source_artifact="uvil:guarantees-cert@1:state",
                target_artifact=f"lean:UVIL/Certificates.lean:{cert_digest}",
                source_kind="guarantee-classification",
                target_kind=CERTIFICATES_TARGET_KIND,
                mapping=[
                    {
                        "verifier": "lean/UVIL/Certificates.lean",
                        "entry": "Uvil.verifyCertificate",
                        "obligations": str(len(cert.obligations)),
                    }
                ],
                soundness_discipline="kernel-checked",
                residuals=Residuals(),
            )
            cert_ref = store.put_artifact(cert_i9)
            if not any(cert_ref in e.artifact_refs for e in ledger.entries()):
                ledger.append(
                    [cert_ref],
                    guarantee_class="G1",
                    attestation=Attestation(
                        tool="lean4",
                        version=PINNED_LEAN,
                        kernel_hash=cert_digest,
                        detail=(
                            "kernel-checked guarantee certificate "
                            f"({len(cert.obligations)} obligations)"
                        ),
                    ),
                )
        appended = record_chain(classification, store, ledger, state=self.state) if emit else []
        return {
            "counts": classification.counts,
            "lean_attested": classification.lean_attested,
            "chain_integrity_rate": classification.chain_integrity_rate(),
            "scope": len(classification.scope_ids),
            "decided": classification.decided,
            "g4_emitted": classification.g4_emitted,
            "g4_blockers": classification.g4_blockers,
            "appended": len(appended),
            "certified": cert_digest,
        }

    def attest(
        self,
        target: str,
        *,
        expect_hash: str | None = None,
        problem_path: Path | None = None,
    ) -> dict[str, Any]:
        outcome = replay_proof(
            target, state=self.state, expect_hash=expect_hash, problem_path=problem_path
        )
        return {
            "skipped": outcome.skipped,
            "skip_reason": outcome.skip_reason,
            "passed": outcome.passed,
            "toolchain": outcome.toolchain_label,
            "proof_format": outcome.proof_format,
            "kernel_hash": outcome.computed_hash,
            "recorded_hash": outcome.recorded_hash,
            "expect_hash": outcome.expect_hash,
            "checks": [{"name": n, "ok": ok} for n, ok in outcome.checks],
            "output": outcome.output,
        }

    def ledger_verify(self, *, expect_head: str | None = None) -> dict[str, Any]:
        ledger = self._ledger()
        defects = ledger.verify(expected_head=expect_head)
        entries = ledger.entries()
        return {
            "ok": not defects,
            "entries": len(entries),
            "head": entries[-1].entry_hash if entries else None,
            "defects": defects,
        }

    def shadows(
        self,
        spec_target: str,
        *,
        backend: str = "z3",
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        store = self._store()
        path = Path(spec_target)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            model = parse_artifact(data, expected_type="specification")
        else:
            model = store.get_artifact(spec_target)
        if not isinstance(model, Specification):
            raise ValueError(
                f"shadows requires a specification artifact, got {type(model).__name__}"
            )
        timeout_ms = int(timeout_s * 1000) if timeout_s is not None else None
        result = evaluate_shadows(model, backend=backend, timeout_ms=timeout_ms)
        stored = [store.put_artifact(a) for a in (*result.counterexamples, *result.diagnostics)]
        return {
            "ok": result.ok,
            "outcomes": [dataclasses.asdict(o) for o in result.outcomes],
            "counterexamples": [artifact_id(a) for a in result.counterexamples],
            "diagnostics": [artifact_id(a) for a in result.diagnostics],
            "stored": stored,
        }

    def store_roots(self) -> dict[str, Any]:
        store = self._store()
        digests = [
            p.name
            for d in store.objects.iterdir()
            if d.is_dir()
            for p in d.iterdir()
            if p.is_file() and not p.name.startswith(".tmp")
        ]
        return {
            "objects": len(digests),
            "merkle_root": merkle_root(digests) if digests else None,
        }

    def project_config(self, root: Path = Path(".")) -> dict[str, Any]:
        cfg = load_project_config(root)
        return dataclasses.asdict(cfg) | {"state": str(cfg.state)}
