from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tests.fixtures import make_obligation
from uvil.artifacts import artifact_id, canonical_bytes
from uvil.cli import app

runner = CliRunner()


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.chdir(tmp_path)
    return tmp_path


def write_artifact(tmp: Path) -> tuple[Path, str]:
    model = make_obligation()
    path = tmp / "obligation.json"
    path.write_text(
        json.dumps(
            {
                "uvil_type": model.uvil_type,
                "schema_version": model.schema_version,
                "artifact": model.model_dump(mode="json"),
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return path, artifact_id(model)


def test_init_put_get_flow(workspace: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    path, aid = write_artifact(workspace)
    result = runner.invoke(app, ["put", str(path)])
    assert result.exit_code == 0, result.output
    assert aid in result.output

    result = runner.invoke(app, ["get", aid])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload == json.loads(canonical_bytes(make_obligation()).decode())


def test_put_rejects_invalid_artifact(workspace: Path) -> None:
    runner.invoke(app, ["init"])
    bad = workspace / "bad.json"
    bad.write_text('{"uvil_type": "obligation", "artifact": {"nonsense": true}}', encoding="utf-8")
    result = runner.invoke(app, ["put", str(bad)])
    assert result.exit_code == 1


def test_schema_single(workspace: Path) -> None:
    result = runner.invoke(app, ["schema", "obligation"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["title"] == "uvil.obligation@1"


def test_schema_all_export(workspace: Path) -> None:
    out = workspace / "schemas"
    result = runner.invoke(app, ["schema", "--all", "--out", str(out)])
    assert result.exit_code == 0, result.output
    assert len(list(out.glob("uvil.*.schema.json"))) == 9


def test_ledger_flow(workspace: Path) -> None:
    runner.invoke(app, ["init"])
    _, aid = write_artifact(workspace)
    result = runner.invoke(
        app,
        [
            "ledger",
            "append",
            "--ref",
            aid,
            "--guarantee",
            "G1",
            "--tool",
            "z3",
            "--version",
            "4.13.0",
        ],
    )
    assert result.exit_code == 0, result.output

    result = runner.invoke(app, ["ledger", "verify"])
    assert result.exit_code == 0, result.output
    assert "ok" in result.output

    other = workspace / "other.jsonl"
    other.touch()
    result = runner.invoke(app, ["ledger", "diff", str(other)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert len(payload["only_in_self"]) == 1


def test_ledger_verify_fails_on_tamper(workspace: Path) -> None:
    runner.invoke(app, ["init"])
    _, aid = write_artifact(workspace)
    runner.invoke(app, ["ledger", "append", "--ref", aid, "--guarantee", "G0"])
    ledger_path = workspace / ".uvil" / "ledger.jsonl"
    record = json.loads(ledger_path.read_text(encoding="utf-8"))
    record["guarantee_class"] = "G4"
    ledger_path.write_text(json.dumps(record) + "\n", encoding="utf-8")
    result = runner.invoke(app, ["ledger", "verify"])
    assert result.exit_code == 1


def test_check_accepts_cas_id_and_json_artifact(workspace: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    env_path, aid = write_artifact(workspace)
    assert runner.invoke(app, ["put", str(env_path)]).exit_code == 0

    res_aid = runner.invoke(app, ["check", aid])
    assert res_aid.exit_code == 0, res_aid.output
    assert "ledger G1 appended (discharged=1)" in res_aid.output

    res_env = runner.invoke(app, ["check", str(env_path)])
    assert res_env.exit_code == 0, res_env.output
    assert "ledger G1 appended (discharged=1)" in res_env.output

    raw_path = workspace / "raw_obl.json"
    raw_path.write_text(canonical_bytes(make_obligation()).decode("utf-8"), encoding="utf-8")
    res_raw = runner.invoke(app, ["check", str(raw_path)])
    assert res_raw.exit_code == 0, res_raw.output
    assert "ledger G1 appended (discharged=1)" in res_raw.output


def test_check_accepts_strata_verus_and_c_sources(workspace: Path) -> None:
    st_file = workspace / "sample.st"
    st_file.write_text(
        "program Core;\n"
        "procedure p(x : int)\n"
        "spec {\n"
        "  requires (int.ge(x, 0));\n"
        "}\n"
        "{\n"
        "  var y : int;\n"
        "  y := int.add(x, 1);\n"
        "  assert [pos]: (int.gt(y, 0));\n"
        "};\n",
        encoding="utf-8",
    )
    rs_file = workspace / "sample.rs"
    rs_file.write_text(
        "verus! {\nfn step(x: i32)\n    requires x >= 0,\n    ensures x + 1 > 0,\n{\n}\n}\n",
        encoding="utf-8",
    )
    c_file = workspace / "sample.c"
    c_file.write_text(
        "int main(void) {\n"
        "    int x = __VERIFIER_nondet_int();\n"
        "    if (x >= 0) {\n"
        "        assert(x + 1 > 0);\n"
        "    }\n"
        "    return 0;\n"
        "}\n",
        encoding="utf-8",
    )

    res = runner.invoke(app, ["check", str(st_file), str(rs_file), str(c_file)])
    assert res.exit_code == 0, res.output
    assert "discharged=3" in res.output
    assert "ledger G1 appended" in res.output


def test_check_lean_and_isabelle_accept_json_and_cas_id(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    env_path, aid = write_artifact(workspace)
    assert runner.invoke(app, ["put", str(env_path)]).exit_code == 0

    res_lean = runner.invoke(app, ["check-lean", aid])
    assert res_lean.exit_code == 0, res_lean.output

    # Point UVIL_ISABELLE away so check-isabelle exercises _load_obligations without a build.
    monkeypatch.setenv("UVIL_ISABELLE", str(workspace / "nonexistent_isabelle"))
    res_isa = runner.invoke(app, ["check-isabelle", str(env_path)])
    assert res_isa.exit_code == 0, res_isa.output
    assert "skip" in res_isa.output or "HOL-attested" in res_isa.output


def test_check_rejects_invalid_and_missing_targets(workspace: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0

    missing = runner.invoke(app, ["check", str(workspace / "missing.bpl")])
    assert missing.exit_code == 1
    assert "input not found" in missing.output

    bad_ext = workspace / "notes.txt"
    bad_ext.write_text("hello", encoding="utf-8")
    res_ext = runner.invoke(app, ["check", str(bad_ext)])
    assert res_ext.exit_code == 1
    assert "unsupported input format" in res_ext.output

    bad_json = workspace / "bad.json"
    bad_json.write_text('{"uvil_type": "program", "artifact": {}}', encoding="utf-8")
    res_json = runner.invoke(app, ["check", str(bad_json)])
    assert res_json.exit_code == 1
    assert "invalid obligation" in res_json.output

    bad_st = workspace / "bad.st"
    bad_st.write_text("program UnknownDialect;\n", encoding="utf-8")
    res_st = runner.invoke(app, ["check", str(bad_st)])
    assert res_st.exit_code == 1


def test_roots_ignores_tmp_staging_files(workspace: Path) -> None:
    assert runner.invoke(app, ["init"]).exit_code == 0
    env_path, aid = write_artifact(workspace)
    assert runner.invoke(app, ["put", str(env_path)]).exit_code == 0
    # Simulate an abandoned .tmp- staging file inside objects/<prefix>/
    shard = aid.rsplit(":", 1)[-1][:2]
    tmp_obj = workspace / ".uvil" / "objects" / shard / ".tmp-abandoned"
    tmp_obj.write_text("junk", encoding="utf-8")
    res = runner.invoke(app, ["roots"])
    assert res.exit_code == 0, res.output
    # Should count only the single stored obligation, not .tmp-abandoned.
    assert "│ 1 " in res.output or " 1 " in res.output


def test_shadows_json_and_strict_flags(workspace: Path) -> None:
    from uvil.artifacts import Specification
    from uvil.artifacts.spec import Contracts, ShadowHypothesis
    from uvil.artifacts.terms import const, t_ge, var

    assert runner.invoke(app, ["init"]).exit_code == 0
    spec = Specification(
        profile="uvil.boogie@1",
        theories=["uvil.core.int@1"],
        semantics_model="model:why3-memory.v1",
        subject="vacuous",
        contracts=Contracts(requires=[t_ge(var("x"), const(0))]),
        shadows=[
            ShadowHypothesis(name="forced", formula=t_ge(var("x"), const(0)), expect="refute")
        ],
    )
    spec_path = workspace / "spec.json"
    spec_path.write_text(
        json.dumps(
            {
                "uvil_type": spec.uvil_type,
                "schema_version": spec.schema_version,
                "artifact": spec.model_dump(mode="json"),
            }
        ),
        encoding="utf-8",
    )
    res = runner.invoke(app, ["shadows", str(spec_path), "--json", "--strict"])
    assert res.exit_code == 1
    payload = json.loads(res.output)
    assert payload["ok"] is False
