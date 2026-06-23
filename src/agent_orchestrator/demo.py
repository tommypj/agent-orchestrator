"""A runnable, offline demo of the orchestration engine.

Run with ``agent-orchestrator-demo`` (or ``python -m agent_orchestrator.demo``). It uses
the deterministic :class:`EchoRuntime`, so it needs no API key and makes no network
calls, yet exercises every guardrail end-to-end: concurrency caps, budget admission,
retry/backoff, the approval gate, and a cron routine firing.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from .config import Settings
from .logging_config import configure_logging
from .models import Agent, Routine
from .orchestrator import Orchestrator
from .scheduler import Scheduler


def _hr(title: str) -> None:
    print(f"\n=== {title} " + "=" * max(3, 56 - len(title)))


async def run_demo() -> None:
    configure_logging("WARNING")
    settings = Settings(
        global_max_concurrent_runs=4,
        global_monthly_budget_cents=1000.0,
        retry_base_delay_seconds=0.0,  # instant retries for a fast demo
        default_max_attempts=3,
    )
    orch = Orchestrator(settings=settings)
    sched = Scheduler(orch)

    researcher = orch.register_agent(
        Agent(id="researcher", name="Researcher", max_concurrent_runs=2, max_turns_per_run=20)
    )
    orch.register_agent(
        Agent(
            id="publisher",
            name="Publisher",
            requires_approval=True,
            instructions="Publishes content to production.",
        )
    )
    orch.register_agent(Agent(id="flaky", name="Flaky Worker", max_concurrent_runs=1))
    orch.register_agent(
        Agent(
            id="thrifty",
            name="Thrifty Agent",
            model="claude-haiku-4-5",
            monthly_budget_cents=0.5,
            est_run_cost_cents=0.4,
        )
    )

    # 1) Concurrency cap -----------------------------------------------------
    _hr("Concurrency cap (researcher: max 2 at once)")
    for i in range(5):
        orch.submit(researcher.id, f"Research topic #{i} [[turns=3]]")
    print(f"submitted 5 runs; tick() starts {orch.tick()} (capped at max_concurrent_runs=2)")
    await orch.idle()
    print(f"tick() again starts {orch.tick()}; draining the rest...")
    await orch.run_until_quiet()
    done = [r for r in orch.store.runs_for_agent(researcher.id) if r.status == "succeeded"]
    print(f"all {len(done)} researcher runs succeeded")

    # 2) Turn cap ------------------------------------------------------------
    _hr("Turn cap (agent ceiling = 20 turns)")
    run = orch.submit(researcher.id, "Deep dive [[turns=999]]")
    await orch.run_until_quiet()
    capped = orch.store.get_run(run.id)
    print(f"requested 999 turns; ran {capped.turns_used} and hit_turn_cap={capped.hit_turn_cap}")

    # 3) Retry with backoff --------------------------------------------------
    _hr("Retry then terminal failure (max_attempts=3)")
    run = orch.submit("flaky", "Do the thing [[fail]]")
    await orch.run_until_quiet()
    failed = orch.store.get_run(run.id)
    print(f"run status={failed.status} after attempts={failed.attempts}, error={failed.error!r}")

    # 4) Budget guardrail ----------------------------------------------------
    _hr("Budget admission (thrifty agent capped at 0.5 cents)")
    r1 = orch.submit("thrifty", "Cheap task [[turns=1]]")
    await orch.run_until_quiet()
    print(
        f"first run: status={orch.store.get_run(r1.id).status}, "
        f"agent spend={orch.budget.spent_by('thrifty'):.4f} cents"
    )
    r2 = orch.submit("thrifty", "Another task [[turns=1]]")
    orch.tick()  # admission check should block this one
    print(
        f"second run after tick: status={orch.store.get_run(r2.id).status} (blocked by budget cap)"
    )

    # 5) Human-in-the-loop approval -----------------------------------------
    _hr("Approval gate (publisher requires approval)")
    run = orch.submit("publisher", "Publish the launch post")
    print(
        f"submitted -> status={orch.store.get_run(run.id).status}; "
        f"pending approvals: {len(orch.pending_approvals())}"
    )
    orch.approve(run.id)
    await orch.run_until_quiet()
    print(f"after approve() -> status={orch.store.get_run(run.id).status}")

    # 6) Cron routine --------------------------------------------------------
    _hr("Cron routine fires autonomously")
    orch.store.put_routine(
        Routine(
            id="weekly-research",
            agent_id="researcher",
            name="Weekly research scan",
            cron="0 9 * * 1",  # Mondays at 09:00
            prompt="Run the weekly research scan [[turns=2]]",
            timezone="UTC",
        )
    )
    monday_9am = datetime(2026, 6, 22, 9, 0, tzinfo=UTC)  # a Monday
    fired = sched.tick(monday_9am)
    print(f"scheduler.tick(Mon 09:00) fired {len(fired)} run(s)")
    nxt = sched.next_fire("weekly-research", monday_9am)
    print(f"next fire after that: {nxt}")
    await orch.run_until_quiet()

    # Summary ----------------------------------------------------------------
    _hr("Summary")
    by_status: dict[str, int] = {}
    for r in orch.store.runs.values():
        by_status[r.status.value] = by_status.get(r.status.value, 0) + 1
    print(f"runs by status: {by_status}")
    print(
        f"total spend: {orch.budget.total_spent:.4f} cents "
        f"(global cap {settings.global_monthly_budget_cents} cents)"
    )


def main() -> None:
    """Console-script entry point."""
    asyncio.run(run_demo())


if __name__ == "__main__":
    main()
