"""Tests for the runtime adapters (EchoRuntime + cost; ClaudeRuntime via a fake client)."""

from __future__ import annotations

import pytest

from agent_orchestrator.models import Agent
from agent_orchestrator.runtime import ClaudeRuntime, EchoRuntime, cost_cents


def test_cost_uses_price_table():
    # opus-4-8: $5/MTok in, $25/MTok out -> 500 / 2500 cents per MTok.
    c = cost_cents("claude-opus-4-8", input_tokens=1_000_000, output_tokens=1_000_000)
    assert round(c, 2) == round(500.0 + 2500.0, 2)


def test_unknown_model_falls_back_to_opus_pricing():
    assert cost_cents("mystery", 1_000_000, 0) == cost_cents("claude-opus-4-8", 1_000_000, 0)


async def test_echo_success():
    agent = Agent(id="a", name="A", max_turns_per_run=10)
    out = await EchoRuntime().run(agent=agent, prompt="hello [[turns=3]]", max_turns=10)
    assert out.ok
    assert out.turns_used == 3
    assert out.cost_cents > 0
    assert "A" in out.output


async def test_echo_respects_turn_cap():
    agent = Agent(id="a", name="A", max_turns_per_run=5)
    out = await EchoRuntime().run(agent=agent, prompt="x [[turns=100]]", max_turns=5)
    assert out.turns_used == 5
    assert out.hit_turn_cap is True


async def test_echo_simulated_failure():
    agent = Agent(id="a", name="A")
    out = await EchoRuntime().run(agent=agent, prompt="do it [[fail]]", max_turns=10)
    assert out.ok is False
    assert out.error == "simulated failure"


# --- ClaudeRuntime against a fake Anthropic async client -----------------------


class _Usage:
    def __init__(self, i, o):
        self.input_tokens = i
        self.output_tokens = o


class _Block:
    def __init__(self, text):
        self.type = "text"
        self.text = text


class _Response:
    def __init__(self, text, stop="end_turn", usage=(100, 50)):
        self.content = [_Block(text)]
        self.stop_reason = stop
        self.usage = _Usage(*usage)


class _FakeMessages:
    def __init__(self, response):
        self._response = response
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        return self._response


class _FakeClient:
    def __init__(self, response):
        self.messages = _FakeMessages(response)


async def test_claude_runtime_happy_path():
    client = _FakeClient(_Response("the answer", usage=(1000, 200)))
    runtime = ClaudeRuntime(client=client)
    agent = Agent(id="a", name="A", model="claude-opus-4-8")
    out = await runtime.run(agent=agent, prompt="question", max_turns=5)
    assert out.ok
    assert out.output == "the answer"
    assert out.turns_used == 1
    assert out.cost_cents == pytest.approx(cost_cents("claude-opus-4-8", 1000, 200))


async def test_claude_runtime_reports_errors_as_structured():
    class _Boom:
        async def create(self, **kwargs):
            raise RuntimeError("api down")

    client = type("C", (), {"messages": _Boom()})()
    out = await ClaudeRuntime(client=client).run(
        agent=Agent(id="a", name="A"), prompt="x", max_turns=3
    )
    assert out.ok is False
    assert "api down" in out.error
