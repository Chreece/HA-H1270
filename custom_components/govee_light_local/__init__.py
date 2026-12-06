
"""The Govee Light local integration, extended for H1270."""

import asyncio
from datetime import timedelta
from contextlib import suppress
from errno import EADDRINUSE
from ipaddress import IPv4Address
import logging
from pathlib import Path
import uuid
from typing import Any

from govee_local_api.controller import LISTENING_PORT

from homeassistant.components import network
from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import ConfigEntryNotReady, HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_API_KEY,
    DOMAIN,
    H1270_SKU,
    H1270_ZONE_BACKGROUND,
    H1270_ZONE_MAIN,
)
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .studio_devices import studio_devices
from .studio import (
    CARD_FILESYSTEM_DIRNAME,
    CARD_RESOURCE_PATH,
    async_apply_canvas,
    async_apply_canvas_animation,
    async_apply_layers,
    async_apply_media,
    async_apply_preset,
    async_apply_strip_colors,
    async_apply_text,
    async_generate_llm_art,
    list_llm_entities,
)

ENTITY_PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.NUMBER,
]

BUTTON_PLATFORMS: list[Platform] = [Platform.BUTTON]
SENSOR_PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BINARY_SENSOR]

PLATFORMS: list[Platform] = [
    *BUTTON_PLATFORMS,
    *SENSOR_PLATFORMS,
    *ENTITY_PLATFORMS,
]

_LOGGER = logging.getLogger(__name__)


SERVICE_H1270_UPLOAD_IMAGE = "h1270_upload_image"
SERVICE_H1270_UPLOAD_ANIMATION = "h1270_upload_animation"
SERVICE_H1270_APPLY_PRESET = "h1270_apply_preset"
SERVICE_H1270_APPLY_CANVAS = "h1270_apply_canvas"
SERVICE_H1270_APPLY_CANVAS_ANIMATION = "h1270_apply_canvas_animation"
SERVICE_H1270_APPLY_LAYERS = "h1270_apply_layers"
SERVICE_H1270_APPLY_MEDIA = "h1270_apply_media"
SERVICE_H1270_DRAW_MODE = "h1270_draw_mode"
SERVICE_H1270_DRAW_MODE_CONFIG = "h1270_draw_mode_config"
SERVICE_H1270_SCREEN_SYNC_CONFIG = "h1270_screen_sync_config"
SERVICE_H1270_ZONE_CONTROL = "h1270_zone_control"
SERVICE_H1270_APPLY_STRIP = "h1270_apply_strip"
SERVICE_H1270_APPLY_TEXT = "h1270_apply_text"
SERVICE_H1270_GENERATE_LLM_ART = "h1270_generate_llm_art"
SERVICE_H1270_GET_LLM_ENTITIES = "h1270_get_llm_entities"
SERVICE_H1270_GET_DEVICES = "h1270_get_devices"
SERVICE_H1270_SUNRISE = "h1270_sunrise"
SERVICE_H1270_SUNSHINE = "h1270_sunshine"
SERVICE_H1270_SUNSET = "h1270_sunset"
SERVICE_H1270_STOP_SOLAR = "h1270_stop_solar"
SERVICE_H1270_RAZER_MODE = "h1270_razer_mode"
SERVICE_H1270_RAZER_FRAME = "h1270_razer_frame"
SERVICE_H1270_SCREEN_SYNC_START = "h1270_screen_sync_start"
SERVICE_H1270_SCREEN_SYNC_STOP = "h1270_screen_sync_stop"
SERVICE_H1270_SCREEN_SYNC_DIAGNOSTICS = "h1270_screen_sync_diagnostics"
# Registered compatibility aliases; intentionally omitted from services.yaml.
SERVICE_H1270_HYPERHDR_START = "h1270_hyperhdr_start"
SERVICE_H1270_HYPERHDR_STOP = "h1270_hyperhdr_stop"

EVENT_H1270_STUDIO_PROGRESS = f"{DOMAIN}_h1270_studio_progress"


async def _async_register_card_static_path(hass: HomeAssistant) -> None:
    hass.data.setdefault(DOMAIN, {})
    if hass.data[DOMAIN].get("card_static_registered"):
        return
    card_dir = Path(__file__).parent / CARD_FILESYSTEM_DIRNAME
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                "/govee_light_local",
                str(card_dir),
                cache_headers=False,
            )
        ]
    )
    hass.data[DOMAIN]["card_static_registered"] = True
    # Force-load the current Studio module globally through Home Assistant's
    # supported frontend extra-module mechanism. This makes the current card
    # win even when Lovelace still contains an old /local Studio resource.
    forced_module_url = (
        "/govee_light_local/h1270-studio-card-v1450.js"
        "?v=2026.9.15-h1270.14.50"
    )
    add_extra_js_url(hass, forced_module_url)
    hass.data[DOMAIN]["card_forced_module_url"] = forced_module_url
    _LOGGER.info(
        "Registered H1270 Studio card resource at %s and forced module %s",
        CARD_RESOURCE_PATH,
        forced_module_url,
    )


def _resolve_h1270_service_target(
    hass: HomeAssistant, entity_id: str
) -> tuple[GoveeLocalApiCoordinator, object]:
    """Resolve an H1270-owned entity to its currently loaded coordinator.

    The HA device registry is the canonical link between all entities belonging
    to one physical H1270.  Entity unique IDs/config-entry pointers can differ
    after migrations, renames, or entity recreation, so use the device
    identifier first and keep the older matching paths only as fallbacks.
    """
    entity_registry = er.async_get(hass)
    entity = entity_registry.async_get(entity_id)
    if entity is None:
        raise HomeAssistantError(
            f"{entity_id!r} is not an entity from this integration"
        )

    device_fingerprint: str | None = None
    if entity.device_id:
        device_registry = dr.async_get(hass)
        ha_device = device_registry.async_get(entity.device_id)
        if ha_device is not None:
            for domain, identifier in ha_device.identifiers:
                if domain == DOMAIN and identifier:
                    device_fingerprint = str(identifier)
                    break

    unique_id = entity.unique_id or ""
    coordinators: list[GoveeLocalApiCoordinator] = []

    # Fast path: the registry points at the active config entry.
    if entity.config_entry_id:
        config_entry = hass.config_entries.async_get_entry(entity.config_entry_id)
        if config_entry is not None and isinstance(
            config_entry.runtime_data, GoveeLocalApiCoordinator
        ):
            coordinators.append(config_entry.runtime_data)

    # Robust path: inspect every currently loaded integration entry.
    for config_entry in hass.config_entries.async_entries(DOMAIN):
        coordinator = config_entry.runtime_data
        if not isinstance(coordinator, GoveeLocalApiCoordinator):
            continue
        if coordinator not in coordinators:
            coordinators.append(coordinator)

    # Canonical match: entity -> HA device -> integration device identifier.
    if device_fingerprint:
        for coordinator in coordinators:
            for device in coordinator.devices:
                if (
                    device.sku.upper() == H1270_SKU
                    and str(device.fingerprint).casefold() == device_fingerprint.casefold()
                ):
                    _LOGGER.debug(
                        "Resolved H1270 service target %s through device registry "
                        "fingerprint %s",
                        entity_id,
                        device_fingerprint,
                    )
                    return coordinator, device

    # Compatibility fallback for old entities without a device registry link.
    for coordinator in coordinators:
        for device in coordinator.devices:
            if device.sku.upper() != H1270_SKU:
                continue
            fingerprint = str(device.fingerprint)
            if unique_id == fingerprint or unique_id.startswith(f"{fingerprint}_"):
                _LOGGER.debug(
                    "Resolved H1270 service target %s through unique-id fallback",
                    entity_id,
                )
                return coordinator, device

    if not coordinators:
        raise HomeAssistantError("Govee coordinator is not loaded")

    details = []
    if entity.device_id:
        details.append(f"device_id={entity.device_id}")
    if device_fingerprint:
        details.append(f"fingerprint={device_fingerprint}")
    if unique_id:
        details.append(f"unique_id={unique_id}")
    suffix = f" ({', '.join(details)})" if details else ""
    raise HomeAssistantError(
        f"{entity_id!r} does not belong to a loaded H1270 device{suffix}"
    )


def _duration_to_seconds(value: object) -> float:
    """Accept HA duration selector dict, timedelta, number, or HH:MM:SS."""
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        return (
            float(value.get("days", 0) or 0) * 86400
            + float(value.get("hours", 0) or 0) * 3600
            + float(value.get("minutes", 0) or 0) * 60
            + float(value.get("seconds", 0) or 0)
            + float(value.get("milliseconds", 0) or 0) / 1000
        )
    if isinstance(value, str):
        text = value.strip()
        try:
            return float(text)
        except ValueError:
            pass
        parts = text.split(":")
        if 1 <= len(parts) <= 3:
            try:
                numbers = [float(part) for part in parts]
            except ValueError as err:
                raise HomeAssistantError(
                    f"Invalid duration {value!r}"
                ) from err
            while len(numbers) < 3:
                numbers.insert(0, 0.0)
            hours, minutes, seconds = numbers
            return hours * 3600 + minutes * 60 + seconds
    raise HomeAssistantError(f"Invalid duration {value!r}")


def _parse_live_rgb_colors(values: object) -> tuple[tuple[int, int, int], ...]:
    if not isinstance(values, list) or not values:
        raise HomeAssistantError("colors must be a non-empty list")
    parsed: list[tuple[int, int, int]] = []
    for value in values:
        if isinstance(value, str):
            raw = value.strip().lstrip("#")
            if len(raw) != 6:
                raise HomeAssistantError(f"invalid RGB color {value!r}")
            try:
                parsed.append(
                    (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))
                )
            except ValueError as err:
                raise HomeAssistantError(f"invalid RGB color {value!r}") from err
            continue
        if isinstance(value, (list, tuple)) and len(value) == 3:
            try:
                rgb = tuple(int(component) for component in value)
            except (TypeError, ValueError) as err:
                raise HomeAssistantError(f"invalid RGB color {value!r}") from err
            if any(component < 0 or component > 255 for component in rgb):
                raise HomeAssistantError(f"invalid RGB color {value!r}")
            parsed.append(rgb)  # type: ignore[arg-type]
            continue
        raise HomeAssistantError(f"invalid RGB color {value!r}")
    if len(parsed) > 14:
        raise HomeAssistantError("H1270 Razer live frames support at most 14 colors")
    return tuple(parsed)


async def _async_register_h1270_services(hass: HomeAssistant) -> None:
    if hass.services.has_service(DOMAIN, SERVICE_H1270_UPLOAD_IMAGE):
        return

    async def get_devices(call: ServiceCall) -> dict[str, Any]:
        """List Studio targets using live device connectivity, without writes."""
        return {"devices": studio_devices(hass)}

    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_GET_DEVICES,
        get_devices,
        supports_response=SupportsResponse.ONLY,
    )

    async def mark_draw_mode(
        coordinator: GoveeLocalApiCoordinator,
        device: Any,
        result: dict[str, Any],
        *,
        source: str,
        target_zone: str,
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        """Track A4 renderer ownership only after authenticated lamp ACKs."""
        if result.get("success"):
            result["draw_mode"] = await coordinator.async_enter_h1270_draw_mode(
                device,
                source=source,
                target_zone=target_zone,
                result=result,
                operation_id=operation_id,
            )
        return result

    async def start_solar(
        call: ServiceCall, effect: str
    ) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        duration_seconds = _duration_to_seconds(
            call.data.get("duration", {"minutes": 30})
        )
        target_zone = str(call.data.get("target_zone") or "both")
        coordinator, device = _resolve_h1270_service_target(
            hass, entity_id
        )
        return await coordinator.async_start_h1270_solar_effect(
            device,
            effect=effect,
            duration_seconds=duration_seconds,
            target_zone=target_zone,
        )

    async def sunrise(call: ServiceCall) -> dict[str, object]:
        return await start_solar(call, "sunrise")

    async def sunshine(call: ServiceCall) -> dict[str, object]:
        # Alias matching the requested wording; behavior is sunrise/wake-up.
        return await start_solar(call, "sunrise")

    async def sunset(call: ServiceCall) -> dict[str, object]:
        return await start_solar(call, "sunset")

    async def stop_solar(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        coordinator, device = _resolve_h1270_service_target(
            hass, entity_id
        )
        return await coordinator.async_stop_h1270_solar_effect(device)

    async def upload_image(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        path = str(call.data.get("path") or "")
        aux_path_value = call.data.get("aux_path")
        aux_path = str(aux_path_value) if aux_path_value else None
        target_zone = str(call.data.get("target_zone") or "main")
        if not entity_id or not path:
            raise HomeAssistantError("entity_id and path are required")
        coordinator, device = _resolve_h1270_service_target(
            hass, entity_id
        )
        result = await coordinator.async_h1270_upload_static_file(
            device,
            path=path,
            aux_path=aux_path,
            target_zone=target_zone,
            primary_brightness=int(call.data.get("primary_brightness", 100)),
            aux_effect=int(call.data.get("aux_effect", 4)),
            aux_speed=int(call.data.get("aux_speed", 76)),
            aux_brightness=int(call.data.get("aux_brightness", 100)),
            aux_cycle_ms=int(call.data.get("aux_cycle_ms", 10_000)),
        )
        if not result.get("success"):
            raise HomeAssistantError(
                f"H1270 static upload failed: {result.get('error', result)}"
            )
        return await mark_draw_mode(
            coordinator, device, result, source="upload_image", target_zone=target_zone
        )

    async def upload_animation(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        directory = str(call.data.get("directory") or "")
        target_zone = str(call.data.get("target_zone") or "main")
        if not entity_id or not directory:
            raise HomeAssistantError("entity_id and directory are required")
        coordinator, device = _resolve_h1270_service_target(
            hass, entity_id
        )
        result = await coordinator.async_h1270_upload_animation_directory(
            device,
            directory=directory,
            target_zone=target_zone,
        )
        if not result.get("success"):
            raise HomeAssistantError(
                f"H1270 animation upload failed: {result.get('error', result)}"
            )
        return await mark_draw_mode(
            coordinator, device, result, source="upload_animation", target_zone=target_zone
        )

    async def apply_preset(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        preset_id = str(call.data.get("preset_id") or "")
        target_zone = str(call.data.get("target_zone") or "main")
        if not entity_id or not preset_id:
            raise HomeAssistantError("entity_id and preset_id are required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        result = await async_apply_preset(
            coordinator,
            device,
            preset_id=preset_id,
            target_zone=target_zone,
        )
        return await mark_draw_mode(
            coordinator, device, result, source="studio_preset", target_zone=target_zone
        )

    async def apply_canvas(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        data_url = str(call.data.get("data_url") or "")
        target_zone = str(call.data.get("target_zone") or "main")
        name = str(call.data.get("name") or "drawing")
        preblank = bool(call.data.get("preblank", True))
        if not entity_id or not data_url:
            raise HomeAssistantError("entity_id and data_url are required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        result = await async_apply_canvas(
            coordinator,
            device,
            data_url=data_url,
            target_zone=target_zone,
            name=name,
            preblank=preblank,
        )
        return await mark_draw_mode(
            coordinator, device, result, source="studio_canvas", target_zone=target_zone
        )

    async def apply_canvas_animation(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        frames = list(call.data.get("frames") or [])
        target_zone = str(call.data.get("target_zone") or "main")
        name = str(call.data.get("name") or "drawing-animation")
        if not entity_id or not frames:
            raise HomeAssistantError("entity_id and frames are required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        result = await async_apply_canvas_animation(
            coordinator,
            device,
            frames=frames,
            target_zone=target_zone,
            name=name,
        )
        return await mark_draw_mode(
            coordinator,
            device,
            result,
            source="studio_frames",
            target_zone=target_zone,
        )

    async def apply_layers(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        primary_data_url = call.data.get("primary_data_url")
        aux_data_url = call.data.get("aux_data_url")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        if not primary_data_url and not aux_data_url:
            raise HomeAssistantError(
                "primary_data_url or aux_data_url is required"
            )
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        operation_id = str(call.data.get("operation_id") or uuid.uuid4().hex)

        def progress(
            stage: str,
            percent: int,
            message: str,
            details: dict[str, object] | None = None,
        ) -> None:
            event_data: dict[str, object] = {
                "operation_id": operation_id,
                "entity_id": entity_id,
                "stage": stage,
                "percent": max(0, min(100, int(percent))),
                "message": message,
            }
            if details:
                event_data.update(details)
            hass.bus.async_fire(EVENT_H1270_STUDIO_PROGRESS, event_data)

        progress("queued", 1, "Studio scene upload queued", None)
        result = await async_apply_layers(
            coordinator,
            device,
            primary_data_url=(
                str(primary_data_url) if primary_data_url else None
            ),
            aux_data_url=str(aux_data_url) if aux_data_url else None,
            target_zone=str(call.data.get("target_zone") or "both"),
            primary_brightness=int(call.data.get("primary_brightness", 100)),
            aux_effect=int(call.data.get("aux_effect", 4)),
            aux_speed=int(call.data.get("aux_speed", 76)),
            aux_brightness=int(call.data.get("aux_brightness", 100)),
            aux_cycle_ms=int(call.data.get("aux_cycle_ms", 10_000)),
            name=str(call.data.get("name") or "scene"),
            preblank=bool(call.data.get("preblank", True)),
            progress_cb=progress,
        )
        result["operation_id"] = operation_id
        return await mark_draw_mode(
            coordinator,
            device,
            result,
            source="studio_layers",
            target_zone=str(call.data.get("target_zone") or "both"),
            operation_id=operation_id,
        )

    async def apply_media(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        media_data_url = str(call.data.get("media_data_url") or "")
        target_zone = str(call.data.get("target_zone") or "both")
        if not entity_id or not media_data_url:
            raise HomeAssistantError("entity_id and media_data_url are required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        result = await async_apply_media(
            coordinator,
            device,
            media_data_url=media_data_url,
            target_zone=target_zone,
            name=str(call.data.get("name") or "uploaded-media"),
            fit=str(call.data.get("fit") or "contain"),
            preblank=bool(call.data.get("preblank", True)),
        )
        return await mark_draw_mode(
            coordinator,
            device,
            result,
            source="studio_media",
            target_zone=target_zone,
        )

    async def draw_mode(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        if "enabled" not in call.data:
            return coordinator.h1270_draw_mode_state(device)
        enabled = bool(call.data.get("enabled"))
        if enabled:
            if coordinator.h1270_draw_mode_state(device).get("active"):
                return coordinator.h1270_draw_mode_state(device)
            raise HomeAssistantError(
                "Draw mode starts automatically after a verified Studio/A4 send"
            )
        return await coordinator.async_exit_h1270_draw_mode(
            device, reason="studio_draw_mode_exit"
        )

    async def draw_mode_config(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        if "lights_unavailable" not in call.data:
            return coordinator.h1270_draw_mode_config(device)
        return await coordinator.async_set_h1270_draw_mode_config(
            device, lights_unavailable=bool(call.data.get("lights_unavailable"))
        )

    async def zone_control(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        zone_name = str(call.data.get("zone") or "main").lower()
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        zone_map = {
            "main": H1270_ZONE_MAIN,
            "background": H1270_ZONE_BACKGROUND,
        }
        if zone_name not in zone_map:
            raise HomeAssistantError("zone must be main or background")
        zone = zone_map[zone_name]
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)

        enabled = call.data.get("enabled") if "enabled" in call.data else None
        if enabled is False:
            transport = await coordinator.async_set_h1270_zone(device, zone, False)
            return {
                "success": True,
                "zone": zone_name,
                "enabled": False,
                "power_transport": transport,
            }

        rgb_value = call.data.get("rgb")
        rgb = None
        if rgb_value is not None:
            parsed = _parse_live_rgb_colors([rgb_value])
            rgb = parsed[0]
        brightness = (
            int(call.data["brightness"])
            if call.data.get("brightness") is not None
            else None
        )
        color_temp_kelvin = (
            int(call.data["color_temp_kelvin"])
            if call.data.get("color_temp_kelvin") is not None
            else None
        )
        if (
            enabled is True
            and brightness is None
            and rgb is None
            and color_temp_kelvin is None
        ):
            transport = await coordinator.async_set_h1270_zone(device, zone, True)
            return {
                "success": True,
                "zone": zone_name,
                "enabled": True,
                "power_transport": transport,
            }
        if (
            enabled is None
            and brightness is None
            and rgb is None
            and color_temp_kelvin is None
        ):
            raise HomeAssistantError(
                "enabled, brightness, rgb or color_temp_kelvin is required"
            )
        result = await coordinator.async_h1270_set_zone_light(
            device,
            zone,
            brightness=brightness,
            rgb=rgb,
            color_temp_kelvin=color_temp_kelvin,
        )
        result["zone_name"] = zone_name
        result["enabled"] = True
        return result

    async def apply_strip(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        strip_colors = list(call.data.get("strip_colors") or [])
        live_update = bool(call.data.get("live_update", False))
        if not entity_id or len(strip_colors) != 12:
            raise HomeAssistantError(
                "entity_id and exactly 12 strip_colors are required"
            )
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        return await async_apply_strip_colors(
            coordinator,
            device,
            strip_colors=strip_colors,
            live_update=live_update,
        )

    async def apply_text(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        text = str(call.data.get("text") or "")
        if not entity_id or not text:
            raise HomeAssistantError("entity_id and text are required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        target_zone = str(call.data.get("target_zone") or "main")
        result = await async_apply_text(
            coordinator,
            device,
            text=text,
            target_zone=target_zone,
            mode=str(call.data.get("mode") or "static"),
            font=str(call.data.get("font") or "pixel_5x7"),
            scale=int(call.data.get("scale") or 1),
            style=str(call.data.get("style") or "normal"),
            text_color=str(call.data.get("text_color") or "#FFFFFF"),
            background_color=str(
                call.data.get("background_color") or "#000000"
            ),
            alignment=str(call.data.get("alignment") or "center"),
            scroll_direction=str(
                call.data.get("scroll_direction") or "left"
            ),
            scroll_speed=str(call.data.get("scroll_speed") or "normal"),
            scroll_seconds=(
                float(call.data["scroll_seconds"])
                if call.data.get("scroll_seconds") is not None
                else None
            ),
            letter_spacing=int(call.data.get("letter_spacing") or 1),
        )
        return await mark_draw_mode(
            coordinator, device, result, source="studio_text", target_zone=target_zone
        )

    async def generate_llm_art(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        prompt = str(call.data.get("prompt") or "")
        llm_entity_value = call.data.get("llm_entity")
        llm_entity = str(llm_entity_value) if llm_entity_value else None
        target_zone = str(call.data.get("target_zone") or "both")
        animated = bool(call.data.get("animated", False))
        try:
            frame_count = int(call.data.get("frame_count", 6))
        except (TypeError, ValueError):
            frame_count = 6
        if not entity_id or not prompt:
            raise HomeAssistantError("entity_id and prompt are required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        result = await async_generate_llm_art(
            hass,
            coordinator,
            device,
            prompt=prompt,
            llm_entity=llm_entity,
            target_zone=target_zone,
            animated=animated,
            frame_count=frame_count,
        )
        return await mark_draw_mode(
            coordinator, device, result, source="studio_ai", target_zone=target_zone
        )

    async def razer_mode(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        enabled = bool(call.data.get("enabled", True))
        preblank = call.data.get("preblank")
        force = bool(call.data.get("force", False))
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        if enabled and coordinator.h1270_razer_state(device).get("screen_sync", {}).get("armed"):
            await coordinator.async_stop_h1270_screen_sync(device)
        result = await coordinator.async_h1270_set_razer_mode(
            device,
            enabled,
            preblank=None if preblank is None else bool(preblank),
            force=force,
        )
        if not result.get("success"):
            raise HomeAssistantError(
                f"H1270 Razer mode failed: {result.get('error', result)}"
            )
        return result

    async def razer_frame(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        colors = _parse_live_rgb_colors(call.data.get("colors"))
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        if coordinator.h1270_razer_state(device).get("screen_sync", {}).get("armed"):
            await coordinator.async_stop_h1270_screen_sync(device)
        result = await coordinator.async_h1270_send_razer_colors(
            device, colors, source=str(call.data.get("source") or "service")
        )
        if not result.get("success"):
            raise HomeAssistantError(
                f"H1270 Razer frame failed: {result.get('error', result)}"
            )
        return result

    async def screen_sync_start(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        if coordinator.h1270_draw_mode_state(device).get("active"):
            exited = await coordinator.async_exit_h1270_draw_mode(
                device, reason="screen_sync_start"
            )
            if not exited.get("success"):
                raise HomeAssistantError(
                    f"Could not exit Draw Mode before Screen Sync: {exited}"
                )
        configured = coordinator.h1270_screen_sync_config(device)
        raw_port = call.data.get("port")
        port = int(configured["port"] if raw_port is None else raw_port)
        try:
            result = await coordinator.async_start_h1270_screen_sync(
                device, port=port
            )
            # Services and Studio remain compatibility/control surfaces, but
            # the port entity is authoritative for persistent configuration.
            await coordinator.async_set_h1270_screen_sync_config(
                device, port=port
            )
        except OSError as err:
            raise HomeAssistantError(
                f"Could not bind Screen Sync UDP port {port}: {err}"
            ) from err
        if not result.get("success"):
            raise HomeAssistantError(
                f"H1270 Screen Sync start failed: {result.get('error', result)}"
            )
        return result

    async def screen_sync_stop(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        return await coordinator.async_stop_h1270_screen_sync(device)

    async def screen_sync_config(call: ServiceCall) -> dict[str, object]:
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        if not any(
            key in call.data
            for key in ("auto_start", "port", "fps", "lights_unavailable")
        ):
            return coordinator.h1270_screen_sync_config(device)
        return await coordinator.async_set_h1270_screen_sync_config(
            device,
            auto_start=(
                bool(call.data.get("auto_start"))
                if "auto_start" in call.data
                else None
            ),
            port=int(call.data["port"]) if "port" in call.data else None,
            fps=int(call.data["fps"]) if "fps" in call.data else None,
            lights_unavailable=(
                bool(call.data.get("lights_unavailable"))
                if "lights_unavailable" in call.data
                else None
            ),
        )

    async def screen_sync_diagnostics(call: ServiceCall) -> dict[str, object]:
        """Return live Screen Sync counters without publishing HA states."""
        entity_id = str(call.data.get("entity_id") or "")
        if not entity_id:
            raise HomeAssistantError("entity_id is required")
        coordinator, device = _resolve_h1270_service_target(hass, entity_id)
        screen = coordinator.h1270_razer_state(device).get("screen_sync", {})
        return dict(screen)

    async def get_llm_entities(call: ServiceCall) -> dict[str, object]:
        return {
            "entities": list_llm_entities(hass),
            "preferred_ai_task_available": hass.services.has_service(
                "ai_task", "generate_data"
            ),
            "ai_image_action_available": hass.services.has_service(
                "ai_task", "generate_image"
            ),
            "mode": "text_llm_pixel_code_and_optional_ai_image",
            "card_resource": CARD_RESOURCE_PATH,
        }

    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_SUNRISE,
        sunrise,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_SUNSHINE,
        sunshine,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_SUNSET,
        sunset,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_STOP_SOLAR,
        stop_solar,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_UPLOAD_IMAGE,
        upload_image,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_UPLOAD_ANIMATION,
        upload_animation,
        supports_response=SupportsResponse.OPTIONAL,
    )
    # Studio handlers return useful status/metadata. OPTIONAL allows both
    # ordinary action calls and card calls that request response data.
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_APPLY_PRESET,
        apply_preset,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_APPLY_CANVAS,
        apply_canvas,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_APPLY_CANVAS_ANIMATION,
        apply_canvas_animation,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_APPLY_LAYERS,
        apply_layers,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_APPLY_MEDIA,
        apply_media,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_DRAW_MODE,
        draw_mode,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_DRAW_MODE_CONFIG,
        draw_mode_config,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_ZONE_CONTROL,
        zone_control,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_APPLY_STRIP,
        apply_strip,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_APPLY_TEXT,
        apply_text,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_GENERATE_LLM_ART,
        generate_llm_art,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_RAZER_MODE,
        razer_mode,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_RAZER_FRAME,
        razer_frame,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_SCREEN_SYNC_START,
        screen_sync_start,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_SCREEN_SYNC_STOP,
        screen_sync_stop,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_SCREEN_SYNC_CONFIG,
        screen_sync_config,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_SCREEN_SYNC_DIAGNOSTICS,
        screen_sync_diagnostics,
        supports_response=SupportsResponse.ONLY,
    )
    # Backward-compatible aliases for existing automations/scripts. They are
    # deliberately not described in services.yaml, so the visible UI exposes
    # only the generic Screen Sync actions.
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_HYPERHDR_START,
        screen_sync_start,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_HYPERHDR_STOP,
        screen_sync_stop,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_H1270_GET_LLM_ENTITIES,
        get_llm_entities,
        supports_response=SupportsResponse.ONLY,
    )



async def async_setup_entry(
    hass: HomeAssistant, entry: GoveeLocalConfigEntry
) -> bool:
    """Set up Govee light local from a config entry."""
    await _async_register_card_static_path(hass)
    source_ips = await async_get_source_ips(hass)
    _LOGGER.debug("Enabled source IPs: %s", source_ips)
    coordinator = GoveeLocalApiCoordinator(
        hass=hass, config_entry=entry, source_ips=source_ips
    )

    async def await_cleanup() -> None:
        cleanup_complete_events: list[asyncio.Event] = coordinator.cleanup()
        with suppress(TimeoutError):
            await asyncio.gather(
                *[
                    asyncio.wait_for(cleanup_complete_event.wait(), 1)
                    for cleanup_complete_event in cleanup_complete_events
                ]
            )

    entry.async_on_unload(await_cleanup)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    try:
        await coordinator.start()
    except OSError as ex:
        if ex.errno != EADDRINUSE:
            _LOGGER.error("Start failed, errno: %d", ex.errno)
            return False
        _LOGGER.error("Port %s already in use", LISTENING_PORT)
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="port_in_use",
            translation_placeholders={"port": LISTENING_PORT},
        ) from ex

    await coordinator.async_config_entry_first_refresh()

    if not coordinator.devices:
        _LOGGER.info(
            "No Govee LAN devices are currently online; keeping discovery active "
            "so devices can appear without reloading the integration"
        )

    await coordinator.async_sync_initial_states()
    await coordinator.async_setup_openapi()
    await coordinator.async_restore_h1270_screen_sync()

    _remove_legacy_h1270_zone_switches(hass, coordinator)
    _remove_v5_experimental_entities(hass, coordinator)

    entry.runtime_data = coordinator
    await _async_register_h1270_services(hass)
    _remove_h1270_protocol_lab_entities(hass, entry.entry_id)

    _LOGGER.info(
        "Forwarding Govee entity platforms: %s",
        [platform.value for platform in ENTITY_PLATFORMS],
    )
    await hass.config_entries.async_forward_entry_setups(
        entry, ENTITY_PLATFORMS
    )

    _LOGGER.info(
        "Forwarding Govee diagnostic button platform separately: %s",
        [platform.value for platform in BUTTON_PLATFORMS],
    )
    await hass.config_entries.async_forward_entry_setups(
        entry, BUTTON_PLATFORMS
    )
    _LOGGER.info("Finished forwarding Govee diagnostic button platform")

    _LOGGER.info(
        "Forwarding Govee H1270 diagnostic sensor platform separately: %s",
        [platform.value for platform in SENSOR_PLATFORMS],
    )
    await hass.config_entries.async_forward_entry_setups(
        entry, SENSOR_PLATFORMS
    )
    _LOGGER.info("Finished forwarding Govee H1270 diagnostic sensor platform")
    return True


def _remove_legacy_h1270_zone_switches(
    hass: HomeAssistant, coordinator: GoveeLocalApiCoordinator
) -> None:
    registry = er.async_get(hass)
    for device in coordinator.devices:
        if device.sku.upper() != H1270_SKU:
            continue
        for zone in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND):
            unique_id = f"{device.fingerprint}_h1270_zone_{zone}"
            entity_id = registry.async_get_entity_id(
                "switch", DOMAIN, unique_id
            )
            if entity_id:
                _LOGGER.info(
                    "Migrating legacy H1270 zone switch %s to light entity",
                    entity_id,
                )
                registry.async_remove(entity_id)


def _remove_v5_experimental_entities(
    hass: HomeAssistant, coordinator: GoveeLocalApiCoordinator
) -> None:
    """Remove unsafe v5 music probe entities from the registry."""
    registry = er.async_get(hass)
    for device in coordinator.devices:
        if device.sku.upper() != H1270_SKU:
            continue
        stale = (
            ("select", f"{device.fingerprint}_h1270_local_music_mode"),
            ("number", f"{device.fingerprint}_h1270_local_music_sensitivity"),
        )
        for platform, unique_id in stale:
            entity_id = registry.async_get_entity_id(
                platform, DOMAIN, unique_id
            )
            if entity_id:
                _LOGGER.info(
                    "Removing v5 experimental H1270 entity %s",
                    entity_id,
                )
                registry.async_remove(entity_id)


def _remove_h1270_protocol_lab_entities(
    hass: HomeAssistant, config_entry_id: str
) -> None:
    """Remove obsolete H1270 protocol-lab buttons from the entity registry.

    Preserve the stable BLE refresh button, whose unique ID intentionally
    remains the one introduced by the earlier read-only probe builds.
    """
    registry = er.async_get(hass)
    keep_suffix = "_h1270_ble_v2_probe"

    for entity in list(
        er.async_entries_for_config_entry(registry, config_entry_id)
    ):
        unique_id = entity.unique_id or ""
        if (
            entity.domain == "button"
            and "_h1270_" in unique_id
            and not unique_id.endswith(keep_suffix)
        ):
            _LOGGER.info(
                "Removing obsolete H1270 protocol-lab button %s",
                entity.entity_id,
            )
            registry.async_remove(entity.entity_id)


async def _async_update_listener(
    hass: HomeAssistant, entry: GoveeLocalConfigEntry
) -> None:
    """Reload only when the optional advanced API key changes.

    Screen Sync entities persist their settings inside config-entry options as
    an implementation detail. Those entity writes must not reload the whole
    integration or tear down an active UDP listener.
    """
    coordinator = entry.runtime_data
    if isinstance(coordinator, GoveeLocalApiCoordinator):
        configured_key = str(entry.options.get(CONF_API_KEY, "")).strip()
        if configured_key == coordinator.configured_api_key:
            return
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: GoveeLocalConfigEntry
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_get_source_ips(hass: HomeAssistant) -> set[str]:
    """Get enabled IPv4 source IPs used by LAN discovery."""
    source_ips = await network.async_get_enabled_source_ips(hass)
    return {
        str(source_ip)
        for source_ip in source_ips
        if isinstance(source_ip, IPv4Address)
    }
