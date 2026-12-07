"""WI-4 agent-loop tests: transcript replay determinism + the reuse claim.

The committed transcript (`examples/agent_loop/transcript/transcript.json`)
is a recorded session of the repair loop against the incremental protocol.
Replaying it must reproduce, with zero network:

- the same iteration structure (2 iterations: cold refuted run -> repaired
  all-discharged run);
- the same per-iteration feedback JSONs (the I6/I7 common-JSON view);
- the same reused/recomputed partitions - the P5 claim: the untouched
  procedure's cached verdict survives the repair (iteration 2 reuses 1).

The live LLM arm (`LLMRepairAgent`) is env-gated (skip-if-absent): the
default suite never sets UVIL_AGENT_BASE_URL/UVIL_AGENT_MODEL.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "examples" / "agent_loop"))

from agent import (  # noqa: E402
    AnthropicRepairAgent,
    LLMRepairAgent,
    ScriptedReplayAgent,
    make_live_agent,
)
from loop import TRANSCRIPT_PATH, _assert_replay_matches, run_repair_loop  # noqa: E402

TRANSCRIPT = json.loads(TRANSCRIPT_PATH.read_text(encoding="utf-8"))
PROGRAM = (REPO_ROOT / "examples" / "agent_loop" / "program.bpl").read_text(encoding="utf-8")


def test_transcript_records_the_repair_story() -> None:
    iterations = TRANSCRIPT["iterations"]
    assert len(iterations) == 2
    first, second = iterations
    # cold run: everything recomputes, the bug is refuted with I6+I7 feedback
    assert (first["reused"], first["recomputed"]) == (0, 2)
    assert first["agent_reply"] is not None
    kinds = {f["uvil_type"] for f in first["feedback"]}
    assert kinds == {"counterexample", "diagnostic"}
    # repaired run: the untouched procedure's verdict is reused, no solver call
    assert (second["reused"], second["recomputed"]) == (1, 1)
    assert all(v == "discharged" for v in second["verdicts"].values())
    assert TRANSCRIPT["final"]["all_discharged"] is True


def test_transcript_replay_is_deterministic(tmp_path: Path) -> None:
    replayed = run_repair_loop(PROGRAM, ScriptedReplayAgent(TRANSCRIPT), tmp_path)
    _assert_replay_matches(replayed, TRANSCRIPT)


def test_replay_reports_reuse_in_the_run_summary(tmp_path: Path) -> None:
    replayed = run_repair_loop(PROGRAM, ScriptedReplayAgent(TRANSCRIPT), tmp_path)
    (second,) = [it for it in replayed["iterations"] if it["iteration"] == 2]
    assert second["reused"] == 1 and second["recomputed"] == 1


def test_live_llm_agent_is_env_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "UVIL_AGENT_BASE_URL",
        "UVIL_AGENT_MODEL",
        "FIREWORKS_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "UVIL_AGENT_PROVIDER",
    ):
        monkeypatch.delenv(var, raising=False)
    with pytest.raises(RuntimeError, match="UVIL_AGENT_BASE_URL"):
        LLMRepairAgent()


def test_live_llm_agent_fireworks_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    """FIREWORKS_API_KEY + model, no explicit base URL: the Fireworks
    inference endpoint (OpenAI-compatible) is the resolved default."""
    monkeypatch.delenv("UVIL_AGENT_BASE_URL", raising=False)
    monkeypatch.delenv("UVIL_AGENT_KEY", raising=False)
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw-test-key")
    monkeypatch.setenv("UVIL_AGENT_MODEL", "accounts/fireworks/models/glm-5p3-flash")
    agent = LLMRepairAgent()
    assert agent.base_url == "https://api.fireworks.ai/inference/v1"
    assert agent.model == "accounts/fireworks/models/glm-5p3-flash"


def test_live_llm_agent_fireworks_key_falls_back_for_explicit_base_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit UVIL_AGENT_BASE_URL still reuses FIREWORKS_API_KEY as the
    bearer key when UVIL_AGENT_KEY is unset."""
    monkeypatch.setenv("UVIL_AGENT_BASE_URL", "https://example.com/v1")
    monkeypatch.delenv("UVIL_AGENT_KEY", raising=False)
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw-test-key")
    monkeypatch.setenv("UVIL_AGENT_MODEL", "accounts/fireworks/models/glm-5p3-flash")
    agent = LLMRepairAgent()
    assert agent.base_url == "https://example.com/v1"
    assert agent.key == "fw-test-key"


def test_live_llm_agent_openai_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UVIL_AGENT_BASE_URL", raising=False)
    monkeypatch.delenv("UVIL_AGENT_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    monkeypatch.setenv("UVIL_AGENT_MODEL", "gpt-4o")
    agent = LLMRepairAgent()
    assert agent.base_url == "https://api.openai.com/v1"
    assert agent.key == "sk-test-key"


def test_live_llm_agent_ollama_preset(monkeypatch: pytest.MonkeyPatch) -> None:
    """UVIL_AGENT_PROVIDER=ollama targets the local server's OpenAI-compatible
    /v1 layer; no key is required."""
    for var in (
        "UVIL_AGENT_BASE_URL",
        "UVIL_AGENT_KEY",
        "FIREWORKS_API_KEY",
        "OPENAI_API_KEY",
        "OLLAMA_HOST",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("UVIL_AGENT_PROVIDER", "ollama")
    monkeypatch.setenv("UVIL_AGENT_MODEL", "llama3.1:8b")
    agent = LLMRepairAgent()
    assert agent.base_url == "http://localhost:11434/v1"
    assert agent.key == ""


def test_live_llm_agent_ollama_host_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UVIL_AGENT_BASE_URL", raising=False)
    monkeypatch.setenv("UVIL_AGENT_PROVIDER", "ollama")
    monkeypatch.setenv("OLLAMA_HOST", "127.0.0.1:11500")
    monkeypatch.setenv("UVIL_AGENT_MODEL", "llama3.1:8b")
    agent = LLMRepairAgent()
    assert agent.base_url == "http://127.0.0.1:11500/v1"


def test_live_llm_agent_named_provider_wins_over_key_presence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With both keys present, the named provider decides; key presence alone
    is only the fallback order."""
    monkeypatch.delenv("UVIL_AGENT_BASE_URL", raising=False)
    monkeypatch.delenv("UVIL_AGENT_KEY", raising=False)
    monkeypatch.setenv("UVIL_AGENT_PROVIDER", "openai")
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw-test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    monkeypatch.setenv("UVIL_AGENT_MODEL", "gpt-4o")
    agent = LLMRepairAgent()
    assert agent.base_url == "https://api.openai.com/v1"
    assert agent.key == "sk-test-key"


def test_factory_routes_anthropic(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UVIL_AGENT_BASE_URL", raising=False)
    monkeypatch.delenv("UVIL_AGENT_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-key")
    monkeypatch.setenv("UVIL_AGENT_MODEL", "claude-sonnet-4")
    agent = make_live_agent()
    assert isinstance(agent, AnthropicRepairAgent)
    assert agent.base_url == "https://api.anthropic.com/v1"
    assert agent.key == "sk-ant-test-key"
    assert agent.max_tokens == 4096


def test_factory_unknown_provider_fails_loud(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("UVIL_AGENT_PROVIDER", "midjourney")
    with pytest.raises(RuntimeError, match="UVIL_AGENT_PROVIDER"):
        make_live_agent()


def test_anthropic_agent_requires_key(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("UVIL_AGENT_BASE_URL", "UVIL_AGENT_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("UVIL_AGENT_MODEL", "claude-sonnet-4")
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        AnthropicRepairAgent()


@pytest.mark.skipif(
    not __import__("os").environ.get("UVIL_AGENT_BASE_URL"),
    reason="live LLM arm: UVIL_AGENT_BASE_URL not set (never set in the default suite)",
)
def test_live_llm_agent_repairs_end_to_end(tmp_path: Path) -> None:
    agent = LLMRepairAgent()
    transcript = run_repair_loop(PROGRAM, agent, tmp_path)
    assert transcript["final"]["all_discharged"] is True


def test_live_llm_agent_never_leaks_keys_across_providers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for var in ("UVIL_AGENT_BASE_URL", "UVIL_AGENT_KEY", "FIREWORKS_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("UVIL_AGENT_MODEL", "llama3.1:8b")
    monkeypatch.setenv("UVIL_AGENT_PROVIDER", "ollama")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-openai")
    ollama_agent = LLMRepairAgent()
    assert ollama_agent.key == ""

    monkeypatch.setenv("UVIL_AGENT_PROVIDER", "fireworks")
    fw_agent = LLMRepairAgent()
    assert fw_agent.key == ""

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("FIREWORKS_API_KEY", "fw-secret")
    monkeypatch.setenv("UVIL_AGENT_PROVIDER", "openai")
    openai_agent = LLMRepairAgent()
    assert openai_agent.key == ""
