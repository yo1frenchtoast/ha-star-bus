"""Data update coordinator for STAR Bus."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import Alert, Passage, Position, StarApiClient, StarApiError, StarRateLimited
from .const import (
    ALERTS_INTERVAL,
    CONF_API_KEY,
    CONF_DESTINATION,
    CONF_LINE,
    CONF_QUIET_END,
    CONF_QUIET_HOURS,
    CONF_QUIET_START,
    CONF_REALTIME_ONLY,
    CONF_SCAN_INTERVAL,
    CONF_STOP,
    DEFAULT_QUIET_END,
    DEFAULT_QUIET_START,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_BACKOFF,
    MAX_RATE_LIMIT_WAIT,
    PICTOGRAM_RETRY,
)
from .quota import QuietHours, QuotaState

_LOGGER = logging.getLogger(__name__)

type StarBusConfigEntry = ConfigEntry[StarBusCoordinator]

# Weight of the last refresh in the average number of calls per refresh.
_CALLS_SMOOTHING = 0.2


@dataclass(slots=True)
class StarBusData:
    """What one refresh returns."""

    passages: list[Passage]
    position: Position | None
    fetched_at: datetime
    alerts: list[Alert] | None = None
    alerts_fetched_at: datetime | None = None

    @property
    def passage(self) -> Passage | None:
        """The next departure."""
        return self.passages[0] if self.passages else None


def get_quota(hass: HomeAssistant, api_key: str | None) -> QuotaState:
    """Return the quota shared by all entries that use the same API key (or none)."""
    quotas: dict[str | None, QuotaState] = hass.data.setdefault(DOMAIN, {})
    return quotas.setdefault(api_key, QuotaState())


def _parse_time(value: str):
    parsed = dt_util.parse_time(value)
    if parsed is None:
        raise ValueError(f"Bad time: {value!r}")
    return parsed


class StarBusCoordinator(DataUpdateCoordinator[StarBusData]):
    """Fetch the next departure, then the bus position when a bus is known."""

    config_entry: StarBusConfigEntry

    def __init__(self, hass: HomeAssistant, entry: StarBusConfigEntry) -> None:
        """Set up the coordinator."""
        options = entry.options
        self.base_interval = timedelta(
            seconds=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.title}",
            update_interval=self.base_interval,
        )
        self.line: str = entry.data[CONF_LINE]
        self.stop: str = entry.data[CONF_STOP]
        self.destination: str = entry.data[CONF_DESTINATION]
        self.realtime_only: bool = options.get(CONF_REALTIME_ONLY, True)
        self.quiet: QuietHours | None = None
        if options.get(CONF_QUIET_HOURS, True):
            self.quiet = QuietHours(
                _parse_time(options.get(CONF_QUIET_START, DEFAULT_QUIET_START)),
                _parse_time(options.get(CONF_QUIET_END, DEFAULT_QUIET_END)),
            )
        api_key = options.get(CONF_API_KEY, entry.data.get(CONF_API_KEY)) or None
        self.quota = get_quota(hass, api_key)
        session = async_get_clientsession(hass)
        self.client = StarApiClient(session, api_key, self.quota)
        # Alerts and pictogram use their own client: same key and quota, but their
        # answers must not replace the status of the departure call in diagnostics.
        self.side_client = StarApiClient(session, api_key, self.quota)
        # Start pessimistic: one passage call and one position call.
        self.calls_per_refresh = 2.0
        self.consecutive_failures = 0
        self.last_success: datetime | None = None
        self.last_position_error: str | None = None
        self.rate_limit_reset: datetime | None = None
        self.sleeping_until: datetime | None = None
        self.alerts: list[Alert] | None = None
        self.alerts_fetched_at: datetime | None = None
        self.last_alerts_error: str | None = None
        self._alerts_tried_at: datetime | None = None
        self.pictogram: bytes | None = None
        self.pictogram_fetched_at: datetime | None = None
        self._pictogram_tried_at: datetime | None = None

    def register(self) -> None:
        """Count this stop in the shared quota budget."""
        self.quota.coordinators.add(self)

    def unregister(self) -> None:
        """Stop counting this stop in the shared quota budget."""
        self.quota.coordinators.discard(self)

    async def _async_update_data(self) -> StarBusData:
        now = dt_util.utcnow()
        if self.quiet is not None and self.quiet.contains(now):
            # No service at night: make no call, show no departure, wake up at the end.
            self.sleeping_until = self.quiet.end_after(now)
            self.update_interval = max(self.sleeping_until - now, timedelta(seconds=1))
            self.consecutive_failures = 0
            return self._data([], None, now)
        self.sleeping_until = None

        try:
            passages = await self.client.next_passages(
                self.line, self.stop, self.destination, self.realtime_only
            )
        except StarApiError as err:
            self._back_off(err)
            raise UpdateFailed(f"STAR API: {err}") from err

        calls = 1
        passage = passages[0] if passages else None
        position = None
        self.last_position_error = None
        if passage is not None and passage.bus_number:
            calls += 1
            try:
                position = await self.client.vehicle_position(
                    self.line, self.destination, passage.bus_number
                )
            except StarApiError as err:
                # The departure is still good: keep it and leave the position empty.
                self.last_position_error = str(err)
                _LOGGER.debug("Position of bus %s not read: %s", passage.bus_number, err)

        if self._alerts_tried_at is None or now - self._alerts_tried_at >= ALERTS_INTERVAL:
            calls += 1
            await self._refresh_alerts(now)

        if self.pictogram is None and self._pictogram_tried_at is not None:
            # Setup could not read it: try again, at most once an hour.
            await self.async_get_pictogram()

        self.calls_per_refresh += _CALLS_SMOOTHING * (calls - self.calls_per_refresh)
        self.consecutive_failures = 0
        self.rate_limit_reset = None
        self.update_interval = self._normal_interval(now)
        self.last_success = dt_util.utcnow()
        return self._data(passages, position, self.last_success)

    def _data(
        self, passages: list[Passage], position: Position | None, now: datetime
    ) -> StarBusData:
        return StarBusData(
            passages=passages,
            position=position,
            fetched_at=now,
            alerts=self.alerts,
            alerts_fetched_at=self.alerts_fetched_at,
        )

    async def _refresh_alerts(self, now: datetime) -> None:
        """Read the alerts of the line. A failure keeps the last list."""
        self._alerts_tried_at = now
        try:
            self.alerts = await self.side_client.line_alerts(self.line)
        except StarApiError as err:
            self.last_alerts_error = str(err)
            _LOGGER.debug("Alerts of line %s not read: %s", self.line, err)
            return
        self.last_alerts_error = None
        self.alerts_fetched_at = now

    async def async_get_pictogram(self) -> bytes | None:
        """Return the line pictogram. It is read once, then kept in memory."""
        if self.pictogram is not None:
            return self.pictogram
        now = dt_util.utcnow()
        if self._pictogram_tried_at and now - self._pictogram_tried_at < PICTOGRAM_RETRY:
            return None
        self._pictogram_tried_at = now
        try:
            self.pictogram = await self.side_client.line_pictogram(self.line)
        except StarApiError as err:
            _LOGGER.debug("Pictogram of line %s not read: %s", self.line, err)
            return None
        if self.pictogram is not None:
            self.pictogram_fetched_at = now
        return self.pictogram

    def _normal_interval(self, now: datetime) -> timedelta:
        """The configured interval, made longer when the daily quota needs it."""
        budget = self.quota.budget_interval(now, self.quiet)
        if budget is None or budget <= self.base_interval:
            return self.base_interval
        _LOGGER.debug(
            "%s: %s calls left, interval stretched to %s", self.name, self.quota.remaining, budget
        )
        return min(budget, MAX_RATE_LIMIT_WAIT)

    def _back_off(self, err: StarApiError) -> None:
        """Wait longer after each failure, and until the reset after a 429."""
        self.consecutive_failures += 1
        wait = min(
            self.base_interval * (2 ** min(self.consecutive_failures, 10)),
            max(MAX_BACKOFF, self.base_interval),
        )
        self.rate_limit_reset = None
        if isinstance(err, StarRateLimited) and err.reset_time is not None:
            until_reset = err.reset_time - dt_util.utcnow() + timedelta(seconds=30)
            if until_reset > wait:
                wait = min(until_reset, MAX_RATE_LIMIT_WAIT)
                self.rate_limit_reset = err.reset_time
        self.update_interval = wait
        _LOGGER.debug(
            "%s: failure %d (%s), next try in %s",
            self.name,
            self.consecutive_failures,
            err,
            wait,
        )
