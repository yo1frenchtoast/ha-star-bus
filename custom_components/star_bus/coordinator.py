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

from .api import Passage, Position, StarApiClient, StarApiError, StarRateLimited
from .const import (
    CONF_API_KEY,
    CONF_DESTINATION,
    CONF_LINE,
    CONF_REALTIME_ONLY,
    CONF_SCAN_INTERVAL,
    CONF_STOP,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_BACKOFF,
    MAX_RATE_LIMIT_WAIT,
)

_LOGGER = logging.getLogger(__name__)

type StarBusConfigEntry = ConfigEntry[StarBusCoordinator]


@dataclass(slots=True)
class StarBusData:
    """What one refresh returns."""

    passage: Passage | None
    position: Position | None
    fetched_at: datetime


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
        api_key = options.get(CONF_API_KEY, entry.data.get(CONF_API_KEY))
        self.client = StarApiClient(async_get_clientsession(hass), api_key)
        self.consecutive_failures = 0
        self.last_success: datetime | None = None
        self.last_position_error: str | None = None
        self.rate_limit_reset: datetime | None = None

    async def _async_update_data(self) -> StarBusData:
        try:
            passage = await self.client.next_passage(
                self.line, self.stop, self.destination, self.realtime_only
            )
        except StarApiError as err:
            self._back_off(err)
            raise UpdateFailed(f"STAR API: {err}") from err

        position = None
        self.last_position_error = None
        if passage is not None and passage.bus_number:
            try:
                position = await self.client.vehicle_position(
                    self.line, self.destination, passage.bus_number
                )
            except StarApiError as err:
                # The departure is still good: keep it and leave the position empty.
                self.last_position_error = str(err)
                _LOGGER.debug("Position of bus %s not read: %s", passage.bus_number, err)

        self.consecutive_failures = 0
        self.rate_limit_reset = None
        self.update_interval = self.base_interval
        self.last_success = dt_util.utcnow()
        return StarBusData(passage=passage, position=position, fetched_at=self.last_success)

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
