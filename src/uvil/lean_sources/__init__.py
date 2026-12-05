"""Bundled Lean 4 verification modules (`Core.lean`, `Certificates.lean`).

Kept byte-identical to `lean/UVIL/*.lean` (enforced by tests) so non-editable
wheel installs do not depend on a source-repo checkout layout (R5).
"""

from __future__ import annotations

from importlib.resources import as_file, files
from pathlib import Path


def resolve_lean_resource(repo_path: Path, resource_name: str) -> Path:
    """Prefer the in-repo `lean/UVIL/<name>` when running from source, falling
    back to the packaged `uvil.lean_sources` resource inside installed wheels."""
    if repo_path.exists():
        return repo_path
    trav = files(__package__).joinpath(resource_name)
    with as_file(trav) as p:
        if not p.exists():
            raise FileNotFoundError(
                f"missing Lean resource {resource_name!r} at {repo_path} and in package"
            )
        return Path(p)
