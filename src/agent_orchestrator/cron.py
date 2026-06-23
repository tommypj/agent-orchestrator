"""A small, correct 5-field cron parser and matcher.

Supports the standard fields ``minute hour day-of-month month day-of-week`` with
``*``, single values, ``a-b`` ranges, ``*/n`` and ``a-b/n`` steps, and comma lists.
Day-of-week is 0-6 with 0 = Sunday (7 also accepted as Sunday).

It implements the POSIX day-of-month / day-of-week rule: when *both* fields are
restricted (neither is ``*``), a timestamp matches if *either* matches; when one is
``*``, both must match. This is the subtle bit most hand-rolled cron parsers get wrong.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

_FIELD_BOUNDS = [
    (0, 59),  # minute
    (0, 23),  # hour
    (1, 31),  # day of month
    (1, 12),  # month
    (0, 7),  # day of week (0 and 7 both Sunday)
]


class CronError(ValueError):
    """Raised when a cron expression cannot be parsed."""


def _parse_field(spec: str, lo: int, hi: int) -> frozenset[int]:
    """Expand one cron field into the explicit set of values it matches."""
    values: set[int] = set()
    for part in spec.split(","):
        step = 1
        body = part
        if "/" in part:
            body, _, step_s = part.partition("/")
            if not step_s.isdigit() or int(step_s) < 1:
                raise CronError(f"invalid step in {part!r}")
            step = int(step_s)
        if body == "*":
            start, end = lo, hi
        elif "-" in body:
            a, _, b = body.partition("-")
            if not (a.isdigit() and b.isdigit()):
                raise CronError(f"invalid range in {part!r}")
            start, end = int(a), int(b)
        elif body.isdigit():
            start = end = int(body)
        else:
            raise CronError(f"invalid field component {part!r}")
        if start < lo or end > hi or start > end:
            raise CronError(f"value out of bounds in {part!r} (allowed {lo}-{hi})")
        values.update(range(start, end + 1, step))
    return frozenset(values)


@dataclass(frozen=True, slots=True)
class CronExpression:
    """A parsed cron expression."""

    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]
    dom_restricted: bool
    dow_restricted: bool

    @classmethod
    def parse(cls, expression: str) -> CronExpression:
        """Parse a 5-field cron expression, or raise :class:`CronError`."""
        fields = expression.split()
        if len(fields) != 5:
            raise CronError(
                f"expected 5 fields (min hour dom month dow), got {len(fields)}: {expression!r}"
            )
        sets = [
            _parse_field(field, lo, hi)
            for field, (lo, hi) in zip(fields, _FIELD_BOUNDS, strict=True)
        ]
        # Normalize day-of-week: 7 -> 0 (Sunday).
        dow = frozenset(0 if d == 7 else d for d in sets[4])
        return cls(
            minutes=sets[0],
            hours=sets[1],
            days_of_month=sets[2],
            months=sets[3],
            days_of_week=dow,
            dom_restricted=fields[2] != "*",
            dow_restricted=fields[4] != "*",
        )

    def matches(self, when: datetime) -> bool:
        """Return True if ``when`` (to the minute) satisfies the expression."""
        if when.minute not in self.minutes:
            return False
        if when.hour not in self.hours:
            return False
        if when.month not in self.months:
            return False
        # Python weekday(): Monday=0..Sunday=6 -> convert to cron Sunday=0.
        cron_dow = (when.weekday() + 1) % 7
        dom_ok = when.day in self.days_of_month
        dow_ok = cron_dow in self.days_of_week
        if self.dom_restricted and self.dow_restricted:
            return dom_ok or dow_ok
        return dom_ok and dow_ok

    def next_after(self, when: datetime, *, horizon_days: int = 366) -> datetime | None:
        """Return the next minute strictly after ``when`` that matches, or None.

        Searches minute-by-minute up to ``horizon_days`` ahead — simple and correct
        for the cron grammar we support (no pathological infinite loops).
        """
        cursor = when.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = when + timedelta(days=horizon_days)
        while cursor <= limit:
            if self.matches(cursor):
                return cursor
            cursor += timedelta(minutes=1)
        return None
