# Zero-Friction CI Action & `uvx` MCP Setup

## 1. GitHub Actions (`uvil-verify` + Code Scanning SARIF)

UVIL provides a reusable composite action at [`.github/actions/uvil-verify/action.yml`](https://github.com/flexs2n/UVIL/blob/main/.github/actions/uvil-verify/action.yml) that verifies changed files incrementally, writes a step summary, and optionally uploads SARIF 2.1.0 findings to GitHub Code Scanning:

```yaml
name: Verify Contracts
on: [pull_request]

permissions:
  contents: read
  security-events: write

jobs:
  uvil:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: flexs2n/UVIL/.github/actions/uvil-verify@main
        with:
          git-ref: origin/${{ github.base_ref }}
          upload-sarif: "true"
          sarif-file: uvil.sarif
```

To test against a local checkout inside the UVIL repository itself, set `uvil-spec: ".[smt]"`.

## 2. Zero-Clone `uvx` MCP Config for AI Coding Agents

Print a ready-to-paste MCP client configuration for Claude Code, Cursor, or Antigravity:

```sh
uvil mcp --print-config --mode uvx
```

Generated configuration:

```json
{
  "mcpServers": {
    "uvil": {
      "command": "uvx",
      "args": ["--from", "uvil[smt]", "uvil", "mcp", "--state", ".uvil"]
    }
  }
}
```

For local development inside a virtual environment, omit `--mode uvx` (defaults to `--mode python`).
