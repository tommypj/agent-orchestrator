"""Shared test fixtures and helpers."""

from __future__ import annotations

import pytest

from agent_orchestrator.config import Settings
from agent_orchestrator.runtime import AgentRuntime, RunOutcome


class FakeClock:
    """A controllable clock for deterministic time-based tests."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class ScriptedRuntime:
    """A runtime whose outcome is fully controlled, for testing the engine.

    ``behavior`` maps an agent id to a callable ``(prompt, max_turns) -> RunOutcome``;
    agents without an entry succeed trivially. A ``gate`` (asyncio.Event) can hold runs
    open to observe concurrency.
    """

    def __init__(self, behavior: dict | None = None, gate=None) -> None:
        self.behavior = behavior or {}
        self.gate = gate
        self.calls: list[str] = []
        self.active = 0
        self.max_active = 0

    async def run(self, *, agent, prompt, max_turns) -> RunOutcome:  # noqa: ANN001
        self.calls.append(agent.id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            if self.gate is not None:
                await self.gate.wait()
            fn = self.behavior.get(agent.id)
            if fn is not None:
                return fn(prompt, max_turns)
            return RunOutcome(ok=True, turns_used=1, cost_cents=1.0, output=f"ok:{prompt}")
        finally:
            self.active -= 1


# Ensure the protocol is satisfied (helps catch signature drift).
_: AgentRuntime = ScriptedRuntime()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        global_max_concurrent_runs=4,
        global_monthly_budget_cents=None,
        default_max_attempts=3,
        retry_base_delay_seconds=1.0,
    )
