"""Pydantic models for agents, runs, routines, and approvals.

These are the engine's data contracts. Timestamps are epoch seconds (floats) so
they're trivial to compare and inject in tests; views convert to ISO on demand.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class RunStatus(StrEnum):
    """Lifecycle of a single agent run."""

    QUEUED = "queued"
    AWAITING_APPROVAL = "awaiting_approval"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ApprovalStatus(StrEnum):
    """State of a human-in-the-loop approval gate."""

    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class Agent(BaseModel):
    """A configured agent and its operational guardrails.

    The guardrails — concurrency, turn caps, budget, approval — are the whole point:
    they let you run an autonomous agent without it running away with your tokens or
    taking irreversible actions unsupervised.
    """

    id: str = Field(description="Stable agent identifier.")
    name: str = Field(description="Human-readable name.")
    model: str = Field(default="claude-opus-4-8", description="Claude model id to run on.")
    instructions: str = Field(default="", description="System prompt / role for the agent.")

    max_concurrent_runs: int = Field(
        default=1, ge=1, description="Max runs of THIS agent executing at once."
    )
    max_turns_per_run: int = Field(
        default=50, ge=1, description="Hard ceiling on agentic turns per run."
    )
    monthly_budget_cents: float | None = Field(
        default=None, description="Per-agent spend cap; None = no per-agent cap."
    )
    est_run_cost_cents: float = Field(
        default=5.0, ge=0, description="Pre-flight cost estimate used for budget admission."
    )
    requires_approval: bool = Field(
        default=False, description="If true, runs wait for human approval before executing."
    )
    enabled: bool = Field(default=True, description="Paused agents are never scheduled.")


class RunRecord(BaseModel):
    """A unit of work assigned to an agent, with full execution accounting."""

    id: str
    agent_id: str
    prompt: str
    status: RunStatus = RunStatus.QUEUED
    attempts: int = 0
    max_attempts: int = 3
    turns_used: int = 0
    cost_cents: float = 0.0
    hit_turn_cap: bool = False
    output: str | None = None
    error: str | None = None
    trigger: str = "manual"
    created_at: float = 0.0
    started_at: float | None = None
    finished_at: float | None = None
    next_run_at: float = 0.0


class Routine(BaseModel):
    """A cron-scheduled trigger that submits a run for an agent."""

    id: str
    agent_id: str
    name: str
    cron: str = Field(description="Standard 5-field cron expression.")
    prompt: str = Field(description="Prompt submitted on each firing.")
    timezone: str = Field(default="UTC", description="IANA timezone for schedule evaluation.")
    enabled: bool = True
    last_run_at: float | None = None


class Approval(BaseModel):
    """A human-in-the-loop gate attached to a run."""

    id: str
    run_id: str
    agent_id: str
    status: ApprovalStatus = ApprovalStatus.PENDING
    reason: str = ""
    created_at: float = 0.0
    decided_at: float | None = None
