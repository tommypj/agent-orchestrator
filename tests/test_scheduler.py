"""Tests for the cron scheduler firing routines."""

from __future__ import annotations

from datetime import UTC, datetime

from agent_orchestrator.config import Settings
from agent_orchestrator.models import Agent, Routine
from agent_orchestrator.orchestrator import Orchestrator
from agent_orchestrator.scheduler import Scheduler
from conftest import ScriptedRuntime

MONDAY_9 = datetime(2026, 6, 22, 9, 0, tzinfo=UTC)  # a Monday


def build() -> tuple[Orchestrator, Scheduler]:
    orch = Orchestrator(runtime=ScriptedRuntime(), settings=Settings(global_max_concurrent_runs=4))
    orch.register_agent(Agent(id="a", name="A"))
    orch.store.put_routine(
        Routine(
            id="r1", agent_id="a", name="weekly", cron="0 9 * * 1", prompt="scan", timezone="UTC"
        )
    )
    return orch, Scheduler(orch)


async def test_fires_when_due_and_submits_a_run():
    orch, sched = build()
    fired = sched.tick(MONDAY_9)
    assert len(fired) == 1
    run = orch.store.get_run(fired[0])
    assert run.trigger == "routine:r1"
    orch.tick()
    await orch.idle()
    assert orch.store.get_run(fired[0]).status == "succeeded"


def test_does_not_fire_when_not_due():
    _, sched = build()
    assert sched.tick(datetime(2026, 6, 23, 9, 0, tzinfo=UTC)) == []  # Tuesday


def test_does_not_double_fire_within_same_minute():
    _, sched = build()
    assert len(sched.tick(MONDAY_9)) == 1
    assert sched.tick(MONDAY_9) == []  # same minute -> no refire
    # A later matching minute fires again.
    assert len(sched.tick(datetime(2026, 6, 29, 9, 0, tzinfo=UTC))) == 1  # next Monday


def test_disabled_routine_does_not_fire():
    orch, sched = build()
    orch.store.routines["r1"].enabled = False
    assert sched.tick(MONDAY_9) == []


def test_timezone_is_respected():
    orch = Orchestrator(runtime=ScriptedRuntime(), settings=Settings())
    orch.register_agent(Agent(id="a", name="A"))
    orch.store.put_routine(
        Routine(
            id="r",
            agent_id="a",
            name="ny",
            cron="0 9 * * *",
            prompt="x",
            timezone="America/New_York",
        )
    )
    sched = Scheduler(orch)
    # 09:00 in New York on 2026-06-22 is 13:00 UTC (EDT, UTC-4).
    assert sched.tick(datetime(2026, 6, 22, 13, 0, tzinfo=UTC)) != []
    # 09:00 UTC is NOT 09:00 New York, so no fire.
    assert sched.tick(datetime(2026, 6, 22, 9, 0, tzinfo=UTC)) == []


def test_next_fire_computes_following_occurrence():
    _, sched = build()
    nxt = sched.next_fire("r1", MONDAY_9)
    assert nxt.hour == 9 and nxt.weekday() == 0  # next Monday 09:00
