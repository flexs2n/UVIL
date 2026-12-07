"""Boundary validation of artifact semantics-model and theory references."""

from __future__ import annotations

from ..semmodels import DEFAULT_REGISTRY as DEFAULT_SEMMODEL_REGISTRY
from ..theories import DEFAULT_REGISTRY as DEFAULT_THEORY_REGISTRY
from .obligation import Obligation
from .program import Program
from .spec import Specification


def validate_artifact_registries(model: Program | Specification | Obligation) -> None:
    """Validate that `semantics_model` and `theories` resolve in the registered catalogs.

    Called at CLI, import, and checker dispatch boundaries (fail-loud) without
    breaking lightweight identity-key or unit stubs.
    """
    try:
        DEFAULT_SEMMODEL_REGISTRY.get(model.semantics_model)
    except KeyError as e:
        raise ValueError(f"unregistered semantics_model: {model.semantics_model!r}") from e

    if isinstance(model, (Specification, Obligation)):
        for theory_ref in model.theories:
            try:
                DEFAULT_THEORY_REGISTRY.get(theory_ref)
            except KeyError as e:
                raise ValueError(f"unregistered theory reference: {theory_ref!r}") from e
