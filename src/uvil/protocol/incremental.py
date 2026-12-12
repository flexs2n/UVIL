"""Incremental check: cache-partitioned dispatch with Merkle-diff evidence.

`check_incremental` is the M5 incremental protocol around `check/core.py`:

- Each obligation gets an identity via `store.identity.obligation_identity`
   over `(spec_ref, semantics_model, program_ref, profile_version,
   canonical-sequent)` (the sequent component is ADR 0008: one procedure
   yields multiple WP obligations sharing the M0 tuple, and the canonical
   sequent - context order normalized - distinguishes them without breaking
   the no-op formatting-churn hit). The spec and program artifact refs are
   content hashes of the I2/I3 artifacts, so the M0 tuple is fully determined
   by the obligation (the program fragment travels inside its artifact hash).
   A no-op change (context reorder or formatting that leaves the I2/I3
   artifacts and the sequent's canonical form untouched) keeps the identity
   and hits the cache; any real spec/code/library churn changes some
   component and misses.
- Hits are reused with no solver call (their verdicts enter the I8 run with
  `time_ms=None`; `Run.config["cached"]` lists the reused refs). Misses go
  through plain `check()`; only freshly `discharged` misses update the cache.
- Evidence: a Merkle diff (`store/merkle.py`, sorted-leaf canonical tree) of
  the identity set, old (known cache identities, optionally filtered by
  `incremental_since=<seq>`) vs new (the submitted set): roots plus
  added/removed/unchanged identity lists. The old set is captured before any
  cache update, so the diff reflects the state the run started from.

Fail-loud invariants: a cached verdict is reused only on an exact key match
(identity + backend + tool pin + protocol version); `unknown`/`timeout` are
never cached as success; the reused obligations are recorded exactly like
fresh ones (`record()` is unchanged).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, field

from ..adapters.smt.encode import OpaqueTermError
from ..adapters.smt.roundtrip import roundtrip_validate
from ..adapters.smt.session import is_raw_smt2_obligation
from ..artifacts import Run, Translation, Verdict, artifact_id, sha256_hex
from ..artifacts.obligation import Obligation
from ..artifacts.run import ToolDescriptor
from ..artifacts.translation import Residuals
from ..artifacts.validation import validate_artifact_registries
from ..check.core import CheckResult, SmtBackend, _record_with_entry, check
from ..ledger import Ledger
from ..store import ContentStore, merkle_root
from ..store.identity import obligation_identity_for
from .cache import VerdictCache

logger = logging.getLogger(__name__)

CACHE_FILENAME = "verdict-cache.json"


@dataclass
class IncrementalResult:
    """The incremental outcome around a normal `CheckResult` (not an artifact)."""

    result: CheckResult
    reused: list[str] = field(default_factory=list)  # obligation artifact ids
    recomputed: list[str] = field(default_factory=list)  # obligation artifact ids
    merkle: dict[str, object] = field(default_factory=dict)


def obligation_cache_identity(obl: Obligation) -> str:
    """The cache identity of an obligation artifact (M0 identity tuple + sequent)."""
    return obligation_identity_for(obl)


def _merkle_diff(old: set[str], new: set[str]) -> dict[str, object]:
    return {
        "old_root": merkle_root(sorted(old)),
        "new_root": merkle_root(sorted(new)),
        "added": sorted(new - old),
        "removed": sorted(old - new),
        "unchanged": sorted(old & new),
    }


def check_incremental(
    obligations: list[Obligation],
    store: ContentStore,
    ledger: Ledger,
    backend: str = "z3",
    timeout_ms: int | None = None,
    discipline: str = "none",
    incremental_since: int | None = None,
    *,
    raw_scripts: Mapping[str, str] | None = None,
    produce_proofs: bool = False,
) -> IncrementalResult:
    """Check obligations with verdict reuse: hits skip the solver, misses solve."""
    if discipline not in ("none", "roundtrip"):
        raise ValueError(f"unknown discipline: {discipline!r} (expected 'none' or 'roundtrip')")
    if not obligations:
        raise ValueError("check_incremental() requires at least one obligation")
    for obl in obligations:
        validate_artifact_registries(obl)
    engine = SmtBackend(backend)
    cache = VerdictCache(store.root / CACHE_FILENAME)

    # Preserve exact submission order and duplicate positions (R3).
    refs_in_order = [artifact_id(obl) for obl in obligations]
    identities_in_order = [obligation_cache_identity(obl) for obl in obligations]
    old_known = cache.known_identities(incremental_since)  # pre-run state, pre-update

    reused_refs: list[str] = []
    miss_refs: list[str] = []
    misses: list[Obligation] = []
    is_hit: list[bool] = []
    for obl, ref, ident in zip(obligations, refs_in_order, identities_in_order, strict=True):
        entry = cache.get(ident, backend, engine.version, discipline=discipline)
        if entry is not None and (
            incremental_since is None or entry.ledger_seq <= incremental_since
        ):
            reused_refs.append(ref)
            is_hit.append(True)
        else:
            miss_refs.append(ref)
            misses.append(obl)
            is_hit.append(False)

    hit_translations: list[Translation] = []
    if discipline == "roundtrip":
        for obl, hit in zip(obligations, is_hit, strict=True):
            if not hit:
                continue
            if is_raw_smt2_obligation(obl):
                hit_translations.append(
                    Translation(
                        source_artifact=artifact_id(obl),
                        target_artifact=f"smt-lib2-raw:{obl.sequent.goal.args[1]}",
                        source_kind="obligation",
                        target_kind="smt-lib2-assertions",
                        soundness_discipline="lossy",
                        residuals=Residuals(
                            dropped_fragments=[
                                "raw SMT-LIB2 passthrough bypasses core-AST roundtrip"
                            ]
                        ),
                        notes="raw SMT-LIB2 passthrough (non-core theories)",
                    )
                )
                continue
            try:
                hit_translations.append(roundtrip_validate(obl).translation)
            except (OpaqueTermError, ValueError) as e:
                hit_translations.append(
                    Translation(
                        source_artifact=artifact_id(obl),
                        target_artifact=f"roundtrip-error:{sha256_hex(str(e).encode('utf-8'))}",
                        source_kind="obligation",
                        target_kind="smt-lib2-assertions",
                        soundness_discipline="lossy",
                        residuals=Residuals(dropped_fragments=[str(e)]),
                        notes="round-trip validation could not run",
                    )
                )

    if misses:
        fresh = check(
            misses,
            backend=backend,
            timeout_ms=timeout_ms,
            discipline=discipline,
            store=store,
            raw_scripts=raw_scripts,
            produce_proofs=produce_proofs,
        )
        fresh_run = fresh.run
        assert fresh_run is not None
        fresh_config = fresh_run.config
    else:
        fresh = CheckResult()
        fresh_run = None
        fresh_config = {"backend": backend, "timeout_ms": timeout_ms, "discipline": discipline}
        if produce_proofs:
            fresh_config["proofs"] = True

    # Merge strictly in input submission order; hits carry time_ms=None.
    verdicts: list[Verdict] = []
    out_obligations: list[Obligation] = []
    fresh_iter = iter(fresh_run.verdicts) if fresh_run is not None else iter(())
    fresh_obl_iter = iter(fresh.obligations)
    for obl, ref, hit in zip(obligations, refs_in_order, is_hit, strict=True):
        if hit:
            verdicts.append(Verdict(obligation_ref=ref, status="discharged", time_ms=None))
            out_obligations.append(obl.model_copy(update={"status": "discharged"}))
        else:
            verdicts.append(next(fresh_iter))
            out_obligations.append(next(fresh_obl_iter))

    run = Run(
        tool=ToolDescriptor(name=backend, version=engine.version, flags=[]),
        config={**fresh_config, "incremental": True, "cached": reused_refs},
        verdicts=verdicts,
    )
    result = CheckResult(
        obligations=out_obligations,
        source_obligations=list(obligations),
        proofs=fresh.proofs,
        counterexamples=fresh.counterexamples,
        diagnostics=fresh.diagnostics,
        translations=[*hit_translations, *fresh.translations],
        run=run,
    )

    # Record exactly as a plain check would (reused obligations land in the
    # I8 run + CAS + the G1 entry), then cache newly discharged misses.
    _refs, ledger_entry = _record_with_entry(result, store, ledger)
    seq = ledger_entry.seq
    run_ref = artifact_id(run)
    cache_items: list[dict[str, object]] = []
    for _obl, ref, ident, hit in zip(
        obligations, refs_in_order, identities_in_order, is_hit, strict=True
    ):
        if hit:
            continue
        fresh_verdict = next(
            (v for v in (fresh_run.verdicts if fresh_run else []) if v.obligation_ref == ref),
            None,
        )
        if fresh_verdict is not None and fresh_verdict.status == "discharged":
            cache_items.append(
                {
                    "identity": ident,
                    "backend": backend,
                    "tool_version": engine.version,
                    "obligation_ref": ref,
                    "run_ref": run_ref,
                    "ledger_seq": seq,
                    "status": "discharged",
                    "discipline": discipline,
                }
            )
    cache.put_many(cache_items)
    logger.debug(
        "check_incremental backend=%s reused=%d recomputed=%d",
        backend,
        len(reused_refs),
        len(miss_refs),
    )

    return IncrementalResult(
        result=result,
        reused=reused_refs,
        recomputed=miss_refs,
        merkle=_merkle_diff(old_known, set(identities_in_order)),
    )
