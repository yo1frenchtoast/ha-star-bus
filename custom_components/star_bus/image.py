"""Line pictogram for STAR Bus.

The pictogram file is under the API quota like the rest of the API: a browser
cannot load it without the key. The integration reads it once with the key,
keeps it in memory and serves it as an image entity.
"""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.image import ImageEntity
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
    """Add the pictogram of the line."""
    coordinator = entry.runtime_data
    await coordinator.async_get_pictogram()
    async_add_entities([StarPictogram(hass, coordinator)])


class StarPictogram(StarBusEntity, ImageEntity):
    """The official pictogram of the line (PNG)."""

    _attr_content_type = "image/png"

    def __init__(self, hass: HomeAssistant, coordinator: StarBusCoordinator) -> None:
        """Set up the image."""
        StarBusEntity.__init__(self, coordinator, "pictogram", "image", "pictogramme")
        ImageEntity.__init__(self, hass)

    @property
    def available(self) -> bool:
        """Available once the image is read, whatever the API does next."""
        return self.coordinator.pictogram is not None

    @property
    def image_last_updated(self) -> datetime | None:
        """Time the image was read."""
        return self.coordinator.pictogram_fetched_at

    async def async_image(self) -> bytes | None:
        """Return the PNG bytes."""
        return await self.coordinator.async_get_pictogram()
