"""The STAR Bus (Rennes) integration."""

from __future__ import annotations

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import StarBusConfigEntry, StarBusCoordinator

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.DEVICE_TRACKER,
    Platform.IMAGE,
    Platform.SENSOR,
]


async def async_setup_entry(hass: HomeAssistant, entry: StarBusConfigEntry) -> bool:
    """Set up one followed stop."""
    coordinator = StarBusCoordinator(hass, entry)
    coordinator.register()
    entry.async_on_unload(coordinator.unregister)
    # Do not use async_config_entry_first_refresh: when the API is down at
    # start-up, the entities must still be created (as unavailable) and the
    # coordinator must retry by itself, without a setup retry loop in the log.
    await coordinator.async_refresh()
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: StarBusConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
