"""`uvil` CLI entrypoint (typer).

Commands: init | put | get | render | schema | check | check-lean | attest |
record-translator | guarantees | check-esbmc | import-strata | import-verus |
import-smt2 | import-vc | check-isabelle | verify | mcp | serve | doctor |
bench | shadows | corpus verify | ledger append/verify/diff.
"""

from __future__ import annotations

from . import (  # noqa: F401 - register command groups on shared Typer apps
    artifacts,
    checks,
    eval,
    imports,
    project_cmd,
)
from ._common import app, console, err, ledger_app

__all__ = ["app", "console", "err", "ledger_app", "main"]


def main() -> None:
    app()


if __name__ == "__main__":
    main()
