"""Tests of the daily budget and the night pause."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNKNOWN
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.star_bus.const import DOMAIN
from custom_components.star_bus.quota import QuietHours, QuotaState, active_seconds

from .conftest import (
    ALERTS_URL,
    PASSAGE_OK,
    PASSAGES_URL,
    POSITION_OK,
    POSITIONS_URL,
    SENSOR,
    TRACKER,
    calls_to,
    mock_slow_datasets,
    realtime_calls,
)

PARIS = "Europe/Paris"


def _paris(*args) -> datetime:
    return datetime(*args, tzinfo=dt_util.get_time_zone(PARIS))


@pytest.fixture
async def paris(hass):
    """Run the test in the Rennes time zone."""
    await hass.config.async_set_time_zone(PARIS)


async def test_quiet_hours_window(paris) -> None:
    """A window that crosses midnight, and one that does not."""
    night = QuietHours(time(23, 30), time(5, 0))
    assert night.contains(_paris(2026, 12, 21, 23, 45))
    assert night.contains(_paris(2026, 12, 22, 4, 59))
    assert not night.contains(_paris(2026, 12, 22, 5, 0))
    assert not night.contains(_paris(2026, 12, 22, 12, 0))
    assert night.end_after(_paris(2026, 12, 21, 23, 45)) == _paris(2026, 12, 22, 5, 0)

    early = QuietHours(time(1, 0), time(5, 0))
    assert early.contains(_paris(2026, 12, 22, 1, 0))
    assert not early.contains(_paris(2026, 12, 22, 0, 59))
    assert early.end_after(_paris(2026, 12, 22, 2, 0)) == _paris(2026, 12, 22, 5, 0)
    assert early.end_after(_paris(2026, 12, 22, 6, 0)) == _paris(2026, 12, 23, 5, 0)


async def test_active_seconds_skip_the_night(paris) -> None:
    """From 20:00 to 08:00 with a 01:00-05:00 pause there are 8 active hours."""
    quiet = QuietHours(time(1, 0), time(5, 0))
    start = _paris(2026, 12, 21, 20, 0)
    end = _paris(2026, 12, 22, 8, 0)
    assert active_seconds(start, end, quiet) == 8 * 3600
    assert active_seconds(start, end, None) == 12 * 3600


def test_headers_tightest_limit_wins() -> None:
    """Domain and dataset limits: the smaller remaining count is used."""
    quota = QuotaState()
    quota.update_from_headers(
        {
            "X-RateLimit-Limit": "150000",
            "X-RateLimit-Remaining": "90000",
            "X-RateLimit-Reset": "2099-01-01T00:00:00+00:00",
            "X-RateLimit-dataset-Limit": "5000",
            "X-RateLimit-dataset-Remaining": "1200",
            "X-RateLimit-dataset-Reset": "4102444800",
        }
    )
    assert quota.remaining == 1200
    assert quota.limit == 5000
    assert quota.reset == datetime(2100, 1, 1, tzinfo=dt_util.UTC)


def test_headers_missing_or_bad() -> None:
    """No header leaves the quota unknown; a bad reset falls back to midnight UTC."""
    quota = QuotaState()
    quota.update_from_headers({"Content-Type": "application/json"})
    assert quota.remaining is None
    assert quota.budget_interval(dt_util.utcnow(), None) is None

    quota.update_from_headers({"X-RateLimit-Remaining": "10", "X-RateLimit-Reset": "nope"})
    assert quota.remaining == 10
    assert quota.reset.hour == 0 and quota.reset > dt_util.utcnow()


def test_budget_interval() -> None:
    """950 usable calls, 4 calls per round, 10 hours left: one round every ~151 s."""
    now = datetime(2026, 12, 21, 14, 0, tzinfo=dt_util.UTC)
    quota = QuotaState(remaining=1000, reset=now + timedelta(hours=10))
    quota.coordinators = {type("C", (), {"calls_per_refresh": 2.0})() for _ in range(2)}
    interval = quota.budget_interval(now, None)
    assert interval.total_seconds() == pytest.approx(36000 / (950 / 4))

    quota.remaining = 0
    assert quota.budget_interval(now, None) == timedelta(hours=10)


async def test_coordinator_stretches_interval(
    hass, aioclient_mock, config_entry: MockConfigEntry
) -> None:
    """With few calls left, the interval grows past the configured 60 s."""
    reset = (dt_util.utcnow() + timedelta(hours=10)).isoformat()
    headers = {"X-RateLimit-Remaining": "200", "X-RateLimit-Reset": reset}
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK, headers=headers)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK, headers=headers)
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data
    assert coordinator.quota.remaining == 200
    # 190 usable calls over 10 h, divided by the average calls per refresh (about 2:
    # one passage call, one position call, and now and then an alerts call).
    per_refresh = coordinator.calls_per_refresh
    assert 2 <= per_refresh <= 2.5
    expected = 36000 / (190 / per_refresh)
    assert coordinator.update_interval.total_seconds() == pytest.approx(expected, rel=0.01)
    assert hass.states.get(SENSOR).state != STATE_UNKNOWN

    # With plenty of calls left, the configured interval is kept.
    aioclient_mock.clear_requests()
    mock_slow_datasets(aioclient_mock)
    big = {"X-RateLimit-Remaining": "100000", "X-RateLimit-Reset": reset}
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK, headers=big)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK, headers=big)
    await coordinator.async_refresh()
    assert coordinator.update_interval == timedelta(seconds=60)


async def test_quota_shared_between_stops(hass, aioclient_mock, config_entry) -> None:
    """Two stops without API key share one quota and both count in the budget."""
    aioclient_mock.get(PASSAGES_URL, json={"results": []})
    other = MockConfigEntry(
        domain=DOMAIN,
        title="C2 Monsieur Vincent → Cesson-Viasilva",
        unique_id="c2_monsieur vincent_cesson-viasilva",
        data={"line": "C2", "stop": "Monsieur Vincent", "destination": "Cesson-Viasilva"},
        options={"quiet_hours": False},
    )
    for entry in (config_entry, other):
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.runtime_data.quota is other.runtime_data.quota
    assert len(config_entry.runtime_data.quota.coordinators) == 2

    await hass.config_entries.async_unload(other.entry_id)
    assert len(config_entry.runtime_data.quota.coordinators) == 1


async def test_429_marks_quota_exhausted(hass, aioclient_mock, config_entry) -> None:
    """A 429 sets the remaining calls to zero until the reset."""
    aioclient_mock.get(
        PASSAGES_URL, status=429, json={"error": "quota", "reset_time": "2099-01-01T00:00:00Z"}
    )
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    quota = config_entry.runtime_data.quota
    assert quota.remaining == 0
    assert quota.reset == datetime(2099, 1, 1, tzinfo=dt_util.UTC)


async def test_night_pause(
    hass, paris, aioclient_mock, config_entry, freezer: FrozenDateTimeFactory
) -> None:
    """At 02:00 no call is made, entities are unknown, the next refresh is at 05:00."""
    freezer.move_to(_paris(2026, 12, 22, 2, 0))
    aioclient_mock.get(PASSAGES_URL, json=PASSAGE_OK)
    aioclient_mock.get(POSITIONS_URL, json=POSITION_OK)
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "quiet_hours": True}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    coordinator = config_entry.runtime_data
    assert realtime_calls(aioclient_mock) == 0
    assert calls_to(aioclient_mock, ALERTS_URL) == 0
    assert coordinator.last_update_success
    assert hass.states.get(SENSOR).state == STATE_UNKNOWN
    assert hass.states.get(TRACKER).state == STATE_UNKNOWN
    assert coordinator.update_interval == timedelta(hours=3)
    assert coordinator.sleeping_until == dt_util.as_utc(_paris(2026, 12, 22, 5, 0))

    # At 05:00 the calls start again.
    freezer.move_to(_paris(2026, 12, 22, 5, 0))
    await coordinator.async_refresh()
    assert realtime_calls(aioclient_mock) == 2
    assert coordinator.sleeping_until is None
    assert coordinator.update_interval == timedelta(seconds=60)


async def test_reset_inside_night_pause(
    hass, paris, aioclient_mock, config_entry, freezer: FrozenDateTimeFactory
) -> None:
    """The 429 wait ends at 01:00:30, inside the pause: sleep on until 05:00."""
    freezer.move_to(_paris(2026, 12, 21, 20, 0))
    aioclient_mock.get(
        PASSAGES_URL, status=429, json={"error": "quota", "reset_time": "2026-12-22T00:00:00Z"}
    )
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, options={**config_entry.options, "quiet_hours": True}
    )
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    coordinator = config_entry.runtime_data
    assert coordinator.update_interval == timedelta(hours=5, seconds=30)

    freezer.move_to(_paris(2026, 12, 22, 1, 0, 30))
    calls = realtime_calls(aioclient_mock)
    await coordinator.async_refresh()
    assert realtime_calls(aioclient_mock) == calls
    assert coordinator.update_interval == timedelta(hours=3, minutes=59, seconds=30)
