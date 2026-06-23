"""Tests for the orchestration engine: concurrency, turn caps, budget, retries, approvals."""

from __future__ import annotations

import asyncio

import pytest

from agent_orchestrator.config import Settings
from agent_orchestrator.models import Agent, ApprovalStatus, RunStatus
from agent_orchestrator.orchestrator import Orchestrator
from agent_orchestrator.runtime import RunOutcome
from conftest import FakeClock, ScriptedRuntime


def make(settings=None, runtime=None, clock=None) -> Orchestrator:
    return Orchestrator(
        runtime=runtime or ScriptedRuntime(),
        settings=settings or Settings(global_max_concurrent_runs=4),
        clock=clock,
    )


async def test_submit_and_run_succeeds():
    orch = make()
    orch.register_agent(Agent(id="a", name="A"))
    run = orch.submit("a", "do work")
    assert run.status is RunStatus.QUEUED
    orch.tick()
    await orch.idle()
    assert orch.store.get_run(run.id).status is RunStatus.SUCCEEDED


async def test_unknown_agent_raises():
    orch = make()
    with pytest.raises(KeyError):
        orch.submit("ghost", "x")


async def test_disabled_agent_is_not_scheduled():
    orch = make()
    orch.register_agent(Agent(id="a", name="A", enabled=False))
    run = orch.submit("a", "x")
    assert orch.tick() == 0
    assert orch.store.get_run(run.id).status is RunStatus.QUEUED


async def test_per_agent_concurrency_cap():
    gate = asyncio.Event()
    runtime = ScriptedRuntime(gate=gate)
    orch = make(Settings(global_max_concurrent_runs=10), runtime=runtime)
    orch.register_agent(Agent(id="a", name="A", max_concurrent_runs=2))
    for i in range(5):
        orch.submit("a", f"task {i}")

    started = orch.tick()
    await asyncio.sleep(0.02)  # let tasks reach the gate
    assert started == 2
    assert runtime.active == 2

    gate.set()
    await orch.run_until_quiet()
    assert runtime.max_active == 2  # never exceeded the cap
    assert all(r.status is RunStatus.SUCCEEDED for r in orch.store.runs_for_agent("a"))


async def test_global_concurrency_cap():
    gate = asyncio.Event()
    runtime = ScriptedRuntime(gate=gate)
    orch = make(Settings(global_max_concurrent_runs=3), runtime=runtime)
    orch.register_agent(Agent(id="a", name="A", max_concurrent_runs=5))
    orch.register_agent(Agent(id="b", name="B", max_concurrent_runs=5))
    for _ in range(2):
        orch.submit("a", "x")
        orch.submit("b", "y")

    started = orch.tick()
    await asyncio.sleep(0.02)
    assert started == 3  # global cap, even though per-agent caps are higher
    gate.set()
    await orch.run_until_quiet()


async def test_turn_cap_outcome_propagates():
    runtime = ScriptedRuntime(
        behavior={
            "a": lambda p, mt: RunOutcome(
                ok=True, turns_used=mt, cost_cents=1.0, output="capped", hit_turn_cap=True
            )
        }
    )
    orch = make(runtime=runtime)
    orch.register_agent(Agent(id="a", name="A", max_turns_per_run=7))
    run = orch.submit("a", "deep dive")
    orch.tick()
    await orch.idle()
    done = orch.store.get_run(run.id)
    assert done.turns_used == 7  # the agent's cap was passed to the runtime
    assert done.hit_turn_cap is True


async def test_retry_then_terminal_failure():
    clock = FakeClock()
    runtime = ScriptedRuntime(
        behavior={
            "a": lambda p, mt: RunOutcome(
                ok=False, turns_used=1, cost_cents=0.1, output="", error="boom"
            )
        }
    )
    orch = make(
        Settings(global_max_concurrent_runs=4, retry_base_delay_seconds=1.0), runtime, clock
    )
    orch.register_agent(Agent(id="a", name="A"))
    run = orch.submit("a", "x")

    # attempt 1
    orch.tick()
    await orch.idle()
    assert orch.store.get_run(run.id).status is RunStatus.QUEUED
    assert run.attempts == 1
    # attempt 2 (after 1s backoff)
    clock.advance(1.0)
    orch.tick()
    await orch.idle()
    assert run.attempts == 2
    # attempt 3 (after 2s backoff) -> terminal
    clock.advance(2.0)
    orch.tick()
    await orch.idle()
    assert run.attempts == 3
    assert orch.store.get_run(run.id).status is RunStatus.FAILED
    assert run.error == "boom"


async def test_budget_admission_blocks_when_cap_reached():
    runtime = ScriptedRuntime(
        behavior={"a": lambda p, mt: RunOutcome(ok=True, turns_used=1, cost_cents=0.4, output="ok")}
    )
    orch = make(runtime=runtime)
    orch.register_agent(Agent(id="a", name="A", monthly_budget_cents=1.0, est_run_cost_cents=0.4))

    r1 = orch.submit("a", "one")
    orch.tick()
    await orch.idle()
    assert orch.store.get_run(r1.id).status is RunStatus.SUCCEEDED
    assert orch.budget.spent_by("a") == pytest.approx(0.4)

    r2 = orch.submit("a", "two")
    orch.tick()
    await orch.idle()  # 0.4 + 0.4 = 0.8 <= 1.0 -> admitted
    assert orch.store.get_run(r2.id).status is RunStatus.SUCCEEDED

    r3 = orch.submit("a", "three")
    assert orch.tick() == 0  # 0.8 + 0.4 = 1.2 > 1.0 -> blocked
    assert orch.store.get_run(r3.id).status is RunStatus.QUEUED


async def test_approval_gate_approve():
    orch = make()
    orch.register_agent(Agent(id="a", name="A", requires_approval=True))
    run = orch.submit("a", "publish")
    assert run.status is RunStatus.AWAITING_APPROVAL
    assert len(orch.pending_approvals()) == 1
    assert orch.tick() == 0  # not eligible while awaiting approval

    orch.approve(run.id)
    assert orch.store.get_run(run.id).status is RunStatus.QUEUED
    orch.tick()
    await orch.idle()
    assert orch.store.get_run(run.id).status is RunStatus.SUCCEEDED
    appr = orch.store.approval_for_run(run.id)
    assert appr.status is ApprovalStatus.APPROVED


async def test_approval_gate_reject():
    orch = make()
    orch.register_agent(Agent(id="a", name="A", requires_approval=True))
    run = orch.submit("a", "publish")
    orch.reject(run.id)
    assert orch.store.get_run(run.id).status is RunStatus.CANCELLED
    assert orch.tick() == 0
    assert orch.store.approval_for_run(run.id).status is ApprovalStatus.REJECTED
