"""Fixtures for STAR Bus tests."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.star_bus.const import (
    CONF_DESTINATION,
    CONF_LINE,
    CONF_QUIET_HOURS,
    CONF_REALTIME_ONLY,
    CONF_SCAN_INTERVAL,
    CONF_STOP,
    DOMAIN,
)

BASE = "https://data.explore.star.fr/api/explore/v2.1/catalog/datasets"
PASSAGES_URL = f"{BASE}/tco-bus-circulation-passages-tr/records"
POSITIONS_URL = f"{BASE}/tco-bus-vehicules-position-tr/records"
EXPORT_URL = f"{BASE}/tco-bus-circulation-passages-tr/exports/json"

PASSAGE_OK = {
    "total_count": 3,
    "results": [
        {
            "nomcourtligne": "C1",
            "nomarret": "Domaine",
            "destination": "Saint-Grégoire",
            "precision": "Temps réel",
            "depart": "2026-12-21T18:36:31+01:00",
            "numerobus": 512,
        }
    ],
}
POSITION_OK = {
    "total_count": 1,
    "results": [
        {"numerobus": 512, "coordonnees": {"lon": -1.6712, "lat": 48.1234}, "ecartsecondes": 213}
    ],
}
EMPTY = {"total_count": 0, "results": []}
RATE_LIMITED = {
    "error": "Too many requests on the domain. Please contact the domain administrator.",
    "errorcode": 10003,
    "reset_time": "2099-01-01T00:00:00Z",
    "call_limit": 150000,
    "limit_time_unit": "day",
}

SENSOR = "sensor.star_c1_domaine_saint_gregoire_prochain_passage"
TIME = "sensor.star_c1_domaine_saint_gregoire_heure_passage"
NUMBER = "sensor.star_c1_domaine_saint_gregoire_numero_bus"
LAST = "sensor.star_c1_domaine_saint_gregoire_derniere_mise_a_jour"
DEVIATION = "sensor.star_c1_domaine_saint_gregoire_ecart_horaire"
TRACKER = "device_tracker.star_c1_domaine_saint_gregoire_bus"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    return


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """A followed stop: C1 Domaine to Saint-Grégoire."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="C1 Domaine → Saint-Grégoire",
        unique_id="c1_domaine_saint-grégoire",
        data={CONF_LINE: "C1", CONF_STOP: "Domaine", CONF_DESTINATION: "Saint-Grégoire"},
        # The night pause is tested on its own, with a frozen clock.
        options={CONF_SCAN_INTERVAL: 60, CONF_REALTIME_ONLY: True, CONF_QUIET_HOURS: False},
    )
