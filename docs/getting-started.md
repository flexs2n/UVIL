# Getting Started

## Prerequisites

- **Python >= 3.12** and `pip`. The primary SMT backend (`z3-solver==5.1.0.0`) is installed via the `[smt]` or `[dev]` extras.

All other backends are **optional and skip-if-absent**: tests and CLI paths that need them skip cleanly when the binary is missing, and **hard-error** if a present binary does not match its pinned version (`docs/decisions/0002-tool-pinning.md`).

| Tool | Used for | Pin | Enable via |
|---|---|---|---|
| `z3-solver` | SMT checking (primary backend) | `5.1.0.0` pip wheel | `pip install -e ".[smt]"` (or `.[dev]`) |
| `elan` / Lean 4 | Kernel-attested Lean twins + certificates | `leanprover/lean4:v4.33.1` | on `PATH` or `~/.elan/bin` |
| Dafny | Dafny-to-Boogie import wrapper | `4.9.0` (dotnet tool) | on `PATH` |
| cvc5 | Second SMT backend (subprocess) | `1.2.1` binary | `UVIL_CVC5` env var |
| ESBMC | Model checking of C harnesses | `v8.5` (`8.5.0`) binary | `UVIL_ESBMC` / `PATH` |
| Pantograph REPL | Warm-backend pool (protocol v2) | built from `lean/pool/` | `UVIL_PANTOGRAPH` |
| Isabelle/HOL | HOL-twin attestation + BEq | `Isabelle2025` bundle | `UVIL_ISABELLE` |
| Strata / Strata-CLI | Strata dialect `.st` frontend & optional vendor run | `90f211c4` / `83dbf6f` | `UVIL_STRATA` (for `--vendor-verify`) |
| Verus | Rust/Verus scalar-contract frontend | `0.2026.09.06.8dea4a2` | `UVIL_VERUS` (optional comparison) |

## Installation

```sh
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip install -e ".[dev]"
```

## Quick Commands

Check a Boogie program end-to-end (import -> obligations -> Z3 -> CAS + G1 ledger entry):

```sh
uvil init
uvil check corpora/boogie/mod_reasoning.bpl
```

Run incrementally (second invocation reuses cached verdicts with zero solver calls):

```sh
uvil check corpora/boogie/mod_reasoning.bpl --incremental
uvil check corpora/boogie/mod_reasoning.bpl --incremental
```

Attest a Lean twin with the pinned kernel, then replay offline:

```sh
uvil check-lean corpora/boogie/mod_reasoning.bpl
uvil attest uvil:proof@1:<hash>
```

Run the benchmark and corpus integrity checks:

```sh
uvil bench --corpus corpora/churn --state .uvil-bench
uvil corpus verify corpora/boogie
python examples/repair_loop/experiment.py
```

Work with individual artifacts and backends:

```sh
uvil put examples/vec_push/obligation.json
uvil get uvil:obligation@1:<hash>
uvil schema obligation
uvil shadows examples/vec_push/spec.json
uvil render uvil:counterexample@1:<hash> --form human
uvil translate path/to/file.dfy
uvil check-esbmc examples/forge_on_uvil/clamp.c --timeout-s 60
uvil check-isabelle corpora/boogie/mod_reasoning.bpl
uvil import-strata corpora/strata/generated/gen_add_comm.st
uvil import-verus corpora/vericontest/generated/gen_add_comm.rs
uvil record-translator
uvil guarantees --emit --certify
uvil ledger verify
```

## AI Agents & Project Verification

```sh
uvil init --project
uvil doctor --json
uvil verify --changed --sarif uvil.sarif
uvil mcp --print-config
uvil serve --port 8765
python examples/mcp_agent_demo.py
```

See [AI Agents (MCP & HTTP) and Project Workflows](mcp-and-project.md) for full details.
