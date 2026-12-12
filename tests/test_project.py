"""Project-level integration tests: uvil.toml, Cargo/compile_commands, git diff, SARIF."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from typer.testing import CliRunner

from uvil.cli import app
from uvil.project import (
    discover_targets,
    load_compile_commands,
    load_project_config,
    to_sarif,
    verify_project,
)

runner = CliRunner()


def test_uvil_init_project_and_config_loading(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    res = runner.invoke(app, ["init", "--project"])
    assert res.exit_code == 0, res.output
    cfg_file = tmp_path / "uvil.toml"
    assert cfg_file.exists()

    cfg = load_project_config(tmp_path)
    assert cfg.backend == "z3"
    assert cfg.incremental is True
    assert cfg.dafny_mode == "auto"

    cfg_file.write_text('[verify]\nbackend = "bogus"\n', encoding="utf-8")
    try:
        load_project_config(tmp_path)
        raise AssertionError("expected ValueError on invalid backend")
    except ValueError as e:
        assert "invalid verify.backend" in str(e)


def test_project_discovery_cargo_and_compile_commands(tmp_path: Path) -> None:
    # Plain Rust file (no verus!) must be skipped; Verus .rs file must be discovered
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "demo"\n', encoding="utf-8")
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    (src_dir / "lib.rs").write_text(
        "pub fn add(a: i32, b: i32) -> i32 { a + b }\n", encoding="utf-8"
    )
    (src_dir / "spec.rs").write_text(
        "verus! {\nfn ok(x: i32) requires x >= 0, ensures x >= 0, {}\n}\n",
        encoding="utf-8",
    )
    (tmp_path / "clamp.bpl").write_text(
        "procedure p(x: int)\n  requires x >= 0\n{\n  assert x >= 0;\n}\n",
        encoding="utf-8",
    )
    c_dir = tmp_path / "c_src"
    c_dir.mkdir()
    c_harness = c_dir / "check.c"
    c_harness.write_text(
        "int main(void) {\n  int x = 1;\n  __VERIFIER_assert(x > 0);\n  return 0;\n}\n",
        encoding="utf-8",
    )
    cc_path = tmp_path / "compile_commands.json"
    cc_path.write_text(
        json.dumps(
            [
                {
                    "directory": str(tmp_path),
                    "file": "c_src/check.c",
                    "command": "clang -Iinclude -DFOO=1 -c c_src/check.c",
                }
            ]
        ),
        encoding="utf-8",
    )

    cc_map = load_compile_commands(cc_path)
    assert cc_map[c_harness.resolve()] == ["-Iinclude", "-DFOO=1"]

    cfg = load_project_config(tmp_path)
    targets, flags = discover_targets(tmp_path, cfg, compile_commands_path=cc_path)
    names = {p.name for p in targets}
    assert names == {"spec.rs", "clamp.bpl", "check.c"}
    assert flags[c_harness.resolve()] == ["-Iinclude", "-DFOO=1"]


def test_git_changed_filtering_and_incremental_sarif_verify(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=tmp_path, check=True)

    f_ok = tmp_path / "ok.bpl"
    f_ok.write_text(
        "procedure ok(x: int)\n  requires x >= 1\n{\n  assert x >= 0;\n}\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "ok.bpl"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", "initial"], cwd=tmp_path, check=True, capture_output=True
    )

    f_bad = tmp_path / "bad.bpl"
    f_bad.write_text(
        "procedure bad(x: int)\n  requires x >= 0\n{\n  assert x >= 5;\n}\n",
        encoding="utf-8",
    )

    # --changed should pick up only untracked bad.bpl, skipping committed ok.bpl
    rep_changed = verify_project(tmp_path, changed=True)
    assert [f.path for f in rep_changed.files] == ["bad.bpl"]
    assert rep_changed.refuted == 1
    sarif = to_sarif(rep_changed)
    assert sarif["version"] == "2.1.0"
    assert sarif["runs"][0]["results"][0]["ruleId"] == "UVIL-REFUTED"
    assert (
        sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["artifactLocation"][
            "uri"
        ]
        == "bad.bpl"
    )

    # Full project CLI verify fails with exit 1 because bad.bpl is refuted; writes SARIF
    sarif_path = tmp_path / "out.sarif"
    res_fail = runner.invoke(
        app, ["verify", "--root", str(tmp_path), "--sarif", str(sarif_path), "--json"]
    )
    assert res_fail.exit_code == 1
    assert sarif_path.exists()

    # Repair bad.bpl -> full project verify exits 0, ok.bpl hits cache!
    f_bad.write_text(
        "procedure bad(x: int)\n  requires x >= 5\n{\n  assert x >= 5;\n}\n",
        encoding="utf-8",
    )
    res_pass1 = runner.invoke(app, ["verify", "--root", str(tmp_path), "--json"])
    assert res_pass1.exit_code == 0, res_pass1.output
    data1 = json.loads(res_pass1.output)
    assert data1["summary"]["discharged"] == 2
    assert data1["summary"]["reused"] == 1  # ok.bpl was already cached!

    res_pass2 = runner.invoke(app, ["verify", "--root", str(tmp_path), "--json"])
    assert res_pass2.exit_code == 0, res_pass2.output
    data2 = json.loads(res_pass2.output)
    assert data2["summary"]["reused"] == 2
    assert data2["summary"]["recomputed"] == 0
