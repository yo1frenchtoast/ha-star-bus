"""Constants for the STAR Bus integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

DOMAIN: Final = "star_bus"

API_BASE: Final = "https://data.explore.star.fr/api/explore/v2.1/catalog/datasets"
DATASET_PASSAGES: Final = "tco-bus-circulation-passages-tr"
DATASET_POSITIONS: Final = "tco-bus-vehicules-position-tr"
DATASET_ALERTS: Final = "tco-busmetro-trafic-alertes-tr"
DATASET_PICTOGRAMS: Final = "tco-bus-lignes-pictogrammes-dm"

# Departures read per call: the next one and the two after it.
PASSAGES_COUNT: Final = 3
# Traffic alerts change slowly: read them at most this often.
ALERTS_INTERVAL: Final = timedelta(minutes=10)
# Alerts older than this are not shown (the binary sensor becomes unavailable).
ALERTS_MAX_AGE: Final = timedelta(hours=1)
# Pictogram width in pixels (the dataset has 22, 30, 100, 200, 300 and 1000).
PICTOGRAM_RESOLUTION: Final = "1:300"
PICTOGRAM_RETRY: Final = timedelta(hours=1)

PRECISION_REALTIME: Final = "Temps réel"

CONF_LINE: Final = "line"
CONF_STOP: Final = "stop"
CONF_DESTINATION: Final = "destination"
CONF_API_KEY: Final = "api_key"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_REALTIME_ONLY: Final = "realtime_only"
CONF_QUIET_HOURS: Final = "quiet_hours"
CONF_QUIET_START: Final = "quiet_start"
CONF_QUIET_END: Final = "quiet_end"

DEFAULT_QUIET_START: Final = "01:00:00"
DEFAULT_QUIET_END: Final = "05:00:00"

DEFAULT_SCAN_INTERVAL: Final = 60
MIN_SCAN_INTERVAL: Final = 30
MAX_BACKOFF: Final = timedelta(minutes=15)
# A 429 can name a reset time up to a day away. Do not wait longer than this.
MAX_RATE_LIMIT_WAIT: Final = timedelta(hours=24)

REQUEST_TIMEOUT: Final = 15
