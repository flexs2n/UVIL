"""Live LLM repair agents for the two-arm harness (X9).

Bridges the harness's `RepairAgent` protocol (`repair(source, feedback) ->
str | None`) to the env-gated live clients in `../agent_loop/agent.py`
(`make_live_agent`: Fireworks AI / OpenAI / Anthropic / Ollama / generic,
one connection resolution). The harness itself is untouched.

The repairer is form-agnostic: with `feedback_form="common"` the feedback
dict carries UVIL common-JSON artifacts (I7 diagnostics + I6
counterexamples); with `feedback_form="native"` it carries raw backend text
(`boogie_errors`, `z3_model`). Either way the model sees one JSON object and
must reply with the complete repaired program. Usage (tokens) and latency
are accumulated per instance; a fresh instance per entry gives per-entry
accounting.
"""

from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "examples" / "agent_loop"))

from agent import make_live_agent  # noqa: E402

MAX_TOKENS_PER_CALL = 8192
RETRY_BACKOFF_S = (5.0, 15.0)  # before retry 1, 2 (rate limits, transient 5xx)

_SYSTEM_PROMPT = (
    "You repair Boogie verification programs inside UVIL, a verification "
    "artifact interchange layer. You receive one JSON object with the current "
    "source and diagnostics. Depending on the run, the diagnostics are either "
    "UVIL common-JSON artifacts - diagnostics (I7: parse failures, unproved "
    "obligations) and counterexamples (I6: a refuting variable valuation for "
    "the failed obligation) - or raw backend text (boogie_errors lines, "
    "z3_model: the SMT-LIB model of a refuting assignment). UVIL's documented "
    "Boogie subset is straight-line int procedures with requires/assert - no "
    "if, call, while, uninterpreted functions, or non-int types. Reply with "
    "the COMPLETE repaired Boogie program and nothing else: no markdown "
    "fences, no commentary. Make the minimal change that makes the program "
    "parse and every assertion discharge; keep everything else byte-identical."
)

_FENCE_OPEN = re.compile(r"^```[a-zA-Z0-9_+-]*[ \t]*\n")
_FENCE_CLOSE = re.compile(r"\n?```[ \t]*$")


def strip_fences(text: str) -> str:
    """Strip one optional markdown code fence from the model's reply."""
    stripped = text.strip()
    stripped = _FENCE_OPEN.sub("", stripped, count=1)
    return _FENCE_CLOSE.sub("", stripped, count=1)


class LLMRepairer:
    """RepairAgent backed by the env-resolved live LLM client."""

    def __init__(self, temperature: float = 0.0) -> None:
        self.client = make_live_agent()
        self.client.temperature = temperature
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0
        self.latency_s = 0.0

    def repair(self, source: str, feedback: dict[str, Any]) -> str | None:
        user = json.dumps({"program": source, "feedback": feedback}, sort_keys=True)
        max_tokens = getattr(self.client, "max_tokens", MAX_TOKENS_PER_CALL)
        started = time.monotonic()
        text: str | None = None
        for attempt in range(len(RETRY_BACKOFF_S) + 1):
            try:
                text = self.client.complete(_SYSTEM_PROMPT, user, max_tokens=max_tokens)
                break
            except Exception:
                if attempt == len(RETRY_BACKOFF_S):
                    # network / HTTP / provider error after all retries: give
                    # up this entry (recorded as a give-up, never hidden)
                    return None
                time.sleep(RETRY_BACKOFF_S[attempt])
        assert text is not None
        self.latency_s += time.monotonic() - started
        self.calls += 1
        usage = getattr(self.client, "last_usage", None) or {}
        self.prompt_tokens += int(usage.get("prompt_tokens", usage.get("input_tokens", 0)) or 0)
        self.completion_tokens += int(
            usage.get("completion_tokens", usage.get("output_tokens", 0)) or 0
        )
        repaired = strip_fences(text)
        return repaired or None
