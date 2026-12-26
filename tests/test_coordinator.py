"""Tests of the data path: API answers and failures."""

from __future__ import annotations

from datetime import timedelta
import logging
import ssl
from unittest.mock import Mock

import aiohttp
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from .conftest import (
    DEVIATION,
    EMPTY,
    LAST,
    NUMBER,
    PASSAGE_OK,
    PASSAGES_URL,
    POSITION_OK,
    POSITIONS_URL,
    RATE_LIMITED,
    SENSOR,
    TIME,
    TRACKER,
    calls_to,
    mock_slow_datasets,
    realtime_calls,
)


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    if entry.entry_id not in {e.entry_id for e in hass.config_entries.async_entries()}:
        entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_nominal(hass, aioclient_mock: AiohttpClientMocker, config_entry) -> None:
    """One passage call, then one position call with the bus number."""
    await hass.config.async_set_time_zone("Europe/Paris")
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    await _setup(hass, config_entry)

    assert hass.states.get(SENSOR).state == "2026-12-21T17:36:31+00:00"
    assert hass.states.get(TIME).state == "18:36"
    assert hass.states.get(NUMBER).state == "512"
    tracker = hass.states.get(TRACKER)
    assert tracker.attributes["latitude"] == 48.1234
    assert tracker.attributes["longitude"] == -1.6712
    assert hass.states.get(LAST).state != STATE_UNKNOWN
    assert hass.states.get(DEVIATION).state == "213"
    assert hass.states.get(DEVIATION).attributes["unit_of_measurement"] == "s"
    assert hass.states.get(SENSOR).attributes["vehicle_id"] == "512"

    # The vehicle ID is a diagnostic entity: it is an internal ID, not the fleet number.
    from homeassistant.const import EntityCategory
    from homeassistant.helpers import entity_registry as er

    assert er.async_get(hass).async_get(NUMBER).entity_category is EntityCategory.DIAGNOSTIC

    assert realtime_calls(aioclient_mock) == 2
    passage_url = aioclient_mock.mock_calls[0][1]
    assert passage_url.query["limit"] == "3"
    refines = passage_url.query.getall("refine")
    assert 'nomcourtligne:"C1"' in refines
    assert 'nomarret:"Domaine"' in refines
    assert 'destination:"Saint-Grégoire"' in refines
    assert 'precision:"Temps réel"' in refines
    # Quotes, accents and spaces are percent-encoded on the wire.
    assert "%22Saint-Gr%C3%A9goire%22" in str(passage_url)
    position_url = aioclient_mock.mock_calls[1][1]
    assert 'numerobus:"512"' in position_url.query.getall("refine")


async def test_empty_results(hass, aioclient_mock, config_entry) -> None:
    """No real-time departure is normal: unknown, not unavailable, no position call."""
    aioclient_mock.get(PASSAGES_URL, json=EMPTY)
    await _setup(hass, config_entry)

    assert hass.states.get(SENSOR).state == STATE_UNKNOWN
    assert hass.states.get(NUMBER).state == STATE_UNKNOWN
    assert hass.states.get(TRACKER).state == STATE_UNKNOWN
    assert realtime_calls(aioclient_mock) == 1
    assert calls_to(aioclient_mock, POSITIONS_URL) == 0
    assert config_entry.runtime_data.consecutive_failures == 0


@pytest.mark.parametrize(
    "mock_kwargs",
    [
        pytest.param({"status": 503, "text": "<html>Service Unavailable</html>"}, id="5xx"),
        pytest.param({"exc": TimeoutError()}, id="timeout"),
        pytest.param(
            {
                "exc": aiohttp.ClientConnectorSSLError(
                    Mock(host="data.explore.star.fr", port=443, ssl=True),
                    ssl.SSLError(1, "[SSL: TLSV1_ALERT_INTERNAL_ERROR] tlsv1 alert internal error"),
                )
            },
            id="tls",
        ),
        pytest.param({"text": "not json at all"}, id="invalid-json"),
        pytest.param({"json": {"unexpected": True}}, id="unexpected-json"),
        pytest.param({"json": {"results": [{"depart": "hier"}]}}, id="bad-date"),
    ],
)
async def test_failures_keep_entities(
    hass, aioclient_mock, config_entry, caplog, mock_kwargs
) -> None:
    """A failure at start-up: entities exist, are unavailable, and the entry is loaded."""
    aioclient_mock.get(PASSAGES_URL, **mock_kwargs)
    with caplog.at_level(logging.WARNING):
        await _setup(hass, config_entry)
        coordinator = config_entry.runtime_data
        await _refresh(hass, config_entry)
        await _refresh(hass, config_entry)

    for entity_id in (SENSOR, TIME, NUMBER, TRACKER):
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE, entity_id
    # The diagnostic sensor stays available.
    assert hass.states.get(LAST).state == STATE_UNKNOWN

    assert coordinator.consecutive_failures == 3
    assert coordinator.update_interval == timedelta(minutes=8)
    # One log line for the outage, not one per try, and no traceback.
    records = [r for r in caplog.records if "star_bus" in r.name]
    assert len(records) == 1, [r.getMessage() for r in records]
    assert records[0].exc_info is None


async def test_backoff_cap_and_recovery(hass, aioclient_mock, config_entry, caplog) -> None:
    """The interval doubles up to 15 min, then comes back to normal on success."""
    aioclient_mock.get(PASSAGES_URL, status=500)
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    for _ in range(6):
        await _refresh(hass, config_entry)
    assert coordinator.update_interval == timedelta(minutes=15)

    aioclient_mock.clear_requests()
    mock_slow_datasets(aioclient_mock)
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    with caplog.at_level(logging.INFO):
        await _refresh(hass, config_entry)
    assert coordinator.update_interval == timedelta(seconds=60)
    assert coordinator.consecutive_failures == 0
    assert hass.states.get(SENSOR).state != STATE_UNAVAILABLE
    assert any("recovered" in r.getMessage() for r in caplog.records)


async def test_rate_limited_waits_for_reset(hass, aioclient_mock, config_entry) -> None:
    """A 429 waits until the reset time, capped at 24 h."""
    aioclient_mock.get(PASSAGES_URL, status=429, json=RATE_LIMITED)
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    assert coordinator.update_interval == timedelta(hours=24)
    assert coordinator.rate_limit_reset is not None
    assert hass.states.get(LAST).attributes["last_http_status"] == 429


async def test_domain_quota_does_not_zero_own_quota(hass, aioclient_mock, config_entry) -> None:
    """errorcode 10003 is the anonymous quota of the whole domain, not ours."""
    reset = "2099-01-01T00:00:00+00:00"
    aioclient_mock.get(
        PASSAGES_URL,
        json=PASSAGE_OK,
        headers={"X-RateLimit-Remaining": "18151", "X-RateLimit-Reset": reset},
    )
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    await _setup(hass, config_entry)
    quota = config_entry.runtime_data.quota
    assert quota.remaining == 18151

    aioclient_mock.clear_requests()
    mock_slow_datasets(aioclient_mock)
    aioclient_mock.get(PASSAGES_URL, status=429, json=RATE_LIMITED)
    await _refresh(hass, config_entry)
    assert quota.remaining == 18151
    assert quota.domain_blocked_until is not None
    attrs = hass.states.get(LAST).attributes
    assert attrs["quota_remaining"] == 18151
    assert attrs["domain_quota_blocked_until"] == "2099-01-01T00:00:00+00:00"
    # The coordinator still waits for the reset named in the 429.
    assert config_entry.runtime_data.update_interval == timedelta(hours=24)


async def test_position_without_deviation(hass, aioclient_mock, config_entry) -> None:
    """A position without ecartsecondes gives an unknown deviation, not an error."""
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(
        POSITIONS_URL, json={"results": [{"coordonnees": {"lon": -1.6, "lat": 48.1}}]}
    )
    await _setup(hass, config_entry)
    assert hass.states.get(DEVIATION).state == STATE_UNKNOWN
    assert hass.states.get(TRACKER).attributes["latitude"] == 48.1


async def test_position_failure_keeps_departure(hass, aioclient_mock, config_entry) -> None:
    """A failed position call does not make the departure unavailable."""
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, status=502)
    await _setup(hass, config_entry)

    assert hass.states.get(SENSOR).state == "2026-12-21T17:36:31+00:00"
    assert hass.states.get(TRACKER).state == STATE_UNKNOWN
    coordinator = config_entry.runtime_data
    assert coordinator.consecutive_failures == 0
    assert coordinator.last_position_error == "HTTP 502"


async def test_api_key_header(hass, aioclient_mock, config_entry) -> None:
    """The optional API key goes in the Authorization header."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "api_key": "secret"}
    )
    aioclient_mock.get(PASSAGES_URL, json=EMPTY)
    await _setup(hass, config_entry)
    headers = aioclient_mock.mock_calls[0][3]
    assert headers["Authorization"] == "Apikey secret"
