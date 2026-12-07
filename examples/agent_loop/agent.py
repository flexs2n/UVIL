"""Repair agents for the agent-loop example (WI-4).

Every agent consumes ONLY the common-JSON feedback the harness provides
(`uvil.render.to_common_json` I6/I7 shapes) and returns the complete repaired
program text - one interface, four implementations:

- `LLMRepairAgent`: any OpenAI-compatible chat endpoint (plain stdlib HTTP,
  no provider SDK). Env-gated: `UVIL_AGENT_BASE_URL`, `UVIL_AGENT_MODEL`,
  `UVIL_AGENT_KEY`; without them it refuses to construct (the live arm is
  skip-if-absent everywhere, like every optional backend).
  Provider presets (no explicit base URL required): `FIREWORKS_API_KEY`
  resolves the Fireworks inference endpoint, `OPENAI_API_KEY` the OpenAI
  endpoint, and `UVIL_AGENT_PROVIDER=ollama` a local Ollama server (no key;
  `OLLAMA_HOST` overrides the default `localhost:11434`) - all three speak
  the OpenAI-compatible `/chat/completions` wire format.
- `AnthropicRepairAgent`: the native Anthropic Messages API (stdlib HTTP;
  different wire format - `x-api-key` + `anthropic-version` headers,
  `max_tokens`, text blocks). Env-gated: `ANTHROPIC_API_KEY` (+
  `UVIL_AGENT_MODEL`); `UVIL_AGENT_MAX_TOKENS` overrides the default 4096.
- `DemoRepairAgent`: the deterministic rule-based repairer that recorded the
  committed transcript (a real session of the loop, zero network).
- `ScriptedReplayAgent`: replays a committed transcript's replies verbatim -
  the deterministic replay CI and reviewers rely on.

`make_live_agent()` resolves the live arm from the environment, fail-loud:
an explicit `UVIL_AGENT_PROVIDER` names the provider (openai, anthropic,
fireworks, ollama, generic); otherwise key presence picks the preset.
"""

from __future__ import annotations

import json
import os
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol

BASE_URL_ENV = "UVIL_AGENT_BASE_URL"
MODEL_ENV = "UVIL_AGENT_MODEL"
KEY_ENV = "UVIL_AGENT_KEY"
PROVIDER_ENV = "UVIL_AGENT_PROVIDER"
FIREWORKS_KEY_ENV = "FIREWORKS_API_KEY"
FIREWORKS_BASE_URL = "https://api.fireworks.ai/inference/v1"
OPENAI_KEY_ENV = "OPENAI_API_KEY"
OPENAI_BASE_URL = "https://api.openai.com/v1"
ANTHROPIC_KEY_ENV = "ANTHROPIC_API_KEY"
ANTHROPIC_BASE_URL = "https://api.anthropic.com/v1"
ANTHROPIC_VERSION = "2023-06-01"
OLLAMA_HOST_ENV = "OLLAMA_HOST"
OLLAMA_DEFAULT_HOST = "localhost:11434"
MAX_TOKENS_ENV = "UVIL_AGENT_MAX_TOKENS"
DEFAULT_MAX_TOKENS = 4096
# the recorded X9 protocol for OpenAI-compatible arms (llm_agents passes the
# client's max_tokens through; the env override raises it for cap sweeps)
OPENAI_DEFAULT_MAX_TOKENS = 8192

# providers whose native surface is the OpenAI /chat/completions wire format
_OPENAI_COMPATIBLE_PROVIDERS = ("", "generic", "openai", "fireworks", "ollama")

_SYSTEM_PROMPT = (
    "You repair verification programs. You receive UVIL common-JSON feedback: "
    "I6 counterexamples (a refuting valuation for one obligation) and I7 "
    "diagnostics. Reply with the complete repaired Boogie program and nothing "
    "else. Keep every procedure you do not need to change byte-identical."
)


class RepairAgent(Protocol):
    def reply(self, iteration: int, program: str, feedback: list[dict[str, Any]]) -> str: ...


def _user_payload(program: str, feedback: list[dict[str, Any]]) -> str:
    """The user-turn content: the program plus the common-JSON feedback."""
    return json.dumps({"program": program, "feedback": feedback}, sort_keys=True)


@dataclass
class LLMRepairAgent:
    """OpenAI-compatible repair agent: OpenAI, Fireworks AI, Ollama, generic
    /chat/completions endpoints (stdlib HTTP, env-gated)."""

    base_url: str
    model: str
    key: str

    def __init__(self) -> None:
        provider = os.environ.get(PROVIDER_ENV, "").strip().lower()
        if provider not in _OPENAI_COMPATIBLE_PROVIDERS:
            raise RuntimeError(
                f"{PROVIDER_ENV}={provider!r} is not an OpenAI-compatible "
                f"provider ({', '.join(p or 'generic' for p in _OPENAI_COMPATIBLE_PROVIDERS)})"
            )
        base_url = os.environ.get(BASE_URL_ENV)
        if base_url is None:
            # Provider presets, named provider first, then key presence.
            # Each preset endpoint is OpenAI-compatible; only Ollama (local)
            # needs no key.
            if provider == "fireworks" or (not provider and os.environ.get(FIREWORKS_KEY_ENV)):
                base_url = FIREWORKS_BASE_URL
            elif provider == "openai" or (not provider and os.environ.get(OPENAI_KEY_ENV)):
                base_url = OPENAI_BASE_URL
            elif provider == "ollama":
                host = os.environ.get(OLLAMA_HOST_ENV, OLLAMA_DEFAULT_HOST)
                base_url = f"http://{host}/v1"
        # Bearer key: explicit UVIL_AGENT_KEY wins; otherwise bind strictly to the
        # selected provider so an OpenAI key is never leaked to Fireworks/Ollama
        # (or vice versa). Custom explicit URLs without a named provider fall back
        # to Fireworks then OpenAI when UVIL_AGENT_KEY is unset.
        key = os.environ.get(KEY_ENV)
        if key is None:
            if provider == "openai" or (not provider and base_url == OPENAI_BASE_URL):
                key = os.environ.get(OPENAI_KEY_ENV, "")
            elif provider == "fireworks" or (not provider and base_url == FIREWORKS_BASE_URL):
                key = os.environ.get(FIREWORKS_KEY_ENV, "")
            elif provider == "ollama":
                key = ""
            else:
                key = os.environ.get(FIREWORKS_KEY_ENV) or os.environ.get(OPENAI_KEY_ENV, "")
        model = os.environ.get(MODEL_ENV)
        if not base_url or not model:
            raise RuntimeError(
                f"the live LLM arm requires {BASE_URL_ENV} and {MODEL_ENV}, "
                f"or a provider preset: {FIREWORKS_KEY_ENV} / {OPENAI_KEY_ENV} / "
                f"{ANTHROPIC_KEY_ENV} + {MODEL_ENV}, or {PROVIDER_ENV}=ollama + "
                f"{MODEL_ENV} for a local server (skip-if-absent: the default "
                "suite never sets them)"
            )
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.key = key
        # per-call completion budget; UVIL_AGENT_MAX_TOKENS raises it for
        # cap sweeps (the Anthropic client reads the same env var)
        self.max_tokens = int(os.environ.get(MAX_TOKENS_ENV, str(OPENAI_DEFAULT_MAX_TOKENS)))
        self.temperature = 0.0
        self.last_usage: dict[str, Any] | None = None

    def complete(self, system: str, user: str, *, max_tokens: int | None = None) -> str:
        """One chat completion (temperature 0); usage stored on last_usage."""
        payload = json.dumps(
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": self.temperature,
                "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
            }
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.key:
            headers["Authorization"] = f"Bearer {self.key}"
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers=headers,
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            body = json.loads(response.read().decode("utf-8"))
        self.last_usage = body.get("usage")
        return str(body["choices"][0]["message"]["content"])

    def reply(self, iteration: int, program: str, feedback: list[dict[str, Any]]) -> str:
        del iteration
        return self.complete(_SYSTEM_PROMPT, _user_payload(program, feedback))


@dataclass
class AnthropicRepairAgent:
    """Native Anthropic Messages API repair agent (stdlib HTTP, env-gated).

    A separate wire format, not an OpenAI-compatible preset: `x-api-key` +
    `anthropic-version` headers, a top-level `system` field, a required
    `max_tokens`, and a text-block response body.
    """

    base_url: str
    model: str
    key: str
    max_tokens: int

    def __init__(self) -> None:
        base_url = os.environ.get(BASE_URL_ENV)
        key = os.environ.get(KEY_ENV) or os.environ.get(ANTHROPIC_KEY_ENV, "")
        if base_url is None and key:
            base_url = ANTHROPIC_BASE_URL
        model = os.environ.get(MODEL_ENV)
        if not base_url or not model or not key:
            raise RuntimeError(
                f"the Anthropic live arm requires {ANTHROPIC_KEY_ENV} and "
                f"{MODEL_ENV} (or {BASE_URL_ENV} + {KEY_ENV} for a compatible "
                "proxy; skip-if-absent: the default suite never sets them)"
            )
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.key = key
        self.max_tokens = int(os.environ.get(MAX_TOKENS_ENV, str(DEFAULT_MAX_TOKENS)))
        self.temperature = 0.0
        self.last_usage: dict[str, Any] | None = None

    def complete(self, system: str, user: str, *, max_tokens: int | None = None) -> str:
        """One Messages-API completion (temperature 0); usage on last_usage."""
        payload = json.dumps(
            {
                "model": self.model,
                "max_tokens": max_tokens if max_tokens is not None else self.max_tokens,
                "temperature": self.temperature,
                "system": system,
                "messages": [{"role": "user", "content": user}],
            }
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/messages",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": self.key,
                "anthropic-version": ANTHROPIC_VERSION,
            },
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            body = json.loads(response.read().decode("utf-8"))
        self.last_usage = body.get("usage")
        return "".join(
            str(block["text"]) for block in body["content"] if block.get("type") == "text"
        )

    def reply(self, iteration: int, program: str, feedback: list[dict[str, Any]]) -> str:
        del iteration
        return self.complete(_SYSTEM_PROMPT, _user_payload(program, feedback))


def make_live_agent() -> RepairAgent:
    """Resolve the live LLM agent from the environment, fail-loud.

    An explicit UVIL_AGENT_PROVIDER names the provider (openai, anthropic,
    fireworks, ollama, generic); without it, key presence picks the preset -
    Anthropic first (its own wire format, and only when no explicit base URL
    names an OpenAI-compatible endpoint), then Fireworks, then OpenAI inside
    the OpenAI-compatible client.
    """
    provider = os.environ.get(PROVIDER_ENV, "").strip().lower()
    if provider == "anthropic":
        return AnthropicRepairAgent()
    if (
        not provider
        and os.environ.get(BASE_URL_ENV) is None
        and os.environ.get(ANTHROPIC_KEY_ENV)
    ):
        return AnthropicRepairAgent()
    if provider in _OPENAI_COMPATIBLE_PROVIDERS:
        return LLMRepairAgent()
    raise RuntimeError(
        f"unknown {PROVIDER_ENV}={provider!r} (expected openai, anthropic, "
        "fireworks, ollama, or generic)"
    )


class DemoRepairAgent:
    """The deterministic repairer that recorded the committed transcript.

    Rule-based on purpose: it reacts to the I6 valuation's variable names (the
    only feedback signal it uses) with the saturating-clamp repair, so the
    recorded session is reproducible without any network or provider.
    """

    def reply(self, iteration: int, program: str, feedback: list[dict[str, Any]]) -> str:
        from repairs import repair_for

        return repair_for(iteration, program, feedback)


class ScriptedReplayAgent:
    """Replays a committed transcript's agent replies verbatim (zero network)."""

    def __init__(self, transcript: dict[str, Any]) -> None:
        self._replies = {
            it["iteration"]: it["agent_reply"]["program"]
            for it in transcript["iterations"]
            if it.get("agent_reply") is not None
        }

    def reply(self, iteration: int, program: str, feedback: list[dict[str, Any]]) -> str:
        del program, feedback
        return self._replies[iteration]  # KeyError = transcript drift: fail loud
