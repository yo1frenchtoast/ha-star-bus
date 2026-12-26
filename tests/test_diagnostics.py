"""Tests of the diagnostics."""

from __future__ import annotations

from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)

from .conftest import PASSAGE_OK, PASSAGES_URL, POSITIONS_URL


async def test_diagnostics(hass, hass_client, aioclient_mock, config_entry) -> None:
    """Diagnostics hide the key and give the last HTTP status and data age."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "api_key": "secret"}
    )
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, status=500)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    diag = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)
    assert diag["entry"]["options"]["api_key"] == "**REDACTED**"
    assert "secret" not in str(diag)
    assert diag["api"]["last_http_status"] in (200, 500)
    assert diag["api"]["api_key_set"] is True
    assert diag["coordinator"]["data_age_s"] is not None
    assert diag["coordinator"]["last_position_error"] == "HTTP 500"
    assert diag["data"]["vehicle_id"] == "512"
    assert len(diag["data"]["departures"]) == 2
    assert diag["data"]["departures"][0]["delay_s"] == 91
    assert [a["title"] for a in diag["data"]["alerts"]] == ["Travaux", "Réveillon"]
    assert diag["coordinator"]["pictogram_bytes"] > 0
