"""Tests of the following departures, the delay, the alerts and the pictogram."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN

from .conftest import (
    ALERTS_URL,
    DELAY,
    DISRUPTION,
    PASSAGE_OK,
    PASSAGES_URL,
    PICTO_FILE_URL,
    PICTO_URL,
    PICTOGRAM,
    PNG,
    POSITION_OK,
    POSITIONS_URL,
    SECOND,
    SENSOR,
    THIRD,
    TRACKER,
    WAIT,
    calls_to,
)


async def _setup(hass, entry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED


async def test_following_departures_and_delay(
    hass, aioclient_mock, config_entry, freezer: FrozenDateTimeFactory
) -> None:
    """Two departures are returned: the third is unknown, the delay is at the stop."""
    freezer.move_to("2026-12-21T17:30:00+00:00")
    await hass.config.async_set_time_zone("Europe/Paris")
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    await _setup(hass, config_entry)

    assert hass.states.get(SECOND).state == "2026-12-21T17:44:00+00:00"
    assert hass.states.get(THIRD).state == STATE_UNKNOWN
    # 18:36:31 expected, 18:35 timetabled: 91 s late.
    assert hass.states.get(DELAY).state == "91"
    # 17:36:31 UTC is 6 min 31 s after 17:30: 6 whole minutes.
    assert hass.states.get(WAIT).state == "6"
    attrs = hass.states.get(SENSOR).attributes
    assert attrs["upcoming"] == ["18:36", "18:44"]
    assert attrs["delay_s"] == 91
    assert hass.states.get(TRACKER).attributes["status"] == "En ligne"


async def test_wait_is_never_negative(
    hass, aioclient_mock, config_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A departure just passed reads 0 min, not a negative wait."""
    freezer.move_to("2026-12-21T17:40:00+00:00")
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    await _setup(hass, config_entry)
    assert hass.states.get(WAIT).state == "0"


async def test_disruption(hass, aioclient_mock, config_entry) -> None:
    """One alert applies now, the other one is announced."""
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    await _setup(hass, config_entry)

    state = hass.states.get(DISRUPTION)
    assert state.state == STATE_ON
    assert [a["title"] for a in state.attributes["current"]] == ["Travaux"]
    assert [a["title"] for a in state.attributes["announced"]] == ["Réveillon"]
    assert state.attributes["current"][0]["level"] == "Majeure"
    refines = next(
        c[1] for c in aioclient_mock.mock_calls if str(c[1]).startswith(ALERTS_URL)
    ).query.getall("refine")
    assert refines == ['nomcourtligne:"C1"']


async def test_alerts_read_every_ten_minutes(
    hass, aioclient_mock, config_entry, freezer: FrozenDateTimeFactory
) -> None:
    """The alerts are not read at every refresh."""
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data

    freezer.tick(timedelta(minutes=5))
    await coordinator.async_refresh()
    assert calls_to(aioclient_mock, ALERTS_URL) == 1
    freezer.tick(timedelta(minutes=6))
    await coordinator.async_refresh()
    assert calls_to(aioclient_mock, ALERTS_URL) == 2


async def test_alerts_failure_keeps_departure(hass, aioclient_mock, config_entry) -> None:
    """When only the alerts fail, the departure stays and the alert sensor is unavailable."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    aioclient_mock.get(ALERTS_URL, status=500)
    aioclient_mock.get(PICTO_URL, json={"results": []})
    await _setup(hass, config_entry)

    assert hass.states.get(SENSOR).state != STATE_UNAVAILABLE
    assert hass.states.get(DISRUPTION).state == STATE_UNAVAILABLE
    assert config_entry.runtime_data.last_alerts_error == "HTTP 500"
    assert config_entry.runtime_data.consecutive_failures == 0


async def test_no_alert(hass, aioclient_mock, config_entry) -> None:
    """An empty alert list is off, not unknown."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    aioclient_mock.get(ALERTS_URL, json={"results": []})
    aioclient_mock.get(PICTO_URL, json={"results": []})
    await _setup(hass, config_entry)
    assert hass.states.get(DISRUPTION).state == STATE_OFF


async def test_pictogram(hass, hass_client, aioclient_mock, config_entry) -> None:
    """The pictogram is read once with the key and served by Home Assistant."""
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "api_key": "secret"}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    state = hass.states.get(PICTOGRAM)
    assert state.state != STATE_UNAVAILABLE
    file_call = next(c for c in aioclient_mock.mock_calls if str(c[1]) == PICTO_FILE_URL)
    assert file_call[3]["Authorization"] == "Apikey secret"

    client = await hass_client()
    resp = await client.get(f"/api/image_proxy/{PICTOGRAM}")
    assert resp.status == 200
    assert await resp.read() == PNG
    assert calls_to(aioclient_mock, PICTO_FILE_URL) == 1


async def test_pictogram_from_another_host_is_ignored(hass, aioclient_mock, config_entry) -> None:
    """The key is never sent to a file URL outside the STAR API."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    aioclient_mock.get(ALERTS_URL, json={"results": []})
    aioclient_mock.get(
        PICTO_URL, json={"results": [{"image": {"url": "https://example.com/picto.png"}}]}
    )
    await _setup(hass, config_entry)
    assert hass.states.get(PICTOGRAM).state == STATE_UNAVAILABLE
    assert not any("example.com" in str(c[1]) for c in aioclient_mock.mock_calls)


async def test_pictogram_retried_later(
    hass, aioclient_mock, config_entry, freezer: FrozenDateTimeFactory
) -> None:
    """A failed pictogram read is tried again one hour later, not at every refresh."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    aioclient_mock.get(ALERTS_URL, json={"results": []})
    aioclient_mock.get(PICTO_URL, status=503)
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    assert hass.states.get(PICTOGRAM).state == STATE_UNAVAILABLE

    await coordinator.async_refresh()
    assert calls_to(aioclient_mock, PICTO_URL) == 1
    freezer.tick(timedelta(hours=1, seconds=1))
    await coordinator.async_refresh()
    assert calls_to(aioclient_mock, PICTO_URL) == 2


async def test_side_calls_keep_main_status(hass, aioclient_mock, config_entry) -> None:
    """A good pictogram or alerts answer does not hide a 429 on the departures."""
    aioclient_mock.get(
        PASSAGES_URL, status=429, json={"error": "quota", "reset_time": "2099-01-01T00:00:00Z"}
    )
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data
    await coordinator.async_get_pictogram()
    assert coordinator.client.last_status == 429
