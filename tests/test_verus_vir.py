"""Tests for Verus VIR and `--log smt` VC ingestion (`uvil.adapters.verus.vir`)."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from uvil.adapters.lean.backend import LeanBackend, LeanNotInstalled
from uvil.adapters.smt.session import (
    collect_raw_scripts,
    is_raw_smt2_obligation,
    resolve_raw_smt2_script,
)
from uvil.adapters.vc_drivers import import_vc_source
from uvil.adapters.verus import import_verus_smt_logs, parse_verus_vir
from uvil.check.core import check
from uvil.check.lean import check_lean
from uvil.cli.main import app
from uvil.project import verify_project

runner = CliRunner()


def _lean_available() -> bool:
    try:
        LeanBackend()
        return True
    except LeanNotInstalled:
        return False


def test_parse_verus_vir_json_and_text(tmp_path: Path) -> None:
    json_path = tmp_path / "crate.vir.json"
    json_path.write_text(
        json.dumps(
            {
                "functions": [
                    {
                        "name": "crate::bitops::add_comm_u32",
                        "mode": "exec",
                        "span": {"file": "src/bitops.rs", "line": 14},
                    },
                    {
                        "path": "crate::specs::lemma_pos",
                        "mode": "proof",
                        "span": "src/specs.rs:8",
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    meta_json = parse_verus_vir(json_path)
    assert meta_json["crate::bitops::add_comm_u32"].file == "src/bitops.rs"
    assert meta_json["crate::bitops::add_comm_u32"].line == 14
    assert meta_json["crate_bitops_add_comm_u32"].module == "crate::bitops"
    assert meta_json["lemma_pos"].mode == "proof"
    assert meta_json["lemma_pos"].line == 8

    text_path = tmp_path / "crate.vir"
    text_path.write_text(
        "// src/arith.rs:27\n"
        "spec function crate::arith::double_pos(x: int) -> bool\n"
        "proof fn crate::arith::prove_it(x: int)\n"
        "// span: src/arith.rs:31\n",
        encoding="utf-8",
    )
    meta_txt = parse_verus_vir(text_path)
    assert meta_txt["crate::arith::double_pos"].mode == "spec"
    assert meta_txt["crate::arith::double_pos"].file == "src/arith.rs"
    assert meta_txt["crate::arith::double_pos"].line == 27
    assert meta_txt["prove_it"].mode == "proof"
    assert meta_txt["prove_it"].line == 31


def test_import_verus_smt_logs_mixed_bitvec_and_raw(tmp_path: Path) -> None:
    log_dir = tmp_path / "verus-log"
    log_dir.mkdir()

    # 1. Pure BitVec(32) VC -> lowers to core-AST SMTLIB2_V1, discharges in Z3 + Lean bv_decide.
    (log_dir / "crate__bitops.smt2").write_text(
        "; Function-Def crate::bitops::add_comm_u32\n"
        "; src/bitops.rs:14\n"
        "(declare-const a (_ BitVec 32))\n"
        "(declare-const b (_ BitVec 32))\n"
        "(assert (not (= (bvadd a b) (bvadd b a))))\n"
        "(check-sat)\n",
        encoding="utf-8",
    )

    # 2. Poly/fuel raw VC with Verus SSA symbol -> SMTLIB2_RAW_V1 + I6 back-mapping.
    (log_dir / "crate__poly.smt2").write_text(
        "; Function-Def crate::poly::bad_fuel\n"
        "; src/poly.rs:42\n"
        "(declare-sort Poly 0)\n"
        "(declare-fun fuel%f () Int)\n"
        "(declare-fun box_int (Int) Poly)\n"
        "(declare-const |x~0| Int)\n"
        "(assert (= fuel%f 1))\n"
        "(assert (= (box_int |x~0|) (box_int 5)))\n"
        "(assert (not (> |x~0| 10)))\n"
        "(check-sat)\n",
        encoding="utf-8",
    )

    # 3. Third file matched via VIR JSON metadata (no ; Function-Def comment in .smt2).
    (log_dir / "crate.vir.json").write_text(
        json.dumps(
            {
                "functions": [
                    {
                        "name": "crate::meta_only::check_ge",
                        "mode": "exec",
                        "file": "src/meta_only.rs",
                        "line": 99,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (log_dir / "check_ge.smt2").write_text(
        "(declare-const n Int)\n(assert (>= n 0))\n(assert (not (>= (+ n 1) 1)))\n(check-sat)\n",
        encoding="utf-8",
    )

    res = import_verus_smt_logs(log_dir)
    assert res.ok, [d.native_message for d in res.diagnostics]
    assert set(res.procedures) == {
        "crate_bitops_add_comm_u32",
        "crate_poly_bad_fuel",
        "crate_meta_only_check_ge",
    }

    bit_proc = res.procedures["crate_bitops_add_comm_u32"]
    assert bit_proc.program.source_ref == "src/bitops.rs:14"
    assert not is_raw_smt2_obligation(bit_proc.obligations[0])
    assert bit_proc.obligations[0].semantics_model == "model:smtlib2.v1"

    meta_proc = res.procedures["crate_meta_only_check_ge"]
    assert meta_proc.program.source_ref == "src/meta_only.rs:99"

    poly_proc = res.procedures["crate_poly_bad_fuel"]
    assert poly_proc.program.source_ref == "src/poly.rs:42"
    poly_obl = poly_proc.obligations[0]
    assert is_raw_smt2_obligation(poly_obl)
    raw_scripts = collect_raw_scripts(res)
    resolved = resolve_raw_smt2_script(poly_obl, raw_scripts=raw_scripts)
    assert "declare-sort Poly" in resolved

    z3_res = check(res.obligations, backend="z3", raw_scripts=raw_scripts)
    statuses = {o.spec_ref: o.status for o in z3_res.obligations}
    # Discharged BitVec + meta LIA; refuted poly VC.
    assert [o.status for o in z3_res.obligations].count("discharged") == 2
    assert [o.status for o in z3_res.obligations].count("refuted") == 1
    assert statuses[poly_obl.spec_ref] == "refuted"

    assert len(z3_res.counterexamples) == 1
    cex = z3_res.counterexamples[0]
    assert "x" in cex.valuation
    assert "|x~0|" not in cex.valuation
    assert "fuel%f" not in cex.valuation

    if _lean_available():
        lean_res = check_lean(bit_proc.obligations, beq=True)
        assert [o.status for o in lean_res.obligations] == ["discharged"]
        assert lean_res.proofs[0].payload.inline is not None
        assert "bv_decide" in lean_res.proofs[0].payload.inline


def test_cli_import_vc_verus_dir_and_project_verify(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "Cargo.toml").write_text(
        '[package]\nname = "demo_verus"\nversion = "0.1.0"\nedition = "2021"\n',
        encoding="utf-8",
    )
    verus_log = tmp_path / ".verus-log"
    verus_log.mkdir()
    (verus_log / "mask.smt2").write_text(
        "; Function-Def crate::mask::u8_idempotent\n"
        "; src/lib.rs:5\n"
        "(declare-const x (_ BitVec 8))\n"
        "(assert (not (= (bvand x x) x)))\n"
        "(check-sat)\n",
        encoding="utf-8",
    )

    via_driver = import_vc_source(verus_log, source_format="verus")
    assert via_driver.ok
    assert "crate_mask_u8_idempotent" in via_driver.procedures

    assert runner.invoke(app, ["init", "--project"]).exit_code == 0
    cli_imp = runner.invoke(app, ["import-vc", str(verus_log), "--format", "verus", "--json"])
    assert cli_imp.exit_code == 0, cli_imp.output
    imp_payload = json.loads(cli_imp.output)
    assert imp_payload["ok"] is True
    assert len(imp_payload["obligations"]) == 1
    assert imp_payload["obligations"][0]["procedure"] == "crate_mask_u8_idempotent"

    report = verify_project(tmp_path)
    assert report.to_dict()["ok"] is True
    assert len(report.files) >= 1
    assert report.discharged >= 1


def test_import_verus_smt_logs_empty_dir_reports_diagnostic(tmp_path: Path) -> None:
    empty_dir = tmp_path / "empty-log"
    empty_dir.mkdir()
    res = import_verus_smt_logs(empty_dir)
    assert not res.ok
    assert res.diagnostics[0].kind == "parse"
    assert not res.obligations
