# AI Agents (MCP & HTTP) and Project Workflows

UVIL can run both as a **machine-native verification service for AI agents** (via the built-in Model Context Protocol server, local HTTP JSON API, and `--json` CLI flags) and as a **project-level verification runner for engineers** (`uvil.toml`, `uvil verify`, git-diff filtering, `Cargo.toml` / `compile_commands.json` discovery, real verifier VC extraction, Alethe/Carcara proof certificates, and SARIF 2.1.0 CI output).

## 1. Native MCP Server for AI Agents (`uvil mcp`)

UVIL ships a zero-dependency MCP JSON-RPC 2.0 server over stdio:

```sh
uvil mcp --print-config
uvil mcp --print-config --mode uvx
uvil mcp --state .uvil
```

Exposed MCP tools:
- `uvil_capabilities`: checks installed/pinned backends (`z3`, `cvc5`, `carcara`, `lean4`, `isabelle`, `dafny`, `esbmc`, `verus`).
- `uvil_check`: verifies inline code (`source` + `language`) or file paths/CAS IDs with `oblid:` incremental caching, structured `I6` counterexamples, `I7` diagnostics, optional `--proofs` extraction, and optional `--escalate-lean`.
- `uvil_check_lean` / `uvil_check_isabelle`: kernel-attested ITP checks (`--beq` supported).
- `uvil_import_vc`: imports multi-query stateful `.smt2` sessions or extracts VCs from Dafny (`/proverLog`), Verus (`--log smt`), ESBMC (`--smt-formula-only`), or Boogie.
- `uvil_verify_project`: runs project-wide or git-changed incremental verification with optional SARIF output.
- `uvil_inspect` / `uvil_guarantees` / `uvil_attest` / `uvil_ledger_verify` / `uvil_shadows`.

Runnable end-to-end demo:

```sh
python examples/mcp_agent_demo.py
```

## 2. Local HTTP JSON API (`uvil serve`)

Start a local loopback HTTP daemon (`127.0.0.1:8765` by default):

```sh
uvil serve --host 127.0.0.1 --port 8765 --state .uvil
```

Endpoints:
- `GET /v1/health`, `GET /v1/capabilities`, `GET /v1/roots`, `GET /v1/ledger/verify`, `GET /v1/artifacts/<id>`
- `POST /v1/check`, `POST /v1/check-lean`, `POST /v1/check-isabelle`, `POST /v1/import-vc`, `POST /v1/verify-project`, `POST /v1/guarantees`, `POST /v1/attest`, `POST /v1/shadows`

## 3. Project Configuration & Repo Workflows (`uvil.toml` + `uvil verify`)

Initialize a project workspace with a starter `uvil.toml`:

```sh
uvil init --project
uvil doctor --json
uvil verify --changed --sarif uvil.sarif
```

Key capabilities:
- **Multi-language discovery**: automatically discovers `.bpl`, `.dfy`, `.st`, `.smt2`, Verus `.rs` (`verus!` blocks in `Cargo.toml` repos), and C harnesses (`compile_commands.json` `-I`/`-D` flags supported).
- **Git-aware incremental checking**: `--changed` or `--git-ref origin/main` filters discovery to modified/untracked files while `oblid:` caching skips unchanged obligations across edits.
- **Real verifier VC dumps (`uvil import-vc` & `--dafny-mode auto`)**: slices stateful `push`/`pop`/`reset`/`check-sat` `.smt2` logs into stateless VCs (including Verus `--log smt` + VIR metadata via `uvil import-vc --format verus`). Scalar LIA, fixed-width `BitVec`, Int `Array`, and `Seq` VCs lower into core-AST obligations compatible with Lean 4 (`omega` / `bv_decide` / `grind`), Isabelle, and roundtrip; uninterpreted functions and datatypes travel as SHA-256-pinned `model:smtlib2-raw.v1` passthrough obligations without fabricating ITP guarantees.
- **SMT proof certificates (`--proofs`) & Lean escalation (`--escalate-lean`)**:
  - `z3`: extracts and structurally audits `z3-proof-sexpr` payloads (`checker.independent=False`, honest G1).
  - `cvc5`: extracts Alethe proofs and checks them with pinned `carcara` (`UVIL_CARCARA`, `checker.independent=True` + replayable via `uvil attest`).
  - `--escalate-lean`: automatically discharges core-AST Z3-proven obligations through the Lean 4 kernel + `--beq` when `elan` is installed.
