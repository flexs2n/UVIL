from __future__ import annotations

import pytest

from tests.fixtures import (
    make_counterexample,
    make_diagnostic,
    make_intent,
    make_obligation,
    make_program,
    make_proof,
    make_run,
    make_spec,
    make_translation,
)
from uvil.artifacts import (
    artifact_id,
    artifact_type_of,
    canonical_bytes,
    content_hash,
    parse_artifact,
)

ALL_MAKERS = [
    make_intent,
    make_spec,
    make_program,
    make_obligation,
    lambda: make_proof("obl:x"),
    lambda: make_counterexample("obl:x"),
    lambda: make_diagnostic("obl:x"),
    lambda: make_run(["obl:x"]),
    lambda: make_translation("uvil:obligation@1:a", "uvil:obligation@1:b"),
]


def test_registry_has_nine_types() -> None:
    assert len(ALL_MAKERS) == 9


@pytest.mark.parametrize("maker", ALL_MAKERS)
def test_artifact_id_format(maker) -> None:
    model = maker()
    aid = artifact_id(model)
    parts = aid.split(":")
    assert len(parts) == 3 and parts[0] == "uvil" and "@" in parts[1]
    assert parts[1].split("@")[0] == model.uvil_type
    assert len(parts[2]) == 64


@pytest.mark.parametrize("maker", ALL_MAKERS)
def test_hash_deterministic(maker) -> None:
    model = maker()
    assert content_hash(model) == content_hash(model.model_copy())
    assert canonical_bytes(model) == canonical_bytes(model.model_copy())


@pytest.mark.parametrize("maker", ALL_MAKERS)
def test_canonical_bytes_is_minified_sorted_json(maker) -> None:
    import json

    raw = canonical_bytes(maker()).decode()
    reparsed = json.loads(raw)
    assert json.dumps(reparsed, sort_keys=True, separators=(",", ":"), ensure_ascii=False) == raw


@pytest.mark.parametrize("maker", ALL_MAKERS)
def test_hash_changes_on_mutation(maker) -> None:
    model = maker()
    d = model.model_dump()
    str_field = next((k for k, v in d.items() if isinstance(v, str)), None)
    if str_field is None:
        assert content_hash(model) == content_hash(type(model).model_validate(d))
        return
    d[str_field] = d[str_field] + "x"
    changed = type(model).model_validate(d)
    assert content_hash(model) != content_hash(changed)


@pytest.mark.parametrize("maker", ALL_MAKERS)
def test_model_json_roundtrip(maker) -> None:
    model = maker()
    clone = type(model).model_validate_json(model.model_dump_json())
    assert content_hash(model) == content_hash(clone)
    assert artifact_id(model) == artifact_id(clone)


@pytest.mark.parametrize("maker", ALL_MAKERS)
def test_parse_artifact_envelope(maker) -> None:
    model = maker()
    envelope = {
        "uvil_type": model.uvil_type,
        "schema_version": model.schema_version,
        "artifact": model.model_dump(mode="json"),
    }
    parsed = parse_artifact(envelope)
    assert artifact_id(parsed) == artifact_id(model)
    assert artifact_type_of(artifact_id(parsed)) == model.uvil_type


def test_parse_artifact_rejects_wrong_type() -> None:
    model = make_intent()
    envelope = {
        "uvil_type": model.uvil_type,
        "schema_version": model.schema_version,
        "artifact": model.model_dump(mode="json"),
    }
    with pytest.raises(ValueError, match="expected artifact type"):
        parse_artifact(envelope, expected_type="obligation")


def test_artifact_type_of_rejects_malformed() -> None:
    with pytest.raises(ValueError, match="malformed artifact id"):
        artifact_type_of("not-an-id")


def test_terms_sorts_and_ops_align_with_theory_registry() -> None:
    from uvil.artifacts.terms import _SMT_OPS, CORE_SORTS
    from uvil.theories import DEFAULT_REGISTRY

    entries = DEFAULT_REGISTRY.list()
    registered_sorts = {s for entry in entries for s in entry.sorts}
    registered_ops = {op for entry in entries for op in entry.ops}
    assert {s for s in CORE_SORTS if s != "opaque"} <= registered_sorts
    assert set(_SMT_OPS) <= registered_ops


def test_nested_artifact_models_are_frozen() -> None:
    from pydantic import ValidationError

    from uvil.artifacts.counterexample import BackendWitness, TraceState

    obl = make_obligation()
    spec = make_spec()
    cex = make_counterexample("obl:x")
    witness = BackendWitness(format="raw", payload="sat")
    trace_state = TraceState(vars={"x": "0"}, loc="init")
    diag = make_diagnostic("obl:x")
    run = make_run(["obl:x"])
    proof = make_proof("obl:x")
    trans = make_translation("uvil:obligation@1:a", "uvil:obligation@1:b")

    for nested, attr, val in (
        (obl.sequent, "goal", obl.sequent.goal),
        (obl.cost_budget, "solver_ms", 999),
        (spec.contracts, "modifies", []),
        (spec.shadows[0], "name", "mut"),
        (cex.shared_render, "human_summary", "mut"),
        (witness, "format", "mut"),
        (trace_state, "loc", "mut"),
        (diag.loc, "line", 99),
        (run.tool, "name", "mut"),
        (run.verdicts[0], "status", "refuted"),
        (proof.backend, "name", "mut"),
        (proof.payload, "format", "mut"),
        (proof.checker, "entry", "mut"),
        (trans.residuals, "assumptions_added", ["x"]),
    ):
        assert nested is not None
        with pytest.raises(ValidationError):
            setattr(nested, attr, val)


def test_validate_artifact_registries_checks_models_and_theories() -> None:
    from uvil.artifacts import validate_artifact_registries

    obl = make_obligation()
    validate_artifact_registries(obl)

    with pytest.raises(ValueError, match="unregistered semantics_model"):
        validate_artifact_registries(obl.model_copy(update={"semantics_model": "model:bogus.v0"}))

    with pytest.raises(ValueError, match="unregistered theory reference"):
        validate_artifact_registries(obl.model_copy(update={"theories": ["uvil.core.bogus@1"]}))
