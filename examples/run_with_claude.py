"""Wire the orchestrator to a real Claude agent.

Requires the optional extra and an API key:

    pip install 'agent-orchestrator[claude]'
    export ANTHROPIC_API_KEY=sk-ant-...
    python examples/run_with_claude.py

Everything except the runtime is identical to the offline demo — that's the point:
the guardrails (concurrency, turn caps, budget, retries, approvals, cron) don't change
when you swap EchoRuntime for ClaudeRuntime.
"""

from __future__ import annotations

import asyncio

from agent_orchestrator.config import Settings
from agent_orchestrator.models import Agent
from agent_orchestrator.orchestrator import Orchestrator
from agent_orchestrator.runtime import ClaudeRuntime


async def main() -> None:
    orch = Orchestrator(
        runtime=ClaudeRuntime(),  # uses the Anthropic SDK + ANTHROPIC_API_KEY
        settings=Settings(
            global_max_concurrent_runs=2,
            global_monthly_budget_cents=500.0,  # hard stop at $5 of spend
        ),
    )
    orch.register_agent(
        Agent(
            id="researcher",
            name="Researcher",
            model="claude-opus-4-8",
            instructions="You are a concise research assistant. Answer in 3 bullet points.",
            max_concurrent_runs=1,
            max_turns_per_run=4,
            monthly_budget_cents=100.0,  # this agent may spend at most $1
        )
    )

    run = orch.submit("researcher", "What are three benefits of durable job queues?")
    await orch.run_until_quiet()

    done = orch.store.get_run(run.id)
    print(f"status={done.status} turns={done.turns_used} cost={done.cost_cents:.3f} cents")
    print(done.output)


if __name__ == "__main__":
    asyncio.run(main())
