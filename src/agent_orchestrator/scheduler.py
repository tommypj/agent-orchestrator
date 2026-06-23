"""Cron scheduler: fires routines that are due and submits their runs.

The scheduler is the autonomy layer — it converts a cron expression into work without
anyone in the loop. It's driven by :meth:`tick`, which you call once per minute (or
faster; it won't double-fire within the same minute), so it's deterministic to test:
pass an explicit ``now`` and assert what fired.
"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from .cron import CronExpression
from .logging_config import get_logger
from .orchestrator import Orchestrator

logger = get_logger()


class Scheduler:
    """Evaluates routines against the clock and submits due runs."""

    def __init__(self, orchestrator: Orchestrator) -> None:
        self._orch = orchestrator
        self._store = orchestrator.store

    def tick(self, now: datetime) -> list[str]:
        """Fire every routine due at ``now`` (an aware datetime). Return run ids fired.

        A routine fires at most once per matching minute: ``last_run_at`` records the
        minute it last fired, so repeated ticks within the same minute are no-ops.
        """
        fired: list[str] = []
        for routine in self._store.routines.values():
            if not routine.enabled:
                continue
            agent = self._store.get_agent(routine.agent_id)
            if agent is None or not agent.enabled:
                continue

            local = now.astimezone(ZoneInfo(routine.timezone))
            try:
                expr = CronExpression.parse(routine.cron)
            except ValueError:
                logger.error(
                    "routine_bad_cron", extra={"routine": routine.id, "cron": routine.cron}
                )
                continue
            if not expr.matches(local):
                continue

            minute_ts = local.replace(second=0, microsecond=0).timestamp()
            if routine.last_run_at is not None and routine.last_run_at >= minute_ts:
                continue  # already fired this minute

            run = self._orch.submit(
                routine.agent_id, routine.prompt, trigger=f"routine:{routine.id}"
            )
            routine.last_run_at = minute_ts
            fired.append(run.id)
            logger.info("routine_fired", extra={"routine": routine.id, "run": run.id})
        return fired

    def next_fire(self, routine_id: str, after: datetime) -> datetime | None:
        """Return the next time a routine will fire after ``after`` (its local tz)."""
        routine = self._store.routines.get(routine_id)
        if routine is None:
            return None
        expr = CronExpression.parse(routine.cron)
        local_after = after.astimezone(ZoneInfo(routine.timezone))
        return expr.next_after(local_after)
