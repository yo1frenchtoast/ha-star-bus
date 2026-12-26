"""Device tracker for the bus that comes next."""

from __future__ import annotations

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import StarBusConfigEntry, StarBusCoordinator
from .entity import StarBusEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: StarBusConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the tracker of one stop."""
    async_add_entities([StarBusTracker(entry.runtime_data)])


class StarBusTracker(StarBusEntity, TrackerEntity):
    """Position of the next bus. Unknown when no position is published."""

    _attr_source_type = SourceType.GPS

    def __init__(self, coordinator: StarBusCoordinator) -> None:
        """Set up the tracker."""
        super().__init__(coordinator, "bus", "device_tracker", "bus")

    @property
    def latitude(self) -> float | None:
        """Return the latitude."""
        data = self.coordinator.data
        return data.position.latitude if data and data.position else None

    @property
    def longitude(self) -> float | None:
        """Return the longitude."""
        data = self.coordinator.data
        return data.position.longitude if data and data.position else None

    @property
    def extra_state_attributes(self) -> dict[str, str | int | None]:
        """Give the bus status and its gap to the timetable."""
        data = self.coordinator.data
        position = data.position if data else None
        return {
            "status": position.status if position else None,
            "schedule_deviation_s": position.schedule_deviation if position else None,
        }

    @property
    def location_accuracy(self) -> float:
        """GPS accuracy is not published."""
        return 0
