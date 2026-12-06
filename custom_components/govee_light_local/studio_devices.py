"""Read-only Studio discovery, independent of normal light availability."""

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DEVICE_TIMEOUT, DOMAIN, H1270_SKU
from .coordinator import GoveeLocalApiCoordinator


def studio_devices(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Keep reachable lamps selectable while Draw/Screen Sync owns the lights.

    HA strips a light's custom attributes when its entity is unavailable. Use
    its registry identity and the device's last contact instead of those
    attributes, the light's power state, or the active renderer.
    """
    registry = er.async_get(hass)
    now = dt_util.naive_now()
    devices: list[dict[str, Any]] = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = getattr(entry, "runtime_data", None)
        if not isinstance(coordinator, GoveeLocalApiCoordinator):
            continue
        masters = {
            entity.unique_id: entity
            for entity in er.async_entries_for_config_entry(registry, entry.entry_id)
            if entity.domain == "light"
            and entity.platform == DOMAIN
            and not entity.disabled_by
        }
        for device in coordinator.devices:
            if device.sku.upper() != H1270_SKU:
                continue
            entity = masters.get(device.fingerprint)
            if entity is None:
                continue
            state = hass.states.get(entity.entity_id)
            name = (
                entity.name
                or (state.attributes.get("friendly_name") if state else None)
                or entity.original_name
                or H1270_SKU
            )
            draw = coordinator.h1270_draw_mode_state(device)
            screen = coordinator.h1270_razer_state(device).get("screen_sync", {})
            devices.append(
                {
                    "entity_id": entity.entity_id,
                    "name": name,
                    "available": bool(
                        coordinator.last_update_success
                        and now - device.lastseen < DEVICE_TIMEOUT
                    ),
                    "attributes": {
                        "h1270_draw_mode": draw,
                        "h1270_draw_mode_active": bool(draw.get("active")),
                        "h1270_draw_mode_lights_unavailable": bool(
                            coordinator.h1270_draw_mode_config(device)[
                                "lights_unavailable"
                            ]
                        ),
                        "h1270_screen_sync": screen,
                    },
                }
            )
    return sorted(devices, key=lambda device: (device["name"], device["entity_id"]))
