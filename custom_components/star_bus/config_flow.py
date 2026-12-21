"""Config flow for STAR Bus: line, then stop, then direction."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
    TimeSelector,
)
import voluptuous as vol

from .api import StarApiClient, StarApiError, StarAuthError, StarRateLimited
from .const import (
    CONF_API_KEY,
    CONF_DESTINATION,
    CONF_LINE,
    CONF_QUIET_END,
    CONF_QUIET_HOURS,
    CONF_QUIET_START,
    CONF_REALTIME_ONLY,
    CONF_SCAN_INTERVAL,
    CONF_STOP,
    DEFAULT_QUIET_END,
    DEFAULT_QUIET_START,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
)


def _select(options: list[str]) -> SelectSelector:
    """A drop-down that also accepts a typed value (the API lists only stops
    that have departures in the next hour)."""
    return SelectSelector(
        SelectSelectorConfig(
            options=options,
            custom_value=True,
            sort=False,
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


def _error_key(err: StarApiError) -> str:
    if isinstance(err, StarRateLimited):
        return "rate_limited"
    if isinstance(err, StarAuthError):
        return "invalid_auth"
    return "cannot_connect"


class StarBusConfigFlow(ConfigFlow, domain=DOMAIN):
    """Add a followed stop."""

    VERSION = 1

    def __init__(self) -> None:
        """Start a flow."""
        self._data: dict[str, Any] = {}

    def _client(self) -> StarApiClient:
        return StarApiClient(async_get_clientsession(self.hass), self._data.get(CONF_API_KEY))

    def _known_api_key(self) -> str | None:
        for entry in self._async_current_entries(include_ignore=False):
            key = entry.options.get(CONF_API_KEY, entry.data.get(CONF_API_KEY))
            if key:
                return key
        return None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the optional API key."""
        if user_input is not None:
            self._data[CONF_API_KEY] = (user_input.get(CONF_API_KEY) or "").strip() or None
            return await self.async_step_line()
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_API_KEY,
                    description={"suggested_value": self._known_api_key()},
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)

    async def async_step_line(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the line."""
        if user_input is not None:
            self._data[CONF_LINE] = user_input[CONF_LINE].strip()
            return await self.async_step_stop()
        errors: dict[str, str] = {}
        options: list[str] = []
        try:
            options = await self._client().list_lines()
        except StarApiError as err:
            errors["base"] = _error_key(err)
        schema = vol.Schema({vol.Required(CONF_LINE): _select(options)})
        return self.async_show_form(step_id="line", data_schema=schema, errors=errors)

    async def async_step_stop(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose the stop."""
        if user_input is not None:
            self._data[CONF_STOP] = user_input[CONF_STOP].strip()
            return await self.async_step_destination()
        errors: dict[str, str] = {}
        options: list[str] = []
        try:
            options = await self._client().list_stops(self._data[CONF_LINE])
        except StarApiError as err:
            errors["base"] = _error_key(err)
        schema = vol.Schema({vol.Required(CONF_STOP): _select(options)})
        return self.async_show_form(
            step_id="stop",
            data_schema=schema,
            errors=errors,
            description_placeholders={"line": self._data[CONF_LINE]},
        )

    async def async_step_destination(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the direction and create the entry."""
        line = self._data[CONF_LINE]
        stop = self._data[CONF_STOP]
        if user_input is not None:
            destination = user_input[CONF_DESTINATION].strip()
            await self.async_set_unique_id(f"{line}_{stop}_{destination}".casefold())
            self._abort_if_unique_id_configured()
            api_key = self._data.pop(CONF_API_KEY, None)
            return self.async_create_entry(
                title=f"{line} {stop} → {destination}",
                data={**self._data, CONF_DESTINATION: destination},
                options={
                    CONF_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
                    CONF_REALTIME_ONLY: True,
                    CONF_QUIET_HOURS: True,
                    CONF_QUIET_START: DEFAULT_QUIET_START,
                    CONF_QUIET_END: DEFAULT_QUIET_END,
                    **({CONF_API_KEY: api_key} if api_key else {}),
                },
            )
        errors: dict[str, str] = {}
        options: list[str] = []
        try:
            options = await self._client().list_destinations(line, stop)
        except StarApiError as err:
            errors["base"] = _error_key(err)
        schema = vol.Schema({vol.Required(CONF_DESTINATION): _select(options)})
        return self.async_show_form(
            step_id="destination",
            data_schema=schema,
            errors=errors,
            description_placeholders={"line": line, "stop": stop},
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> StarBusOptionsFlow:
        """Return the options flow."""
        return StarBusOptionsFlow()


class StarBusOptionsFlow(OptionsFlowWithReload):
    """Change the interval, the real-time filter and the API key."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            data = dict(user_input)
            key = (data.pop(CONF_API_KEY, None) or "").strip()
            if key:
                data[CONF_API_KEY] = key
            data[CONF_SCAN_INTERVAL] = int(data[CONF_SCAN_INTERVAL])
            return self.async_create_entry(data=data)
        opts = self.config_entry.options
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_SCAN_INTERVAL,
                    default=opts.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): NumberSelector(
                    NumberSelectorConfig(
                        min=MIN_SCAN_INTERVAL,
                        max=3600,
                        step=1,
                        unit_of_measurement="s",
                        mode=NumberSelectorMode.BOX,
                    )
                ),
                vol.Required(
                    CONF_REALTIME_ONLY, default=opts.get(CONF_REALTIME_ONLY, True)
                ): BooleanSelector(),
                vol.Required(
                    CONF_QUIET_HOURS, default=opts.get(CONF_QUIET_HOURS, True)
                ): BooleanSelector(),
                vol.Required(
                    CONF_QUIET_START, default=opts.get(CONF_QUIET_START, DEFAULT_QUIET_START)
                ): TimeSelector(),
                vol.Required(
                    CONF_QUIET_END, default=opts.get(CONF_QUIET_END, DEFAULT_QUIET_END)
                ): TimeSelector(),
                vol.Optional(
                    CONF_API_KEY,
                    description={"suggested_value": opts.get(CONF_API_KEY)},
                ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)
