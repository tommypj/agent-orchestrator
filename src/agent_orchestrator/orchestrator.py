"""The orchestration engine.

Holds the run loop that turns queued work into executed runs while enforcing the
guardrails that make autonomous agents safe to operate:

* **concurrency caps** — per-agent (``max_concurrent_runs``) and global, so a burst
  of work queues instead of stampeding;
* **turn caps** — every run is bounded by the agent's ``max_turns_per_run``;
* **budget admission** — a run only starts if the projected spend keeps the agent and
  global caps satisfied;
* **retries with backoff** — transient failures re-queue with exponential backoff up
  to ``max_attempts``, then fail terminally;
* **human-in-the-loop approval** — agents marked ``requires_approval`` hold their runs
  in ``awaiting_approval`` until a human approves or rejects.

The engine is driven by :meth:`tick` (admit + start eligible runs) and :meth:`idle`
(await in-flight), which makes its behavior fully deterministic to test.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable

from .budget import BudgetGuard
from .config import Settings, get_settings
from .logging_config import get_logger
from .models import Agent, Approval, ApprovalStatus, RunRecord, RunStatus
from .runtime import AgentRuntime, EchoRuntime
from .store import Store

logger = get_logger()


class Orchestrator:
    """Schedules and executes agent runs under strict guardrails."""

    def __init__(
        self,
        runtime: AgentRuntime | None = None,
        settings: Settings | None = None,
        store: Store | None = None,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.store = store or Store()
        self.runtime = runtime or EchoRuntime()
        self.budget = BudgetGuard(self.settings.global_monthly_budget_cents)
        self._now = clock or time.time
        self._inflight: dict[str, asyncio.Task[None]] = {}

    # ------------------------------------------------------------------ agents
    def register_agent(self, agent: Agent) -> Agent:
        """Register (or replace) an agent definition."""
        self.store.put_agent(agent)
        return agent

    # -------------------------------------------------------------------- runs
    def submit(
        self,
        agent_id: str,
        prompt: str,
        *,
        max_attempts: int | None = None,
        trigger: str = "manual",
    ) -> RunRecord:
        """Queue a run for an agent. If the agent requires approval, it waits for one."""
        agent = self.store.get_agent(agent_id)
        if agent is None:
            raise KeyError(f"unknown agent: {agent_id}")
        now = self._now()
        run = RunRecord(
            id=f"run_{uuid.uuid4().hex[:10]}",
            agent_id=agent_id,
            prompt=prompt,
            max_attempts=max_attempts or self.settings.default_max_attempts,
            trigger=trigger,
            created_at=now,
            next_run_at=now,
        )
        if agent.requires_approval:
            run.status = RunStatus.AWAITING_APPROVAL
            self.store.put_run(run)
            approval = Approval(
                id=f"appr_{uuid.uuid4().hex[:10]}",
                run_id=run.id,
                agent_id=agent_id,
                reason=f"Run for {agent.name} awaiting human approval",
                created_at=now,
            )
            self.store.put_approval(approval)
            logger.info("approval_filed", extra={"run": run.id, "agent": agent_id})
        else:
            self.store.put_run(run)
            logger.info(
                "run_submitted", extra={"run": run.id, "agent": agent_id, "trigger": trigger}
            )
        return run

    def approve(self, run_id: str) -> RunRecord:
        """Approve a run waiting at the human-in-the-loop gate; it becomes eligible."""
        run = self._require_run(run_id)
        if run.status is not RunStatus.AWAITING_APPROVAL:
            raise ValueError(f"run {run_id} is not awaiting approval (status={run.status})")
        run.status = RunStatus.QUEUED
        run.next_run_at = self._now()
        self._decide_approval(run_id, ApprovalStatus.APPROVED)
        logger.info("run_approved", extra={"run": run_id, "agent": run.agent_id})
        return run

    def reject(self, run_id: str) -> RunRecord:
        """Reject a run waiting at the gate; it is cancelled and never executes."""
        run = self._require_run(run_id)
        if run.status is not RunStatus.AWAITING_APPROVAL:
            raise ValueError(f"run {run_id} is not awaiting approval (status={run.status})")
        run.status = RunStatus.CANCELLED
        run.finished_at = self._now()
        self._decide_approval(run_id, ApprovalStatus.REJECTED)
        logger.info("run_rejected", extra={"run": run_id, "agent": run.agent_id})
        return run

    # ------------------------------------------------------------- run loop
    def tick(self) -> int:
        """Admit and start every currently-eligible run; return the count started.

        Eligibility = queued, due, agent enabled, under per-agent and global
        concurrency, and within budget. Status is set to RUNNING synchronously so
        concurrency accounting is correct within a single tick.
        """
        now = self._now()
        started = 0
        candidates = sorted(
            (
                r
                for r in self.store.runs.values()
                if r.status is RunStatus.QUEUED and r.next_run_at <= now
            ),
            key=lambda r: r.created_at,
        )
        for run in candidates:
            if self.store.global_active_count() >= self.settings.global_max_concurrent_runs:
                break
            agent = self.store.get_agent(run.agent_id)
            if agent is None or not agent.enabled:
                continue
            if self.store.active_count(agent.id) >= agent.max_concurrent_runs:
                continue
            if not self.budget.can_spend(
                agent.id, agent.est_run_cost_cents, agent.monthly_budget_cents
            ):
                logger.warning(
                    "budget_blocked",
                    extra={
                        "run": run.id,
                        "agent": agent.id,
                        "spent": self.budget.spent_by(agent.id),
                    },
                )
                continue

            run.status = RunStatus.RUNNING
            run.attempts += 1
            run.started_at = now
            task = asyncio.ensure_future(self._process(run, agent))
            task.add_done_callback(lambda t, rid=run.id: self._inflight.pop(rid, None))
            self._inflight[run.id] = task
            started += 1
        return started

    async def idle(self) -> None:
        """Await all in-flight runs."""
        if self._inflight:
            await asyncio.gather(*self._inflight.values())

    async def run_until_quiet(self, *, max_cycles: int = 1000) -> None:
        """Tick and drain repeatedly until no run is queued or in flight.

        Honors retry backoff by skipping ahead — used by the demo; tests prefer the
        explicit tick/idle pair.
        """
        for _ in range(max_cycles):
            self.tick()
            await self.idle()
            pending = [r for r in self.store.runs.values() if r.status is RunStatus.QUEUED]
            if not pending and not self._inflight:
                return

    async def _process(self, run: RunRecord, agent: Agent) -> None:
        """Execute one run under its turn cap and persist the outcome."""
        try:
            outcome = await self.runtime.run(
                agent=agent, prompt=run.prompt, max_turns=agent.max_turns_per_run
            )
        except Exception as exc:  # noqa: BLE001 - never let a run crash the loop
            outcome = None
            error = f"runtime crashed: {type(exc).__name__}: {exc}"
        else:
            error = outcome.error or ""

        now = self._now()
        if outcome is not None:
            self.budget.record(agent.id, outcome.cost_cents)
            run.cost_cents += outcome.cost_cents
            run.turns_used = outcome.turns_used
            run.hit_turn_cap = outcome.hit_turn_cap

        if outcome is not None and outcome.ok:
            run.status = RunStatus.SUCCEEDED
            run.output = outcome.output
            run.finished_at = now
            logger.info(
                "run_succeeded",
                extra={
                    "run": run.id,
                    "agent": agent.id,
                    "turns": run.turns_used,
                    "cost_cents": round(run.cost_cents, 4),
                },
            )
            return

        run.error = error
        if run.attempts < run.max_attempts:
            delay = self.settings.retry_base_delay_seconds * (2 ** (run.attempts - 1))
            run.status = RunStatus.QUEUED
            run.next_run_at = now + delay
            logger.warning(
                "run_retry",
                extra={"run": run.id, "agent": agent.id, "attempt": run.attempts, "delay_s": delay},
            )
        else:
            run.status = RunStatus.FAILED
            run.finished_at = now
            logger.error(
                "run_failed",
                extra={"run": run.id, "agent": agent.id, "attempts": run.attempts},
            )

    # ------------------------------------------------------------- helpers
    def _require_run(self, run_id: str) -> RunRecord:
        run = self.store.get_run(run_id)
        if run is None:
            raise KeyError(f"unknown run: {run_id}")
        return run

    def _decide_approval(self, run_id: str, status: ApprovalStatus) -> None:
        approval = self.store.approval_for_run(run_id)
        if approval is not None:
            approval.status = status
            approval.decided_at = self._now()

    def pending_approvals(self) -> list[Approval]:
        """All approvals still awaiting a human decision."""
        return [a for a in self.store.approvals.values() if a.status is ApprovalStatus.PENDING]
