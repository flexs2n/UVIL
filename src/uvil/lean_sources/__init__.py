"""Bundled Lean 4 verification modules (`Core.lean`, `Certificates.lean`).

Kept byte-identical to `lean/UVIL/*.lean` (enforced by tests) so non-editable
wheel installs do not depend on a source-repo checkout layout (R5).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from importlib.resources import as_file, files
from pathlib import Path


@contextmanager
def open_lean_resource(repo_path: Path, resource_name: str) -> Iterator[Path]:
    """Yield the in-repo `lean/UVIL/<name>` or keep the packaged `as_file` context
    open while the caller reads or passes the path to a subprocess (R5)."""
    if repo_path.exists():
        yield repo_path
        return
    trav = files(__package__).joinpath(resource_name)
    with as_file(trav) as p:
        if not p.exists():
            raise FileNotFoundError(
                f"missing Lean resource {resource_name!r} at {repo_path} and in package"
            )
        yield Path(p)


def read_lean_resource(repo_path: Path, resource_name: str) -> str:
    """Read `lean/UVIL/<name>` (preferring repo path, falling back to package resource)."""
    with open_lean_resource(repo_path, resource_name) as p:
        return p.read_text(encoding="utf-8")


def resolve_lean_resource(repo_path: Path, resource_name: str) -> Path:
    """Prefer the in-repo `lean/UVIL/<name>` when running from source, falling
    back to the packaged `uvil.lean_sources` resource inside installed wheels.

    Prefer `open_lean_resource` or `read_lean_resource` when running from
    zip-packaged wheels so extracted temporary paths outlive the read."""
    if repo_path.exists():
        return repo_path
    trav = files(__package__).joinpath(resource_name)
    with as_file(trav) as p:
        if not p.exists():
            raise FileNotFoundError(
                f"missing Lean resource {resource_name!r} at {repo_path} and in package"
            )
        return Path(p)
