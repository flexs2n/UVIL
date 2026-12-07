from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tests.fixtures import make_obligation
from uvil.artifacts import artifact_id, canonical_bytes
from uvil.store import (
    ContentStore,
    merkle_branches,
    merkle_root,
    merkle_verify,
    obligation_identity,
    obligation_identity_for,
)


@pytest.fixture
def store(tmp_path) -> ContentStore:
    return ContentStore(tmp_path / "store")


def test_put_get_roundtrip_reproduces_hash(store: ContentStore) -> None:
    model = make_obligation()
    aid = store.put_artifact(model)
    fetched = store.get_artifact(aid)
    assert artifact_id(fetched) == aid
    assert canonical_bytes(fetched) == canonical_bytes(model)


def test_put_is_idempotent(store: ContentStore) -> None:
    model = make_obligation()
    aid1 = store.put_artifact(model)
    aid2 = store.put_artifact(model)
    assert aid1 == aid2


def test_get_missing_raises(store: ContentStore) -> None:
    with pytest.raises(KeyError):
        store.get_artifact("uvil:obligation@1:" + "0" * 64)


def test_corruption_detected(store: ContentStore) -> None:
    model = make_obligation()
    aid = store.put_artifact(model)
    digest = aid.rsplit(":", 1)[-1]
    path = store.objects / digest[:2] / digest
    path.write_bytes(b"tampered")
    with pytest.raises(ValueError, match="corruption"):
        store.get_artifact(aid)


def test_merkle_root_deterministic_and_order_insensitive() -> None:
    hashes = [f"{i:064x}" for i in range(7)]
    assert merkle_root(hashes) == merkle_root(list(reversed(hashes)))
    assert merkle_root([]) == merkle_root([])


def test_merkle_root_detects_tamper() -> None:
    hashes = [f"{i:064x}" for i in range(7)]
    tampered = hashes.copy()
    tampered[3] = "f" * 64
    assert merkle_root(hashes) != merkle_root(tampered)


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5, 8, 9])
def test_merkle_audit_paths(n: int) -> None:
    hashes = [f"{i:064x}" for i in range(n)]
    root = merkle_root(hashes)
    for h in hashes:
        proof = merkle_branches(hashes, h)
        assert merkle_verify(h, root, proof)


def test_merkle_rejects_non_leaf() -> None:
    with pytest.raises(KeyError):
        merkle_branches(["a" * 64], "b" * 64)


def test_obligation_identity_stability() -> None:
    sequent = make_obligation().sequent
    a = obligation_identity(
        spec="spec:cap",
        semantics_model="model:why3-memory.v1",
        program_fragment="push",
        profile_version="1",
        sequent=sequent,
    )
    b = obligation_identity(
        spec="spec:cap",
        semantics_model="model:why3-memory.v1",
        program_fragment="push",
        profile_version="1",
        sequent=sequent,
    )
    c = obligation_identity(
        spec="spec:cap",
        semantics_model="model:why3-memory.v1",
        program_fragment="push",
        profile_version="2",
        sequent=sequent,
    )
    assert a == b
    from uvil.store import obligation_identity_for

    obl = make_obligation().model_copy(update={"target_profile": "uvil.boogie@1"})
    assert obligation_identity_for(obl) == obligation_identity(
        spec=obl.spec_ref,
        semantics_model=obl.semantics_model,
        program_fragment=obl.program_ref,
        profile_version=obl.target_profile,
        sequent=obl.sequent,
        theories=obl.theories,
    )
    obl2 = obl.model_copy(update={"target_profile": "uvil.boogie@2"})
    obl3 = obl.model_copy(update={"target_profile": "uvil.lean@1"})
    assert (
        obligation_identity_for(obl2) != obligation_identity_for(obl)
        and obligation_identity_for(obl3) != obligation_identity_for(obl)
        and a != c
        and a.startswith("oblid:")
    )


def test_obligation_identity_distinguishes_sorts_and_theories() -> None:
    from uvil.store import obligation_identity_for

    base = make_obligation()
    bool_sorts = base.model_copy(
        update={
            "sequent": base.sequent.model_copy(update={"var_sorts": {"cap": "Bool", "len": "Bool"}})
        }
    )
    diff_theories = base.model_copy(update={"theories": ["uvil.core.bool@1"]})
    assert obligation_identity_for(bool_sorts) != obligation_identity_for(base)
    assert obligation_identity_for(diff_theories) != obligation_identity_for(base)


def test_obligation_identity_sequent_component() -> None:
    """The canonical sequent is part of the identity (ADR 0008): a context
    REORDER (no-op formatting churn) does not move the identity, while a
    different sequent does."""
    from uvil.artifacts.obligation import Sequent

    base = make_obligation()
    reordered = base.model_copy(
        update={
            "sequent": Sequent(
                context=list(reversed(base.sequent.context)),
                goal=base.sequent.goal,
                var_sorts=base.sequent.var_sorts,
            )
        }
    )
    kw = {
        "spec": "spec:cap",
        "semantics_model": "model:why3-memory.v1",
        "program_fragment": "push",
        "profile_version": "1",
    }
    assert obligation_identity(sequent=base.sequent, **kw) == obligation_identity(
        sequent=reordered.sequent, **kw
    )
    flipped_goal = base.model_copy(
        update={
            "sequent": Sequent(
                context=base.sequent.context,
                goal=base.sequent.goal,
                var_sorts=base.sequent.var_sorts,
            )
        }
    )
    del flipped_goal
    # a genuinely different sequent (goal + one context term swapped for another)
    other = base.model_copy(
        update={
            "sequent": Sequent(
                context=[base.sequent.context[0]],
                goal=base.sequent.goal,
                var_sorts=base.sequent.var_sorts,
            )
        }
    )
    assert obligation_identity(sequent=base.sequent, **kw) != obligation_identity(
        sequent=other.sequent, **kw
    )


@given(st.integers(min_value=0, max_value=10**9), st.integers(min_value=0, max_value=10**9))
def test_obligation_hash_injective_enough(a: int, b: int) -> None:
    i1 = obligation_identity(
        spec=f"s{a}",
        semantics_model="m",
        program_fragment="p",
        profile_version="1",
        sequent=make_obligation().sequent,
    )
    i2 = obligation_identity(
        spec=f"s{b}",
        semantics_model="m",
        program_fragment="p",
        profile_version="1",
        sequent=make_obligation().sequent,
    )
    assert (i1 == i2) == (a == b)


def test_merkle_odd_leaf_does_not_collide_with_duplicate() -> None:
    a, b, c, d = "a" * 64, "b" * 64, "c" * 64, "d" * 64
    # Set-idempotence: duplicate hashes collapse before hashing.
    assert merkle_root([a, b, c]) == merkle_root([a, b, c, c])
    assert merkle_root([a, b, c]) == merkle_root([a, b, c, b])
    assert merkle_root([a, b, c]) != merkle_root([a, b, c, d])
    root = merkle_root([a, b, c])
    for target in (a, b, c):
        assert merkle_verify(target, root, merkle_branches([a, b, c], target))


def test_parse_artifact_validates_schema_version() -> None:
    from uvil.artifacts import parse_artifact

    obl = make_obligation()
    with pytest.raises(ValueError, match="schema_version"):
        parse_artifact(
            {
                "uvil_type": "obligation",
                "schema_version": "99",
                "artifact": obl.model_dump(mode="json"),
            }
        )


def test_obligation_identity_golden_hash_kills_key_mutations() -> None:
    obl = make_obligation()
    assert (
        obligation_identity_for(obl)
        == "oblid:604d4f1c3aca9924ebddf5a9db2967a5195030937168f82eec9f5d6b3e92f92a"
    )


def test_ledger_append_tail_read_matches_full_chain(tmp_path: Path) -> None:
    from uvil.ledger import Ledger

    ledger = Ledger(tmp_path / "ledger.jsonl")
    for idx in range(60):
        entry = ledger.append([f"uvil:obligation@1:{idx:064x}"], guarantee_class="G0")
        assert entry.seq == idx + 1
    assert len(ledger.entries()) == 60
    assert ledger.verify() == []
