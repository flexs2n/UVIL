# Demo: a real repair agent on the incremental protocol (WI-4, the W3 fix)

The repair loop the M5 protocol was built for, exercised by a real consumer:

    program -> import (WP) -> check_incremental (z3, verdict cache)
            -> common-JSON feedback (I6/I7) -> agent -> repaired program
            -> re-check incrementally (reused/recomputed per iteration)

The agent consumes ONLY the common-JSON feedback view
(`uvil.render.to_common_json`) - never native solver output - and returns the
complete repaired program. Untouched procedures keep byte-identical fragments,
so their obligations' identities are stable and their cached verdicts are
reused with no solver call: the P5 claim, finally measured by a consumer.

## Layout

- `agent.py` — the repair interface, three ways:
  - `LLMRepairAgent` — any OpenAI-compatible chat endpoint over plain stdlib
    HTTP (no provider SDK): presets for Fireworks AI (`FIREWORKS_API_KEY`),
    OpenAI (`OPENAI_API_KEY`), and Ollama (`UVIL_AGENT_PROVIDER=ollama`);
    generic endpoints via `UVIL_AGENT_BASE_URL` / `UVIL_AGENT_MODEL` /
    `UVIL_AGENT_KEY`; unset, it refuses to construct and the default suite
    skips the live arm.
  - `AnthropicRepairAgent` — the native Anthropic Messages API (stdlib
    HTTP): `ANTHROPIC_API_KEY` (+ `UVIL_AGENT_MODEL`).
  - `DemoRepairAgent` — the deterministic rule-based repairer that recorded
    the committed transcript (a real loop session, zero network).
  - `ScriptedReplayAgent` — replays a committed transcript verbatim.
- `loop.py` — `run_repair_loop` + the CLI modes (replay | `--record` | `--live`).
- `program.bpl` — the repair target: `clamp_ok` (correct, untouched by the
  repair) and `clamp_step` (the refuted bug).
- `transcript/transcript.json` — the recorded session: per-iteration program,
  feedback JSONs, agent reply, and the reused/recomputed partition. Recorded
  against a fresh state so the numbers are reproducible; the meta records
  which agent produced it (re-record with a live LLM via `--live`).
- `transcript/transcript_fireworks.json` — a LIVE session recorded through
  the Fireworks AI API (`meta.agent = "LLMRepairAgent"`, model
  `accounts/fireworks/models/glm-5p3-flash`, 2026-09-11): same loop, same
  transcript shape; the live agent's repair (spec-weakening to the true
  bound) differs from the demo agent's (code saturation), and the
  untouched procedure's cached verdict is reused all the same.

## The recorded session (2 iterations)

1. cold: 2 obligations, `0 reused / 2 recomputed` - `clamp_step`'s assert is
   refuted; the agent receives the I6 valuation (x == k) + I7 as common JSON.
2. repaired: the agent saturates the increment; `clamp_ok`'s cached verdict is
   REUSED (1 reused / 1 recomputed) and the repaired procedure discharges.

## Run

```sh
# the deterministic replay CI and reviewers see (zero network):
python examples/agent_loop/loop.py --state .uvil-agent-replay

# re-record with the deterministic repairer:
python examples/agent_loop/loop.py --record

# record a session with a live LLM (any OpenAI-compatible provider):
UVIL_AGENT_BASE_URL=https://api.example.com/v1 UVIL_AGENT_MODEL=... \
  python examples/agent_loop/loop.py --live
```

### Live arm providers

The live agent speaks two wire formats, chosen automatically:

- **OpenAI-compatible** (`LLMRepairAgent` — `/chat/completions`): any
  OpenAI-compatible endpoint, with presets — **Fireworks AI**
  (`FIREWORKS_API_KEY`), **OpenAI** (`OPENAI_API_KEY`), and **Ollama**
  (`UVIL_AGENT_PROVIDER=ollama`; local, no key, `OLLAMA_HOST` overrides
  `localhost:11434`).
- **Anthropic** (`AnthropicRepairAgent` — native Messages API:
  `x-api-key` + `anthropic-version` headers, `max_tokens`, text blocks):
  **Anthropic** (`ANTHROPIC_API_KEY`; `UVIL_AGENT_MAX_TOKENS` overrides the
  default 4096).

Resolution is fail-loud: an explicit `UVIL_AGENT_PROVIDER` (openai,
anthropic, fireworks, ollama, generic) names the provider, otherwise key
presence picks the preset; an explicit `UVIL_AGENT_BASE_URL` always wins
over any preset.

```sh
# bash — Fireworks AI (a live session is committed: transcript_fireworks.json)
export FIREWORKS_API_KEY=...
export UVIL_AGENT_MODEL=accounts/fireworks/models/glm-5p3-flash
python examples/agent_loop/loop.py --live

# bash — OpenAI
export OPENAI_API_KEY=...
export UVIL_AGENT_MODEL=gpt-4o
python examples/agent_loop/loop.py --live

# bash — Anthropic (native Messages API)
export ANTHROPIC_API_KEY=...
export UVIL_AGENT_MODEL=claude-sonnet-4
python examples/agent_loop/loop.py --live

# bash — Ollama (local, no key)
export UVIL_AGENT_PROVIDER=ollama
export UVIL_AGENT_MODEL=llama3.1:8b
python examples/agent_loop/loop.py --live
```

```powershell
# PowerShell — same presets by name
$env:FIREWORKS_API_KEY = "..."; $env:UVIL_AGENT_MODEL = "accounts/fireworks/models/glm-5p3-flash"
python examples/agent_loop/loop.py --live

$env:OPENAI_API_KEY = "...";    $env:UVIL_AGENT_MODEL = "gpt-4o"
python examples/agent_loop/loop.py --live

$env:ANTHROPIC_API_KEY = "..."; $env:UVIL_AGENT_MODEL = "claude-sonnet-4"
python examples/agent_loop/loop.py --live

$env:UVIL_AGENT_PROVIDER = "ollama"; $env:UVIL_AGENT_MODEL = "llama3.1:8b"
python examples/agent_loop/loop.py --live
```

The recorded transcript's `meta.agent` names the implementing class
(`LLMRepairAgent` / `AnthropicRepairAgent` / `DemoRepairAgent`), so a live
session and the deterministic demo are distinguished by replaying, not by
format. Only the Fireworks preset has a committed live transcript so far
(`transcript_fireworks.json`); the other providers are exercised by
resolution tests, not by recorded runs.

Replay asserts the recorded feedback and reuse numbers reproduce exactly;
drift is a hard error.
