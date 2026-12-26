"""Small async client for the STAR open data API (Opendatasoft Explore v2.1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import re
from typing import Any

import aiohttp
from homeassistant.util import dt as dt_util

from .const import (
    API_BASE,
    DATASET_PASSAGES,
    DATASET_POSITIONS,
    PRECISION_REALTIME,
    REQUEST_TIMEOUT,
)
from .quota import QuotaState

BODY_EXCERPT = 2000


class StarApiError(Exception):
    """Base error for the STAR API."""


class StarConnectionError(StarApiError):
    """Network, DNS, TLS or timeout error."""


class StarServerError(StarApiError):
    """The API returned an unexpected HTTP status."""

    def __init__(self, status: int, message: str) -> None:
        """Keep the HTTP status."""
        super().__init__(message)
        self.status = status


class StarAuthError(StarServerError):
    """The API key was refused."""


class StarRateLimited(StarServerError):
    """The API quota is used up."""

    def __init__(
        self, message: str, reset_time: datetime | None, errorcode: int | None = None
    ) -> None:
        """Keep the time when the quota comes back and the Opendatasoft error code."""
        super().__init__(429, message)
        self.reset_time = reset_time
        self.errorcode = errorcode

    @property
    def domain_wide(self) -> bool:
        """True when the quota shared by all anonymous users of the domain is used up."""
        return self.errorcode == ERRORCODE_DOMAIN_QUOTA


# Opendatasoft: "Too many requests on the domain" (anonymous quota shared by everyone).
ERRORCODE_DOMAIN_QUOTA = 10003


class StarInvalidResponse(StarApiError):
    """The API returned a body we cannot read."""


@dataclass(slots=True)
class Passage:
    """The next departure at a stop."""

    departure: datetime
    bus_number: str | None
    destination: str | None
    precision: str | None


@dataclass(slots=True)
class Position:
    """The position of a bus."""

    latitude: float
    longitude: float
    # ecartsecondes: seconds between the bus and its timetable, as published.
    schedule_deviation: int | None = None


def _natural_key(value: str) -> tuple:
    """Sort C1 before C2 before C10, and 2 before 10."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.casefold())
        for part in re.findall(r"\d+|\D+", value)
    )


def _quote(value: str) -> str:
    """Quote a refine value. aiohttp URL-encodes it afterwards."""
    return '"' + value.replace('"', '\\"') + '"'


class StarApiClient:
    """Client for the two real-time datasets of the STAR."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_key: str | None = None,
        quota: QuotaState | None = None,
    ) -> None:
        """Set up the client. quota, when given, follows the X-RateLimit headers."""
        self._session = session
        self._quota = quota
        self._api_key = api_key or None
        self.last_status: int | None = None
        self.last_url: str | None = None
        self.last_body: str | None = None
        self.last_error: str | None = None

    @property
    def has_api_key(self) -> bool:
        """Return True when an API key is used."""
        return self._api_key is not None

    async def _get(self, path: str, params: list[tuple[str, str]]) -> Any:
        """GET a URL and return the decoded JSON."""
        headers = {"Accept": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Apikey {self._api_key}"
        url = f"{API_BASE}/{path}"
        try:
            async with self._session.get(
                url,
                params=params,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                self.last_url = str(resp.url)
                self.last_status = resp.status
                if self._quota is not None:
                    self._quota.update_from_headers(resp.headers)
                text = await resp.text()
                self.last_body = text[:BODY_EXCERPT]
        except TimeoutError as err:
            self._fail(None, "timeout")
            raise StarConnectionError("Timeout") from err
        except aiohttp.ClientSSLError as err:
            self._fail(None, f"TLS error: {err}")
            raise StarConnectionError(f"TLS error: {err}") from err
        except (aiohttp.ClientError, OSError) as err:
            self._fail(None, f"{type(err).__name__}: {err}")
            raise StarConnectionError(f"{type(err).__name__}: {err}") from err

        payload: Any = None
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None

        if resp.status == 429:
            reset = None
            errorcode = None
            message = "Rate limited"
            if isinstance(payload, dict):
                message = str(payload.get("error") or message)
                if isinstance(payload.get("reset_time"), str):
                    reset = dt_util.parse_datetime(payload["reset_time"])
                if isinstance(payload.get("errorcode"), int):
                    errorcode = payload["errorcode"]
            self.last_error = f"HTTP 429: {message}"
            err = StarRateLimited(message, reset, errorcode)
            if self._quota is not None:
                if err.domain_wide:
                    # Our own quota is not used up: keep its count, note the block apart.
                    self._quota.domain_blocked(reset)
                else:
                    self._quota.exhausted(reset)
            raise err
        if resp.status in (401, 403):
            self.last_error = f"HTTP {resp.status}"
            raise StarAuthError(resp.status, f"HTTP {resp.status}")
        if resp.status != 200:
            self.last_error = f"HTTP {resp.status}"
            raise StarServerError(resp.status, f"HTTP {resp.status}")
        if payload is None:
            self.last_error = "invalid JSON"
            raise StarInvalidResponse("Invalid JSON")
        self.last_error = None
        return payload

    def _fail(self, status: int | None, message: str) -> None:
        self.last_status = status
        self.last_body = None
        self.last_error = message

    async def _records(self, dataset: str, params: list[tuple[str, str]]) -> list[dict[str, Any]]:
        payload = await self._get(f"{dataset}/records", params)
        if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
            self.last_error = "unexpected JSON"
            raise StarInvalidResponse("No 'results' list in the response")
        return [r for r in payload["results"] if isinstance(r, dict)]

    async def next_passage(
        self, line: str, stop: str, destination: str, realtime_only: bool = True
    ) -> Passage | None:
        """Return the next departure, or None when there is none."""
        params = [
            ("order_by", "depart"),
            ("limit", "1"),
            ("refine", f"nomcourtligne:{_quote(line)}"),
            ("refine", f"nomarret:{_quote(stop)}"),
            ("refine", f"destination:{_quote(destination)}"),
        ]
        if realtime_only:
            params.append(("refine", f"precision:{_quote(PRECISION_REALTIME)}"))
        results = await self._records(DATASET_PASSAGES, params)
        if not results:
            return None
        rec = results[0]
        raw = rec.get("depart")
        departure = dt_util.parse_datetime(raw) if isinstance(raw, str) else None
        if departure is None:
            self.last_error = "unexpected JSON"
            raise StarInvalidResponse(f"Bad 'depart' value: {raw!r}")
        if departure.tzinfo is None:
            departure = departure.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
        number = rec.get("numerobus")
        return Passage(
            departure=departure,
            bus_number=str(number) if number not in (None, "") else None,
            destination=rec.get("destination"),
            precision=rec.get("precision"),
        )

    async def vehicle_position(
        self, line: str, destination: str, bus_number: str
    ) -> Position | None:
        """Return the position of a bus, or None when it is not known."""
        params = [
            ("limit", "1"),
            ("refine", f"nomcourtligne:{_quote(line)}"),
            ("refine", f"destination:{_quote(destination)}"),
            ("refine", f"numerobus:{_quote(bus_number)}"),
        ]
        results = await self._records(DATASET_POSITIONS, params)
        if not results:
            return None
        coords = results[0].get("coordonnees")
        if not isinstance(coords, dict):
            return None
        try:
            lat, lon = float(coords["lat"]), float(coords["lon"])
        except (KeyError, TypeError, ValueError):
            return None
        deviation = results[0].get("ecartsecondes")
        return Position(
            lat,
            lon,
            int(deviation) if isinstance(deviation, (int, float)) else None,
        )

    async def _distinct(self, field: str, refines: list[tuple[str, str]]) -> list[str]:
        """Return the sorted distinct values of a field in the passages dataset."""
        params = [("select", field), ("group_by", field), *refines]
        payload = await self._get(f"{DATASET_PASSAGES}/exports/json", params)
        if not isinstance(payload, list):
            raise StarInvalidResponse("Expected a JSON list")
        values = {str(r[field]) for r in payload if isinstance(r, dict) and r.get(field)}
        return sorted(values, key=_natural_key)

    async def list_lines(self) -> list[str]:
        """Return the lines that have departures now."""
        return await self._distinct("nomcourtligne", [])

    async def list_stops(self, line: str) -> list[str]:
        """Return the stops of a line that have departures now."""
        return await self._distinct("nomarret", [("refine", f"nomcourtligne:{_quote(line)}")])

    async def list_destinations(self, line: str, stop: str) -> list[str]:
        """Return the destinations served from a stop by a line."""
        return await self._distinct(
            "destination",
            [
                ("refine", f"nomcourtligne:{_quote(line)}"),
                ("refine", f"nomarret:{_quote(stop)}"),
            ],
        )
