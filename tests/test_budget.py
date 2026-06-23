"""Tests for the budget guard."""

from __future__ import annotations

from agent_orchestrator.budget import BudgetGuard


def test_no_caps_admits_everything():
    g = BudgetGuard(global_cap_cents=None)
    assert g.can_spend("a", 1_000_000, agent_cap_cents=None)


def test_global_cap_blocks_when_exceeded():
    g = BudgetGuard(global_cap_cents=10.0)
    assert g.can_spend("a", 6.0, None)
    g.record("a", 6.0)
    assert g.can_spend("a", 4.0, None)  # 6 + 4 == 10, allowed
    assert not g.can_spend("a", 4.01, None)  # would exceed


def test_per_agent_cap_is_independent():
    g = BudgetGuard(global_cap_cents=None)
    assert g.can_spend("a", 0.5, agent_cap_cents=1.0)
    g.record("a", 0.8)
    assert g.can_spend("a", 0.2, agent_cap_cents=1.0)
    assert not g.can_spend("a", 0.3, agent_cap_cents=1.0)
    # A different agent is unaffected.
    assert g.can_spend("b", 0.9, agent_cap_cents=1.0)


def test_tracks_totals():
    g = BudgetGuard()
    g.record("a", 3.0)
    g.record("b", 2.0)
    g.record("a", 1.0)
    assert g.spent_by("a") == 4.0
    assert g.total_spent == 6.0
