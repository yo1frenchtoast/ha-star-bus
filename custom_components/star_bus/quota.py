"""Daily quota budget and quiet hours, shared by all followed stops.

The STAR API counts calls per day for the whole domain (anonymous) or per
account (API key). All entries of this integration share that quota, so the
state lives once in hass.data and every coordinator reads it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

if TYPE_CHECKING:
    from .coordinator import StarBusCoordinator

# Keep this part of the remaining calls unused, for the config flow and retries.
RESERVE_RATIO = 0.05
# Step used to count the active (not quiet) time until the reset.
_STEP = timedelta(minutes=5)


@dataclass
class QuietHours:
    """A daily window, in local time, when no call is made."""

    start: time
    end: time

    def contains(self, moment: datetime) -> bool:
        """Return True when the local time of moment is in the window."""
        t = dt_util.as_local(moment).time()
        if self.start == self.end:
            return False
        if self.start < self.end:
            return self.start <= t < self.end
        return t >= self.start or t < self.end

    def end_after(self, moment: datetime) -> datetime:
        """Return the first end of the window after moment (as UTC)."""
        local = dt_util.as_local(moment)
        day = local.date()
        end = datetime.combine(day, self.end, tzinfo=local.tzinfo)
        if end <= local:
            end = datetime.combine(day + timedelta(days=1), self.end, tzinfo=local.tzinfo)
        return dt_util.as_utc(end)


def active_seconds(start: datetime, end: datetime, quiet: QuietHours | None) -> float:
    """Seconds between start and end that are outside the quiet hours."""
    total = (end - start).total_seconds()
    if total <= 0:
        return 0.0
    if quiet is None:
        return total
    active = 0.0
    cursor = start
    while cursor < end:
        step_end = min(cursor + _STEP, end)
        if not quiet.contains(cursor):
            active += (step_end - cursor).total_seconds()
        cursor = step_end
    return active


def _parse_reset(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        number = int(value)
        if number > 10**11:  # milliseconds
            number //= 1000
        if number > 10**9:  # epoch seconds
            return dt_util.utc_from_timestamp(number)
        return dt_util.utcnow() + timedelta(seconds=number)  # seconds from now
    parsed = dt_util.parse_datetime(value)
    if parsed is not None and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.UTC)
    return parsed


def _next_utc_midnight(now: datetime) -> datetime:
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


@dataclass
class QuotaState:
    """What the API said about the quota in its last answer."""

    limit: int | None = None
    remaining: int | None = None
    reset: datetime | None = None
    updated: datetime | None = None
    # Set when the anonymous quota of the whole domain is used up (not ours).
    domain_blocked_until: datetime | None = None
    coordinators: set[StarBusCoordinator] = field(default_factory=set)

    def update_from_headers(self, headers: Mapping[str, str]) -> None:
        """Read the X-RateLimit headers. The tightest of domain and dataset wins."""
        best: tuple[int, int | None, datetime | None] | None = None
        for prefix in ("X-RateLimit-", "X-RateLimit-dataset-"):
            remaining = headers.get(f"{prefix}Remaining")
            if remaining is None:
                continue
            try:
                rem = int(remaining)
            except ValueError:
                continue
            try:
                lim: int | None = int(headers.get(f"{prefix}Limit", ""))
            except ValueError:
                lim = None
            reset = _parse_reset(headers.get(f"{prefix}Reset"))
            if best is None or rem < best[0]:
                best = (rem, lim, reset)
        if best is None:
            return
        self.remaining, self.limit, reset = best
        self.domain_blocked_until = None
        now = dt_util.utcnow()
        self.reset = reset if reset is not None and reset > now else _next_utc_midnight(now)
        self.updated = now

    def exhausted(self, reset: datetime | None) -> None:
        """The API answered 429."""
        now = dt_util.utcnow()
        self.remaining = 0
        self.reset = reset if reset is not None and reset > now else _next_utc_midnight(now)
        self.updated = now

    def domain_blocked(self, reset: datetime | None) -> None:
        """The API answered 429 for the domain-wide anonymous quota."""
        now = dt_util.utcnow()
        self.domain_blocked_until = (
            reset if reset is not None and reset > now else (_next_utc_midnight(now))
        )

    def calls_per_round(self) -> float:
        """Calls made when every followed stop refreshes once."""
        return sum(c.calls_per_refresh for c in self.coordinators) or 1.0

    def budget_interval(self, now: datetime, quiet: QuietHours | None) -> timedelta | None:
        """The interval that spreads the remaining calls until the reset.

        None when the API has not told us its quota yet.
        """
        if self.remaining is None or self.reset is None:
            return None
        reset = self.reset if self.reset > now else _next_utc_midnight(now)
        usable = self.remaining * (1 - RESERVE_RATIO)
        rounds = usable / self.calls_per_round()
        seconds = active_seconds(now, reset, quiet)
        if rounds < 1:
            return reset - now
        return timedelta(seconds=seconds / rounds)
