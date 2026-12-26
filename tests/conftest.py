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
ALERTS_URL = f"{BASE}/tco-busmetro-trafic-alertes-tr/records"
PICTO_URL = f"{BASE}/tco-bus-lignes-pictogrammes-dm/records"
PICTO_FILE_URL = f"{BASE}/tco-bus-lignes-pictogrammes-dm/files/cf755b1070740a6946c69445d4b51292"
PNG = b"\x89PNG\r\n\x1a\n fake"

PASSAGE_OK = {
    "total_count": 3,
    "results": [
        {
            "nomcourtligne": "C1",
            "nomarret": "Domaine",
            "destination": "Saint-Grégoire",
            "precision": "Temps réel",
            "depart": "2026-12-21T18:36:31+01:00",
            "departtheorique": "2026-12-21T18:35:00+01:00",
            "numerobus": 512,
        },
        {
            "precision": "Temps réel",
            "depart": "2026-12-21T18:44:00+01:00",
            "departtheorique": "2026-12-21T18:45:00+01:00",
            "numerobus": 640,
        },
    ],
}
POSITION_OK = {
    "total_count": 1,
    "results": [
        {
            "numerobus": 512,
            "etat": "En ligne",
            "coordonnees": {"lon": -1.6712, "lat": 48.1234},
            "ecartsecondes": 213,
        }
    ],
}
EMPTY = {"total_count": 0, "results": []}
ALERTS_OK = {
    "total_count": 2,
    "results": [
        {
            "idperturbation": "a1",
            "titre": "Travaux",
            "description": "Arrêt reporté",
            "niveau": ["Majeure"],
            "debutvalidite": "2000-01-01T00:00:00+00:00",
            "finvalidite": "2099-01-01T00:00:00+00:00",
            "nomcourtligne": "C1",
        },
        {
            "idperturbation": "a2",
            "titre": "Réveillon",
            "niveau": ["Bloquante"],
            "debutvalidite": "2098-12-31T22:00:00+00:00",
            "finvalidite": "2099-01-01T02:00:00+00:00",
            "nomcourtligne": "C1",
        },
    ],
}
PICTO_OK = {
    "total_count": 1,
    "results": [{"date": "2026-08-31", "image": {"url": PICTO_FILE_URL}}],
}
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
WAIT = "sensor.star_c1_domaine_saint_gregoire_attente"
SECOND = "sensor.star_c1_domaine_saint_gregoire_passage_2"
THIRD = "sensor.star_c1_domaine_saint_gregoire_passage_3"
DELAY = "sensor.star_c1_domaine_saint_gregoire_retard"
DISRUPTION = "binary_sensor.star_c1_domaine_saint_gregoire_perturbation"
PICTOGRAM = "image.star_c1_domaine_saint_gregoire_pictogramme"


def calls_to(aioclient_mock, url: str) -> int:
    """Count the requests made to one dataset URL."""
    return sum(1 for call in aioclient_mock.mock_calls if str(call[1]).startswith(url))


def realtime_calls(aioclient_mock) -> int:
    """Count the passage and position requests (the ones made every refresh)."""
    return calls_to(aioclient_mock, PASSAGES_URL) + calls_to(aioclient_mock, POSITIONS_URL)


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Load custom_components/ in every test."""
    return


def mock_slow_datasets(aioclient_mock) -> None:
    """Answer the alerts and pictogram requests (again after clear_requests)."""
    aioclient_mock.get(ALERTS_URL, json=ALERTS_OK)
    aioclient_mock.get(PICTO_URL, json=PICTO_OK)
    aioclient_mock.get(PICTO_FILE_URL, content=PNG)


@pytest.fixture(autouse=True)
def auto_mock_slow_datasets(aioclient_mock):
    """Answer the alerts and pictogram requests in every test."""
    mock_slow_datasets(aioclient_mock)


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
