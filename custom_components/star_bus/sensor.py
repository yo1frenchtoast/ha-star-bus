"""Sensors for STAR Bus."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import StarBusConfigEntry, StarBusCoordinator, StarBusData
from .entity import StarBusEntity

PARALLEL_UPDATES = 0


def _departure(data: StarBusData) -> datetime | None:
    return data.passage.departure if data.passage else None


def _nth_departure(index: int) -> Callable[[StarBusData], datetime | None]:
    def value(data: StarBusData) -> datetime | None:
        return data.passages[index].departure if len(data.passages) > index else None

    return value


def _wait_minutes(data: StarBusData) -> int | None:
    if data.passage is None:
        return None
    seconds = (data.passage.departure - dt_util.utcnow()).total_seconds()
    return max(0, int(seconds // 60))


def _delay(data: StarBusData) -> int | None:
    return data.passage.delay if data.passage else None


def _departure_hhmm(data: StarBusData) -> str | None:
    if data.passage is None:
        return None
    return dt_util.as_local(data.passage.departure).strftime("%H:%M")


def _bus_number(data: StarBusData) -> str | None:
    return data.passage.bus_number if data.passage else None


def _schedule_deviation(data: StarBusData) -> int | None:
    return data.position.schedule_deviation if data.position else None


@dataclass(frozen=True, kw_only=True)
class StarSensorDescription(SensorEntityDescription):
    """Describe a STAR Bus sensor."""

    object_suffix: str
    value_fn: Callable[[StarBusData], Any]


SENSORS: tuple[StarSensorDescription, ...] = (
    StarSensorDescription(
        key="next_departure",
        object_suffix="prochain_passage",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_departure,
    ),
    StarSensorDescription(
        key="wait_minutes",
        object_suffix="attente",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value_fn=_wait_minutes,
    ),
    StarSensorDescription(
        key="second_departure",
        object_suffix="passage_2",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_nth_departure(1),
    ),
    StarSensorDescription(
        key="third_departure",
        object_suffix="passage_3",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_nth_departure(2),
    ),
    StarSensorDescription(
        # Delay at the followed stop: expected minus timetabled departure.
        key="delay",
        object_suffix="retard",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_delay,
    ),
    StarSensorDescription(
        key="next_departure_time",
        object_suffix="heure_passage",
        value_fn=_departure_hhmm,
    ),
    StarSensorDescription(
        # An internal vehicle ID (it can be negative), not the fleet number.
        key="bus_number",
        object_suffix="numero_bus",
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_bus_number,
    ),
    StarSensorDescription(
        key="schedule_deviation",
        object_suffix="ecart_horaire",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_schedule_deviation,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StarBusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of one stop."""
    coordinator = entry.runtime_data
    entities: list[SensorEntity] = [StarBusSensor(coordinator, d) for d in SENSORS]
    entities.append(StarLastUpdateSensor(coordinator))
    async_add_entities(entities)


class StarBusSensor(StarBusEntity, SensorEntity):
    """A value read from the next departure."""

    entity_description: StarSensorDescription

    def __init__(self, coordinator: StarBusCoordinator, description: StarSensorDescription) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, description.key, "sensor", description.object_suffix)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the value, or None when there is no departure."""
        if self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(self.coordinator.data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Give the context of the departure on the main sensor."""
        if self.entity_description.key != "next_departure":
            return None
        data = self.coordinator.data
        passage = data.passage if data else None
        return {
            "line": self.coordinator.line,
            "stop": self.coordinator.stop,
            "destination": self.coordinator.destination,
            "vehicle_id": passage.bus_number if passage else None,
            "precision": passage.precision if passage else None,
            "scheduled": passage.scheduled.isoformat() if passage and passage.scheduled else None,
            "delay_s": passage.delay if passage else None,
            "upcoming": [dt_util.as_local(p.departure).strftime("%H:%M") for p in data.passages]
            if data
            else [],
        }


class StarLastUpdateSensor(StarBusEntity, SensorEntity):
    """Time of the last good answer. It stays available during an API outage."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: StarBusCoordinator) -> None:
        """Set up the sensor."""
        super().__init__(coordinator, "last_update", "sensor", "derniere_mise_a_jour")

    @property
    def available(self) -> bool:
        """Always available: it shows how old the data is."""
        return True

    @property
    def native_value(self) -> datetime | None:
        """Return the time of the last good answer."""
        return self.coordinator.last_success

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Give the state of the API link."""
        c = self.coordinator
        return {
            "last_http_status": c.client.last_status,
            "last_error": c.client.last_error,
            "consecutive_failures": c.consecutive_failures,
            "next_try_in_s": int(c.update_interval.total_seconds()) if c.update_interval else None,
            "rate_limit_reset": c.rate_limit_reset.isoformat() if c.rate_limit_reset else None,
            "quota_limit": c.quota.limit,
            "quota_remaining": c.quota.remaining,
            "quota_reset": c.quota.reset.isoformat() if c.quota.reset else None,
            "sleeping_until": c.sleeping_until.isoformat() if c.sleeping_until else None,
            "domain_quota_blocked_until": (
                c.quota.domain_blocked_until.isoformat() if c.quota.domain_blocked_until else None
            ),
        }
