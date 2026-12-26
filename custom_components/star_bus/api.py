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
    DATASET_ALERTS,
    DATASET_PASSAGES,
    DATASET_PICTOGRAMS,
    DATASET_POSITIONS,
    PASSAGES_COUNT,
    PICTOGRAM_RESOLUTION,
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
    """A departure at a stop."""

    departure: datetime
    bus_number: str | None
    destination: str | None
    precision: str | None
    scheduled: datetime | None = None

    @property
    def delay(self) -> int | None:
        """Seconds between the expected and the timetabled departure (late > 0)."""
        if self.scheduled is None:
            return None
        return round((self.departure - self.scheduled).total_seconds())


@dataclass(slots=True)
class Position:
    """The position of a bus."""

    latitude: float
    longitude: float
    # ecartsecondes: seconds between the bus and its timetable, as published.
    schedule_deviation: int | None = None
    # etat: "En ligne", "Haut-le-pied", "Hors-service" or "Inconnu".
    status: str | None = None


@dataclass(slots=True)
class Alert:
    """A traffic alert on a line."""

    id: str
    title: str
    description: str | None
    level: str | None
    start: datetime | None
    end: datetime | None
    url: str | None

    def active_at(self, moment: datetime) -> bool:
        """Return True when the alert applies at this moment."""
        if self.start is not None and moment < self.start:
            return False
        return self.end is None or moment <= self.end


def _parse_dt(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    parsed = dt_util.parse_datetime(value)
    if parsed is not None and parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt_util.DEFAULT_TIME_ZONE)
    return parsed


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

    async def _fetch(self, url: str, params: list[tuple[str, str]], accept: str) -> bytes:
        """GET a URL and return the body. Map every failure to a StarApiError."""
        headers = {"Accept": accept}
        if self._api_key:
            headers["Authorization"] = f"Apikey {self._api_key}"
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
                body = await resp.read()
                status = resp.status
        except TimeoutError as err:
            self._fail(None, "timeout")
            raise StarConnectionError("Timeout") from err
        except aiohttp.ClientSSLError as err:
            self._fail(None, f"TLS error: {err}")
            raise StarConnectionError(f"TLS error: {err}") from err
        except (aiohttp.ClientError, OSError) as err:
            self._fail(None, f"{type(err).__name__}: {err}")
            raise StarConnectionError(f"{type(err).__name__}: {err}") from err

        if status == 200:
            self.last_error = None
            return body

        text = body.decode("utf-8", "replace")
        self.last_body = text[:BODY_EXCERPT]
        payload: Any = None
        try:
            payload = json.loads(text)
        except ValueError:
            payload = None
        if status == 429:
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
        self.last_error = f"HTTP {status}"
        if status in (401, 403):
            raise StarAuthError(status, f"HTTP {status}")
        raise StarServerError(status, f"HTTP {status}")

    async def _get(self, path: str, params: list[tuple[str, str]]) -> Any:
        """GET a dataset URL and return the decoded JSON."""
        body = await self._fetch(f"{API_BASE}/{path}", params, "application/json")
        text = body.decode("utf-8", "replace")
        self.last_body = text[:BODY_EXCERPT]
        try:
            return json.loads(text)
        except ValueError as err:
            self.last_error = "invalid JSON"
            raise StarInvalidResponse("Invalid JSON") from err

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

    async def next_passages(
        self,
        line: str,
        stop: str,
        destination: str,
        realtime_only: bool = True,
        count: int = PASSAGES_COUNT,
    ) -> list[Passage]:
        """Return the next departures, soonest first (an empty list when there is none)."""
        params = [
            ("order_by", "depart"),
            ("limit", str(count)),
            ("refine", f"nomcourtligne:{_quote(line)}"),
            ("refine", f"nomarret:{_quote(stop)}"),
            ("refine", f"destination:{_quote(destination)}"),
        ]
        if realtime_only:
            params.append(("refine", f"precision:{_quote(PRECISION_REALTIME)}"))
        passages = []
        for rec in await self._records(DATASET_PASSAGES, params):
            departure = _parse_dt(rec.get("depart"))
            if departure is None:
                self.last_error = "unexpected JSON"
                raise StarInvalidResponse(f"Bad 'depart' value: {rec.get('depart')!r}")
            number = rec.get("numerobus")
            passages.append(
                Passage(
                    departure=departure,
                    bus_number=str(number) if number not in (None, "") else None,
                    destination=rec.get("destination"),
                    precision=rec.get("precision"),
                    scheduled=_parse_dt(rec.get("departtheorique")),
                )
            )
        return passages

    async def next_passage(
        self, line: str, stop: str, destination: str, realtime_only: bool = True
    ) -> Passage | None:
        """Return the next departure, or None when there is none."""
        passages = await self.next_passages(line, stop, destination, realtime_only, 1)
        return passages[0] if passages else None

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
        status = results[0].get("etat")
        return Position(
            lat,
            lon,
            int(deviation) if isinstance(deviation, (int, float)) else None,
            str(status) if status else None,
        )

    async def line_alerts(self, line: str) -> list[Alert]:
        """Return the traffic alerts of a line, current and announced."""
        params = [
            ("order_by", "debutvalidite"),
            ("limit", "50"),
            ("refine", f"nomcourtligne:{_quote(line)}"),
        ]
        alerts = []
        for rec in await self._records(DATASET_ALERTS, params):
            level = rec.get("niveau")
            if isinstance(level, list):
                level = ", ".join(str(v) for v in level) or None
            alerts.append(
                Alert(
                    id=str(rec.get("idperturbation") or ""),
                    title=str(rec.get("titre") or ""),
                    description=rec.get("description"),
                    level=level,
                    start=_parse_dt(rec.get("debutvalidite")),
                    end=_parse_dt(rec.get("finvalidite")),
                    url=rec.get("url"),
                )
            )
        return alerts

    async def line_pictogram(self, line: str) -> bytes | None:
        """Return the PNG pictogram of a line, or None when the dataset has none."""
        params = [
            ("order_by", "date desc"),
            ("limit", "1"),
            ("refine", f"nomcourtligne:{_quote(line)}"),
            ("refine", f"resolution:{_quote(PICTOGRAM_RESOLUTION)}"),
        ]
        results = await self._records(DATASET_PICTOGRAMS, params)
        image = results[0].get("image") if results else None
        url = image.get("url") if isinstance(image, dict) else None
        if not isinstance(url, str) or not url.startswith(API_BASE):
            return None
        return await self._fetch(url, [], "image/png")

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
