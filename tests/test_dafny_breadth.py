"""X22 Dafny 4.9.0 multi-program ingestion tests.

- Offline manifest & corpus invariants (always run, no Dafny binary required).
- Live Dafny 4.9.0 replay (`skipif` absent; hard-error on version mismatch per
  ADR 0002): verifies `subset_slice` boilerplate accounting, Z3 verdict
  agreement on representative in-subset files, and fail-loud `I7` diagnostics
  on out-of-subset Dafny programs.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from uvil.adapters.boogie.dafny import PINNED_DAFNY, DafnyFrontend, subset_slice
from uvil.adapters.boogie.lower import import_module
from uvil.adapters.boogie.parser import BoogieParseError
from uvil.check.core import check

REPO_ROOT = Path(__file__).parent.parent
DAFNY_DIR = REPO_ROOT / "corpora" / "dafny"
MANIFEST = json.loads((DAFNY_DIR / "expected.json").read_text(encoding="utf-8"))

DAFNY_ON_PATH = shutil.which("dafny") is not None


def test_dafny_corpus_manifest_is_consistent() -> None:
    meta = MANIFEST["meta"]
    entries = MANIFEST["expected"]
    assert meta["dafny_pin"] == PINNED_DAFNY
    assert meta["files"] == len(entries) == 18
    assert meta["imported_files"] == 8
    assert meta["out_of_subset_files"] == 10
    assert meta["native_z3_disagreements"] == 0
    assert meta["total_dropped_boilerplate_lines"] > 0
    on_disk = {p.name for p in DAFNY_DIR.glob("*.dfy")}
    assert on_disk == set(entries.keys())
    for fname, entry in entries.items():
        expected_outcome = (
            "imported" if entry["expected_subset"] == "in-subset" else "out-of-subset"
        )
        assert entry["import_outcome"] == expected_outcome, fname


@pytest.mark.skipif(not DAFNY_ON_PATH, reason="Dafny not installed (skip-if-absent)")
def test_dafny_corpus_live_replay_subset_and_downgrades() -> None:
    frontend = DafnyFrontend()
    assert frontend.version() == PINNED_DAFNY

    # Replay two representative in-subset programs (1 safe, 1 refutable) and
    # two out-of-subset programs (LitInt + seq#).
    for fname, expected_z3 in (("vec_push.dfy", "discharged"), ("refutable_step.dfy", "refuted")):
        boogie = frontend.translate(DAFNY_DIR / fname)
        sliced, dropped = subset_slice(boogie)
        assert dropped == MANIFEST["expected"][fname]["dropped_boilerplate_lines"]
        imported = import_module(sliced, filename=fname)
        assert imported.ok
        assert len(imported.obligations) == MANIFEST["expected"][fname]["obligations"]
        checked = check(imported.obligations, backend="z3")
        assert checked.run is not None
        assert [v.status for v in checked.run.verdicts] == [expected_z3] * len(imported.obligations)

    for fname in ("divmod_const.dfy", "seq_append.dfy"):
        boogie = frontend.translate(DAFNY_DIR / fname)
        sliced, dropped = subset_slice(boogie)
        assert dropped == MANIFEST["expected"][fname]["dropped_boilerplate_lines"]
        try:
            imported = import_module(sliced, filename=fname)
            assert not (imported.ok and imported.obligations)
            assert imported.diagnostics
        except BoogieParseError:
            pass  # lexer-level '#' on Seq#Length is an explicit parse failure
