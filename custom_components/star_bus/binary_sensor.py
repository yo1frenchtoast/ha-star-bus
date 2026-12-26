"""Traffic alert binary sensor for STAR Bus."""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import ALERTS_MAX_AGE
from .coordinator import StarBusConfigEntry, StarBusCoordinator
from .entity import StarBusEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StarBusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the traffic alert sensor of one stop."""
    async_add_entities([StarDisruptionSensor(entry.runtime_data)])


class StarDisruptionSensor(StarBusEntity, BinarySensorEntity):
    """On when a traffic alert applies to the line now."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: StarBusCoordinator) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, "disruption", "binary_sensor", "perturbation")

    @property
    def available(self) -> bool:
        """Available while the alert list is recent, even if the last refresh failed."""
        fetched = self.coordinator.alerts_fetched_at
        return fetched is not None and dt_util.utcnow() - fetched <= ALERTS_MAX_AGE

    @property
    def is_on(self) -> bool | None:
        """Return True when an alert applies now."""
        alerts = self.coordinator.alerts
        if alerts is None:
            return None
        now = dt_util.utcnow()
        return any(a.active_at(now) for a in alerts)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """List the current and the announced alerts."""
        now = dt_util.utcnow()
        current, announced = [], []
        for alert in self.coordinator.alerts or []:
            item = {
                "title": alert.title,
                "level": alert.level,
                "start": alert.start.isoformat() if alert.start else None,
                "end": alert.end.isoformat() if alert.end else None,
                "description": alert.description,
            }
            if alert.active_at(now):
                current.append(item)
            elif alert.start is not None and alert.start > now:
                announced.append(item)
        return {
            "line": self.coordinator.line,
            "current": current,
            "announced": announced,
            "url": "https://www.star.fr/se-deplacer/info-trafic",
        }
