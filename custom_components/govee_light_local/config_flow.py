"""Config flow for Govee light local with optional H1270 advanced controls."""

import asyncio
from contextlib import suppress
import logging
from typing import Any, override

from govee_local_api import GoveeController
import voluptuous as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, OptionsFlow
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_entry_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import async_get_source_ips
from .const import (
    CONF_API_KEY,
    CONF_LISTENING_PORT_DEFAULT,
    CONF_MULTICAST_ADDRESS_DEFAULT,
    CONF_TARGET_PORT_DEFAULT,
    DISCOVERY_TIMEOUT,
    DOMAIN,
)
from .openapi import (
    GoveeOpenApiClient,
    GoveeOpenApiError,
)

_LOGGER = logging.getLogger(__name__)


async def _async_discover(hass: HomeAssistant, adapter_ip: str) -> bool:
    """Use the official integration's UDP discovery; no lamp IP is required."""
    controller = GoveeController(
        loop=hass.loop,
        logger=_LOGGER,
        listening_addresses=adapter_ip,
        broadcast_address=CONF_MULTICAST_ADDRESS_DEFAULT,
        broadcast_port=CONF_TARGET_PORT_DEFAULT,
        listening_port=CONF_LISTENING_PORT_DEFAULT,
        discovery_enabled=True,
        discovery_interval=1,
        update_enabled=False,
    )
    try:
        _LOGGER.debug("Starting discovery with IP %s", adapter_ip)
        await controller.start()
    except OSError as ex:
        _LOGGER.error("Start failed on IP %s, errno: %d", adapter_ip, ex.errno)
        return False

    try:
        async with asyncio.timeout(delay=DISCOVERY_TIMEOUT):
            while not controller.devices:
                await asyncio.sleep(delay=1)
    except TimeoutError:
        _LOGGER.debug("No devices found with IP %s", adapter_ip)

    devices_count = len(controller.devices)
    cleanup_complete: asyncio.Event = controller.cleanup()
    with suppress(TimeoutError):
        await asyncio.wait_for(cleanup_complete.wait(), 1)
    return devices_count > 0


async def _async_has_devices(hass: HomeAssistant) -> bool:
    """Return whether Govee LAN devices are discoverable."""
    source_ips = await async_get_source_ips(hass)
    results = await asyncio.gather(*[_async_discover(hass, ip) for ip in source_ips])
    return any(results)


class GoveeLocalConfigFlow(
    config_entry_flow.DiscoveryFlowHandler[bool | Any]
):
    """Official-style discovery flow with an options flow added."""

    VERSION = 1

    def __init__(self) -> None:
        super().__init__(DOMAIN, "Govee light local", _async_has_devices)

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return advanced H1270 options."""
        return GoveeLocalOptionsFlow()


config_entries.HANDLERS.register(DOMAIN)(GoveeLocalConfigFlow)


class GoveeLocalOptionsFlow(OptionsFlow):
    """Configure optional OpenAPI capabilities.

    H1270 Screen Sync is intentionally entity-driven. Its enable state,
    auto-start preference, UDP port and runtime status are exposed directly on
    each H1270 device instead of being configured through this options flow.
    """

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Configure the optional Govee Platform API key."""
        errors: dict[str, str] = {}
        current = str(self.config_entry.options.get(CONF_API_KEY, ""))

        if user_input is not None:
            key = str(user_input.get(CONF_API_KEY, "")).strip()
            if key:
                try:
                    client = GoveeOpenApiClient(
                        async_get_clientsession(self.hass), key
                    )
                    await client.async_devices()
                except GoveeOpenApiError:
                    errors["base"] = "invalid_api_key"
            if not errors:
                # Preserve non-flow internal options (including any migrated
                # Screen Sync entity settings) while changing only the API key.
                options = dict(self.config_entry.options)
                options[CONF_API_KEY] = key
                return self.async_create_entry(title="", data=options)

        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_API_KEY,
                    description={"suggested_value": current},
                ): str
            }
        )
        return self.async_show_form(
            step_id="init", data_schema=schema, errors=errors
        )
