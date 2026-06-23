"""In-memory state store for agents, runs, routines, and approvals.

A single process owns the event loop, so plain dicts are safe. The store is a thin
boundary: swap it for a database-backed implementation without touching the engine.
"""

from __future__ import annotations

from .models import Agent, Approval, Routine, RunRecord, RunStatus


class Store:
    """Holds all orchestration state."""

    def __init__(self) -> None:
        self.agents: dict[str, Agent] = {}
        self.runs: dict[str, RunRecord] = {}
        self.routines: dict[str, Routine] = {}
        self.approvals: dict[str, Approval] = {}

    # --- agents ---
    def put_agent(self, agent: Agent) -> None:
        self.agents[agent.id] = agent

    def get_agent(self, agent_id: str) -> Agent | None:
        return self.agents.get(agent_id)

    # --- runs ---
    def put_run(self, run: RunRecord) -> None:
        self.runs[run.id] = run

    def get_run(self, run_id: str) -> RunRecord | None:
        return self.runs.get(run_id)

    def runs_for_agent(self, agent_id: str) -> list[RunRecord]:
        return [r for r in self.runs.values() if r.agent_id == agent_id]

    def active_count(self, agent_id: str) -> int:
        """Runs of one agent currently executing."""
        return sum(
            1
            for r in self.runs.values()
            if r.agent_id == agent_id and r.status == RunStatus.RUNNING
        )

    def global_active_count(self) -> int:
        """Runs executing across all agents."""
        return sum(1 for r in self.runs.values() if r.status == RunStatus.RUNNING)

    # --- routines ---
    def put_routine(self, routine: Routine) -> None:
        self.routines[routine.id] = routine

    # --- approvals ---
    def put_approval(self, approval: Approval) -> None:
        self.approvals[approval.id] = approval

    def approval_for_run(self, run_id: str) -> Approval | None:
        return next((a for a in self.approvals.values() if a.run_id == run_id), None)
