"""Spend guardrails: a per-agent and global budget ledger.

The orchestrator consults :meth:`BudgetGuard.can_spend` *before* admitting a run and
calls :meth:`record` *after* it finishes, so a runaway agent is stopped at the gate
rather than discovered on the invoice. This mirrors the real lesson that concurrency
caps alone aren't enough — you also need a hard spend ceiling.
"""

from __future__ import annotations


class BudgetGuard:
    """Tracks cumulative spend (in cents) per agent and globally.

    Spend is cumulative for the lifetime of the guard. A production deployment would
    key the ledger by billing period (e.g. month); the admission logic is identical.
    """

    def __init__(self, global_cap_cents: float | None = None) -> None:
        self._global_cap = global_cap_cents
        self._global_spent = 0.0
        self._by_agent: dict[str, float] = {}

    def can_spend(
        self, agent_id: str, estimate_cents: float, agent_cap_cents: float | None
    ) -> bool:
        """Return True if spending ``estimate_cents`` keeps both caps satisfied."""
        if self._global_cap is not None and self._global_spent + estimate_cents > self._global_cap:
            return False
        return not (
            agent_cap_cents is not None
            and self._by_agent.get(agent_id, 0.0) + estimate_cents > agent_cap_cents
        )

    def record(self, agent_id: str, cost_cents: float) -> None:
        """Add actual spend to the agent and global ledgers."""
        self._by_agent[agent_id] = self._by_agent.get(agent_id, 0.0) + cost_cents
        self._global_spent += cost_cents

    def spent_by(self, agent_id: str) -> float:
        """Cumulative spend for one agent."""
        return self._by_agent.get(agent_id, 0.0)

    @property
    def total_spent(self) -> float:
        """Cumulative spend across all agents."""
        return self._global_spent
