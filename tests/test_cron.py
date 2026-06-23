"""Tests for the cron parser, matcher, and next-fire computation."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from agent_orchestrator.cron import CronError, CronExpression


def dt(y=2026, mo=6, d=22, h=9, mi=0) -> datetime:
    return datetime(y, mo, d, h, mi, tzinfo=UTC)


def test_every_minute_matches_anything():
    expr = CronExpression.parse("* * * * *")
    assert expr.matches(dt(mi=37))


def test_specific_minute_hour():
    expr = CronExpression.parse("30 14 * * *")
    assert expr.matches(dt(h=14, mi=30))
    assert not expr.matches(dt(h=14, mi=31))
    assert not expr.matches(dt(h=13, mi=30))


def test_step_and_range_and_list():
    expr = CronExpression.parse("0,15,30,45 9-17/4 * * *")
    assert expr.matches(dt(h=9, mi=15))
    assert expr.matches(dt(h=13, mi=45))  # 9 + 4
    assert not expr.matches(dt(h=10, mi=15))  # 10 not in 9,13,17


def test_monday_9am():
    expr = CronExpression.parse("0 9 * * 1")
    assert expr.matches(datetime(2026, 6, 22, 9, 0, tzinfo=UTC))  # 2026-06-22 is Monday
    assert not expr.matches(datetime(2026, 6, 23, 9, 0, tzinfo=UTC))  # Tuesday


def test_sunday_zero_or_seven():
    sunday = datetime(2026, 6, 21, 12, 0, tzinfo=UTC)  # Sunday
    assert CronExpression.parse("0 12 * * 0").matches(sunday)
    assert CronExpression.parse("0 12 * * 7").matches(sunday)


def test_dom_or_dow_when_both_restricted():
    # POSIX rule: both restricted -> match if EITHER matches.
    expr = CronExpression.parse("0 0 13 * 5")  # the 13th OR any Friday
    assert expr.matches(datetime(2026, 11, 13, 0, 0, tzinfo=UTC))  # 13th (a Friday too)
    assert expr.matches(datetime(2026, 6, 26, 0, 0, tzinfo=UTC))  # a Friday, not the 13th
    assert expr.matches(datetime(2026, 8, 13, 0, 0, tzinfo=UTC))  # the 13th, not a Friday
    assert not expr.matches(datetime(2026, 6, 25, 0, 0, tzinfo=UTC))  # neither


def test_next_after():
    expr = CronExpression.parse("0 9 * * 1")  # Mondays 09:00
    after = datetime(2026, 6, 22, 9, 0, tzinfo=UTC)  # a Monday 09:00
    nxt = expr.next_after(after)
    assert nxt == datetime(2026, 6, 29, 9, 0, tzinfo=UTC)  # following Monday


@pytest.mark.parametrize("bad", ["* * * *", "60 * * * *", "* 24 * * *", "a b c d e", "*/0 * * * *"])
def test_invalid_expressions(bad):
    with pytest.raises(CronError):
        CronExpression.parse(bad)
