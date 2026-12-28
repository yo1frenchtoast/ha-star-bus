"""Tests of the config and options flows."""

from __future__ import annotations

from freezegun.api import FrozenDateTimeFactory
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.star_bus.const import DOMAIN

from .conftest import EMPTY, EXPORT_URL, PASSAGES_URL


@pytest.fixture(autouse=True)
async def daytime(hass, freezer: FrozenDateTimeFactory) -> None:
    """Stay out of the night pause, which these flows turn on."""
    await hass.config.async_set_time_zone("Europe/Paris")
    freezer.move_to("2026-12-21T12:00:00+00:00")


async def _start(hass, api_key: str = ""):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["step_id"] == "user"
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"api_key": api_key} if api_key else {}
    )


async def test_full_flow(hass, aioclient_mock) -> None:
    """Line, stop and direction come from the API lists."""
    aioclient_mock.get(
        EXPORT_URL + "?group_by=nomcourtligne",
        json=[{"nomcourtligne": "C10"}, {"nomcourtligne": "C2"}, {"nomcourtligne": "C1"}],
    )
    aioclient_mock.get(EXPORT_URL + "?group_by=nomarret", json=[{"nomarret": "Domaine"}])
    aioclient_mock.get(
        EXPORT_URL + "?group_by=destination",
        json=[{"destination": "Saint-Grégoire"}, {"destination": "Chantepie"}],
    )
    aioclient_mock.get(PASSAGES_URL, json=EMPTY)

    result = await _start(hass, api_key="  k3y ")
    assert result["step_id"] == "line"
    options = result["data_schema"].schema["line"].config["options"]
    assert options == ["C1", "C2", "C10"]

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"line": "C1"})
    assert result["step_id"] == "stop"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"stop": "Domaine"})
    assert result["step_id"] == "destination"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"destination": "Saint-Grégoire"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "C1 Domaine → Saint-Grégoire"
    assert result["data"] == {"line": "C1", "stop": "Domaine", "destination": "Saint-Grégoire"}
    assert result["options"]["api_key"] == "k3y"
    assert result["options"]["quiet_hours"] is True
    await hass.async_block_till_done()

    # The same stop and direction cannot be added twice.
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"line": "C1"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"stop": "Domaine"})
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"destination": "Saint-Grégoire"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_flow_when_api_is_down(hass, aioclient_mock) -> None:
    """When the lists cannot be read, the user can still type the values."""
    aioclient_mock.get(EXPORT_URL, status=429, json={"error": "quota", "reset_time": None})
    aioclient_mock.get(PASSAGES_URL, status=429, json={"error": "quota"})

    result = await _start(hass)
    assert result["step_id"] == "line"
    assert result["errors"] == {"base": "rate_limited"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"line": "C2"})
    assert result["errors"] == {"base": "rate_limited"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"stop": "Monsieur Vincent"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"destination": "Cesson-Viasilva"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.state is config_entries.ConfigEntryState.LOADED
    assert (
        hass.states.get("sensor.star_c2_monsieur_vincent_cesson_viasilva_prochain_passage").state
        == "unavailable"
    )


async def test_options_flow(hass, aioclient_mock, config_entry) -> None:
    """Options change the interval and reload the entry."""
    aioclient_mock.get(PASSAGES_URL, json=EMPTY)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            "scan_interval": 120,
            "realtime_only": False,
            "quiet_hours": True,
            "quiet_start": "00:30:00",
            "quiet_end": "05:15:00",
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert config_entry.options == {
        "scan_interval": 120,
        "realtime_only": False,
        "quiet_hours": True,
        "quiet_start": "00:30:00",
        "quiet_end": "05:15:00",
    }
    assert config_entry.runtime_data.update_interval.total_seconds() == 120
    assert config_entry.runtime_data.realtime_only is False
