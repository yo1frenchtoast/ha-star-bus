"""Base entity for STAR Bus."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import DOMAIN
from .coordinator import StarBusCoordinator


class StarBusEntity(CoordinatorEntity[StarBusCoordinator]):
    """An entity of one followed stop."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: StarBusCoordinator, key: str, domain: str, object_suffix: str
    ) -> None:
        """Set the unique ID, the device and a predictable entity ID."""
        super().__init__(coordinator)
        entry = coordinator.config_entry
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_translation_key = key
        base = slugify(f"star {coordinator.line} {coordinator.stop} {coordinator.destination}")
        # Used only the first time the entity is registered; renames are kept.
        self.entity_id = f"{domain}.{base}_{object_suffix}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
            name=f"STAR {coordinator.line} {coordinator.stop} → {coordinator.destination}",
            manufacturer="STAR (Rennes Métropole)",
            model=f"Ligne {coordinator.line}",
            entry_type=DeviceEntryType.SERVICE,
            configuration_url="https://data.explore.star.fr/",
        )
