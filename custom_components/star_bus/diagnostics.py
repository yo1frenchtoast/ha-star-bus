"""Diagnostics for STAR Bus."""

from __future__ import annotations

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from .const import CONF_API_KEY
from .coordinator import StarBusConfigEntry

TO_REDACT = {CONF_API_KEY}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: StarBusConfigEntry
) -> dict[str, Any]:
    """Return the state of the API link and the last answer."""
    c = entry.runtime_data
    data = c.data
    age = (dt_util.utcnow() - c.last_success).total_seconds() if c.last_success else None
    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": async_redact_data(dict(entry.options), TO_REDACT),
        },
        "api": {
            "last_url": c.client.last_url,
            "last_http_status": c.client.last_status,
            "last_error": c.client.last_error,
            "last_body": c.client.last_body,
            "api_key_set": c.client.has_api_key,
        },
        "coordinator": {
            "last_update_success": c.last_update_success,
            "last_success": c.last_success.isoformat() if c.last_success else None,
            "data_age_s": age,
            "consecutive_failures": c.consecutive_failures,
            "update_interval_s": c.update_interval.total_seconds() if c.update_interval else None,
            "rate_limit_reset": c.rate_limit_reset.isoformat() if c.rate_limit_reset else None,
            "last_position_error": c.last_position_error,
            "last_alerts_error": c.last_alerts_error,
            "alerts_fetched_at": c.alerts_fetched_at.isoformat() if c.alerts_fetched_at else None,
            "pictogram_bytes": len(c.pictogram) if c.pictogram else None,
            "calls_per_refresh": round(c.calls_per_refresh, 2),
            "sleeping_until": c.sleeping_until.isoformat() if c.sleeping_until else None,
            "quiet_hours": (
                [c.quiet.start.isoformat(), c.quiet.end.isoformat()] if c.quiet else None
            ),
        },
        "quota": {
            "limit": c.quota.limit,
            "remaining": c.quota.remaining,
            "reset": c.quota.reset.isoformat() if c.quota.reset else None,
            "updated": c.quota.updated.isoformat() if c.quota.updated else None,
            "domain_blocked_until": (
                c.quota.domain_blocked_until.isoformat() if c.quota.domain_blocked_until else None
            ),
            "stops_sharing": len(c.quota.coordinators),
            "calls_per_round": round(c.quota.calls_per_round(), 2),
        },
        "data": None
        if data is None
        else {
            "departures": [
                {
                    "departure": p.departure.isoformat(),
                    "scheduled": p.scheduled.isoformat() if p.scheduled else None,
                    "delay_s": p.delay,
                    "vehicle_id": p.bus_number,
                }
                for p in data.passages
            ],
            "departure": data.passage.departure.isoformat() if data.passage else None,
            "vehicle_id": data.passage.bus_number if data.passage else None,
            "precision": data.passage.precision if data.passage else None,
            "position": [data.position.latitude, data.position.longitude]
            if data.position
            else None,
            "schedule_deviation_s": data.position.schedule_deviation if data.position else None,
            "bus_status": data.position.status if data.position else None,
            "alerts": [
                {
                    "title": a.title,
                    "level": a.level,
                    "start": a.start.isoformat() if a.start else None,
                    "end": a.end.isoformat() if a.end else None,
                }
                for a in data.alerts or []
            ],
        },
    }
