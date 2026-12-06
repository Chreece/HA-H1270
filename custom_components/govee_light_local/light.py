"""Govee local light entities, including H1270's two physical zones."""

import logging
from typing import Any, override

from govee_local_api import GoveeDevice, GoveeLightFeatures

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_RGB_COLOR,
    ColorMode,
    LightEntity,
    LightEntityFeature,
    filter_supported_color_modes,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from .const import (
    CAP_SEGMENT,
    DEVICE_TIMEOUT,
    DOMAIN,
    H1270_SKU,
    H1270_ZONE_BACKGROUND,
    H1270_ZONE_MAIN,
    MANUFACTURER,
    MAX_SEGMENT_ENTITIES,
)
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .h1270_aggregate import (
    H1270_BACKGROUND_LED_WEIGHT,
    H1270_BACKGROUND_SECTION_COUNT,
    H1270_BACKGROUND_SECTION_LED_WEIGHT,
    H1270_MAIN_LED_WEIGHT,
    H1270_TOTAL_LED_WEIGHT,
)
from .h1270_effects import (
    H1270_EFFECT_CATEGORIES,
    H1270_EFFECT_NAMES,
)
from .h1270_matrix_builder import (
    H1270_ACTIVE_PIXEL_COUNT,
    H1270_AUX_CYCLE_MAX_MS,
    H1270_AUX_CYCLE_MIN_MS,
    H1270_AUX_EFFECT_NAMES,
    H1270_AUX_VISIBLE_SPEED_MAX,
    H1270_HALO_PIXEL_COUNT,
    H1270_MASKED_COORDINATE_COUNT,
)
from .openapi import OpenApiDevice, segment_indexes
from .recorder_snapshot import RecorderSnapshot

_LOGGER = logging.getLogger(__name__)
_NONE_SCENE = "none"


def _device_info(device: GoveeDevice) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, device.fingerprint)},
        name=device.sku,
        manufacturer=MANUFACTURER,
        model_id=device.sku,
        serial_number=device.fingerprint,
        configuration_url=f"http://{device.ip}",
    )


def _brightness_to_ha(device: GoveeDevice) -> int:
    return int((device.brightness / 100.0) * 255.0)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = config_entry.runtime_data
    added_segments: set[str] = set()

    # Production migration: remove only experimental H1270 RGB entities from
    # v8.6-v9.0. Stable Main/Background zone unique IDs are deliberately kept.
    registry = er.async_get(hass)
    for entry in list(
        er.async_entries_for_config_entry(registry, config_entry.entry_id)
    ):
        unique_id = entry.unique_id or ""
        if (
            entry.domain == "light"
            and "_h1270_segment_test_" in unique_id
        ):
            _LOGGER.info(
                "Removing obsolete H1270 protocol-lab light %s",
                entry.entity_id,
            )
            registry.async_remove(entry.entity_id)


    def entities_for_device(device: GoveeDevice) -> list[LightEntity]:
        entities: list[LightEntity] = [GoveeLight(coordinator, device)]

        if device.sku.upper() == H1270_SKU:
            entities.extend(
                [
                    GoveeH1270ZoneLight(
                        coordinator,
                        device,
                        H1270_ZONE_MAIN,
                        "Main light",
                    ),
                    GoveeH1270ZoneLight(
                        coordinator,
                        device,
                        H1270_ZONE_BACKGROUND,
                        "Background light",
                    ),
                ]
            )

            # Physical mapping proven on the user's H1270:
            # bit 11 = top, bit 0 = upper-right, then clockwise.
            clock_names = (
                "Background section 1 · 1 o'clock",
                "Background section 2 · 2 o'clock",
                "Background section 3 · 3 o'clock",
                "Background section 4 · 4 o'clock",
                "Background section 5 · 5 o'clock",
                "Background section 6 · 6 o'clock",
                "Background section 7 · 7 o'clock",
                "Background section 8 · 8 o'clock",
                "Background section 9 · 9 o'clock",
                "Background section 10 · 10 o'clock",
                "Background section 11 · 11 o'clock",
                "Background section 12 · top",
            )
            entities.extend(
                GoveeH1270BackgroundSectionLight(
                    coordinator, device, index, clock_names[index]
                )
                for index in range(12)
            )

        # API-only segmented entities remain dormant unless an API key is
        # explicitly configured later.
        advanced = coordinator.advanced(device)
        if advanced:
            indexes = segment_indexes(advanced)
            if len(indexes) <= MAX_SEGMENT_ENTITIES:
                for index in indexes:
                    unique = f"{device.fingerprint}:segment:{index}"
                    if unique not in added_segments:
                        added_segments.add(unique)
                        entities.append(
                            GoveeAdvancedSegmentLight(
                                coordinator, device, advanced, index
                            )
                        )
            elif indexes:
                _LOGGER.warning(
                    "%s advertises %d segments; refusing to create hundreds "
                    "of HA entities for the H1270 matrix",
                    device.sku,
                    len(indexes),
                )
        return entities

    def discovery_callback(device: GoveeDevice, is_new: bool) -> bool:
        if is_new:
            async_add_entities(entities_for_device(device))
        return True

    all_entities: list[LightEntity] = []
    for device in coordinator.devices:
        all_entities.extend(entities_for_device(device))
    async_add_entities(all_entities)
    await coordinator.set_discovery_callback(discovery_callback)


class GoveeLight(CoordinatorEntity[GoveeLocalApiCoordinator], LightEntity):
    """Whole-fixture/master H1270 light."""

    # Full nested protocol diagnostics are available live, not useful history.
    _unrecorded_attributes = frozenset({"h1270_screen_sync", "h1270_razer_state"})
    _attr_translation_key = "govee_light"
    _attr_has_entity_name = True
    _attr_name = None
    _attr_supported_color_modes: set[ColorMode]
    _fixed_color_mode: ColorMode | None = None
    _attr_supported_features: LightEntityFeature = LightEntityFeature(0)

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = device.fingerprint
        self._recorder_snapshot = RecorderSnapshot()

        capabilities = device.capabilities
        color_modes = {ColorMode.ONOFF}
        effects: list[str] = []

        if capabilities:
            if GoveeLightFeatures.COLOR_RGB & capabilities.features:
                color_modes.add(ColorMode.RGB)
            if GoveeLightFeatures.COLOR_KELVIN_TEMPERATURE & capabilities.features:
                color_modes.add(ColorMode.COLOR_TEMP)
                self._attr_max_color_temp_kelvin = 9000
                self._attr_min_color_temp_kelvin = 2000
            if GoveeLightFeatures.BRIGHTNESS & capabilities.features:
                color_modes.add(ColorMode.BRIGHTNESS)
            if (
                GoveeLightFeatures.SCENES & capabilities.features
                and capabilities.scenes
            ):
                effects.extend(capabilities.scenes.keys())

        if device.sku.upper() == H1270_SKU:
            effects.extend(H1270_EFFECT_NAMES)
            self._attr_min_color_temp_kelvin = 2700
            self._attr_max_color_temp_kelvin = 6500

        # Only API effects are exposed if the user explicitly adds an API key.
        effects.extend(coordinator.advanced_effects(device))
        if effects:
            self._attr_supported_features = LightEntityFeature.EFFECT
            self._attr_effect_list = [_NONE_SCENE, *dict.fromkeys(effects)]

        self._attr_supported_color_modes = filter_supported_color_modes(color_modes)
        if len(self._attr_supported_color_modes) == 1:
            self._fixed_color_mode = next(iter(self._attr_supported_color_modes))

        self._attr_device_info = _device_info(device)

    @property
    @override
    def available(self) -> bool:
        if self._device.sku.upper() == H1270_SKU:
            if self.coordinator.h1270_draw_mode_marks_lights_unavailable(
                self._device
            ):
                return False
            if self.coordinator.h1270_screen_sync_marks_lights_unavailable(
                self._device
            ):
                return False
            if self.coordinator.h1270_screen_sync_keeps_lights_available(
                self._device
            ):
                return True
        if not super().available:
            return False
        return dt_util.utcnow() - self._device.lastseen < DEVICE_TIMEOUT

    @property
    @override
    def is_on(self) -> bool:
        if self._device.sku.upper() == H1270_SKU:
            return self.coordinator.h1270_merged_display_power_state(self._device)
        return self._device.on

    @property
    @override
    def brightness(self) -> int:
        if self._device.sku.upper() == H1270_SKU:
            state = self.coordinator.h1270_merged_visual_state(self._device)
            level = float(
                state.get("aggregation_brightness_exact", state["brightness"])
            )
            return round(level * 255 / 100)
        return _brightness_to_ha(self._device)

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        if self._device.sku.upper() == H1270_SKU:
            state = self.coordinator.h1270_merged_visual_state(self._device)
            return (
                int(state["color_temp_kelvin"])
                if state.get("color_mode") == "color_temp"
                else None
            )
        return self._device.temperature_color

    @property
    @override
    def rgb_color(self) -> tuple[int, int, int] | None:
        if self._device.sku.upper() == H1270_SKU:
            state = self.coordinator.h1270_merged_visual_state(self._device)
            return (
                tuple(int(value) for value in state["rgb"])
                if state.get("color_mode") == "rgb"
                else None
            )
        return self._device.rgb_color

    @property
    @override
    def color_mode(self) -> ColorMode:
        if self._device.sku.upper() == H1270_SKU:
            state = self.coordinator.h1270_merged_visual_state(self._device)
            return (
                ColorMode.COLOR_TEMP
                if state.get("color_mode") == "color_temp"
                else ColorMode.RGB
            )
        if self._fixed_color_mode:
            return self._fixed_color_mode
        if self._device.temperature_color and self._device.temperature_color > 0:
            return ColorMode.COLOR_TEMP
        return ColorMode.RGB

    @property
    @override
    def effect(self) -> str | None:
        if self._device.sku.upper() != H1270_SKU:
            return None
        return self.coordinator.h1270_active_effect(
            self._device, "both"
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._device.sku.upper() != H1270_SKU:
            return None
        merged_state = self.coordinator.h1270_merged_visual_state(self._device)
        razer = self._recorder_snapshot.view(
            self.coordinator.h1270_razer_state(self._device)
        )
        return {
            "h1270_aggregation_model": merged_state.get("aggregation_model"),
            "h1270_aggregation_basis": "physical_led_count",
            "h1270_main_led_weight": merged_state.get("main_led_weight"),
            "h1270_background_led_weight": merged_state.get("background_led_weight"),
            "h1270_total_led_weight": merged_state.get("total_led_weight"),
            "h1270_effective_brightness_percent_exact": merged_state.get(
                "aggregation_brightness_exact"
            ),
            "h1270_effect_count": len(H1270_EFFECT_NAMES),
            "h1270_effect_categories": list(H1270_EFFECT_CATEGORIES),
            "h1270_effect_scope": "both",
            "h1270_active_main_effect": (
                self.coordinator.h1270_active_effect(
                    self._device, "main"
                )
            ),
            "h1270_active_background_effect": (
                self.coordinator.h1270_active_effect(
                    self._device, "background"
                )
            ),
            "h1270_effect_transport": "local_authenticated_ble_v2_a4",
            "h1270_matrix_transport": "authenticated_ble_v2_a4",
            "h1270_matrix_main_pixels": H1270_ACTIVE_PIXEL_COUNT,
            "h1270_matrix_halo_pixels": H1270_HALO_PIXEL_COUNT,
            "h1270_matrix_masked_coordinates": H1270_MASKED_COORDINATE_COUNT,
            "h1270_matrix_compositor": (
                "aux_nonblack_over_primary_black_passthrough"
            ),
            "h1270_draw_mode": self.coordinator.h1270_draw_mode_state(
                self._device
            ),
            "h1270_draw_mode_active": bool(
                self.coordinator.h1270_draw_mode_state(self._device).get("active")
            ),
            "h1270_draw_mode_lights_unavailable": bool(
                self.coordinator.h1270_draw_mode_config(self._device)[
                    "lights_unavailable"
                ]
            ),
            "h1270_aux_effects": dict(H1270_AUX_EFFECT_NAMES),
            "h1270_aux_speed_range": [0, H1270_AUX_VISIBLE_SPEED_MAX],
            "h1270_aux_speed_100": "special_no_visible_aux",
            "h1270_aux_cycle_ms_range": [
                H1270_AUX_CYCLE_MIN_MS,
                H1270_AUX_CYCLE_MAX_MS,
            ],
            "h1270_lan_background_sections": 12,
            "h1270_razer_background_regions": 11,
            "h1270_razer_main_regions": 0,
            "h1270_razer_unverified_slots": 2,
            "h1270_screen_sync": razer.get("screen_sync", {}),
            "h1270_razer_state": razer,
        }

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        # Screen Sync owns H1270 visual output while fresh video is arriving.
        # Home Assistant integrations such as Adaptive Lighting frequently use
        # light.turn_on with brightness/CCT kwargs; forwarding those normal LAN
        # writes makes the physical H1270 leave Razer mode.  Keep power control
        # working, but suppress visual kwargs until Screen Sync loses video or
        # is disarmed.
        if (
            self._device.sku.upper() == H1270_SKU
            and self.coordinator.h1270_screen_sync_blocks_visual_writes(
                self._device
            )
        ):
            # During active Screen Sync, a visual light.turn_on (brightness,
            # CCT, RGB, effect) is ownership noise, not a power request. This is
            # how Adaptive Lighting refreshes a light and it must never turn an
            # intentionally-off zone/fixture back on. A pure power-only turn_on
            # (no kwargs) remains allowed so the user can wake the lamp while
            # Screen Sync is waiting for it.
            if kwargs:
                self.coordinator._record_h1270_suppressed_visual_write(
                    self._device, "master_visual_turn_on", dict(kwargs)
                )
                self.async_write_ha_state()
                return
            if not self.coordinator.h1270_screen_sync_effective_lamp_on(
                self._device
            ):
                await self.coordinator.turn_on(self._device)
            self.async_write_ha_state()
            return

        # A merged light.turn_on is a broadcast power request even when the
        # fixture is already partially lit. Make Main, Halo and all 12 section
        # entities ON first; subsequent kwargs then broadcast only the requested
        # visual attribute(s).
        if (
            self._device.sku.upper() == H1270_SKU
            and not self.coordinator.h1270_all_children_on(self._device)
        ):
            await self.coordinator.turn_on(self._device)

        if ATTR_BRIGHTNESS in kwargs:
            brightness = int((float(kwargs[ATTR_BRIGHTNESS]) / 255.0) * 100.0)
            await self.coordinator.set_brightness(self._device, brightness)

        if ATTR_RGB_COLOR in kwargs:
            red, green, blue = kwargs[ATTR_RGB_COLOR]
            await self.coordinator.set_rgb_color(self._device, red, green, blue)
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            await self.coordinator.set_temperature(
                self._device, int(kwargs[ATTR_COLOR_TEMP_KELVIN])
            )
        elif ATTR_EFFECT in kwargs:
            effect = str(kwargs[ATTR_EFFECT])
            if self._device.sku.upper() == H1270_SKU:
                if effect == _NONE_SCENE:
                    await self.coordinator.async_clear_h1270_effect(
                        self._device, "both"
                    )
                elif effect in H1270_EFFECT_NAMES:
                    result = await (
                        self.coordinator.async_h1270_apply_effect(
                            self._device,
                            effect,
                            target_zone="both",
                        )
                    )
                    if not result.get("success"):
                        _LOGGER.warning(
                            "H1270 master effect failed %s: %s",
                            effect,
                            result,
                        )
                    self.async_write_ha_state()
                    return

            if (
                self._device.capabilities
                and self._device.capabilities.scenes
                and effect in self._device.capabilities.scenes
            ):
                await self.coordinator.set_scene(
                    self._device, effect
                )
            else:
                advanced = self.coordinator.advanced_effects(
                    self._device
                ).get(effect)
                if advanced is not None:
                    await self.coordinator.async_control_advanced(
                        self._device,
                        advanced.capability_type,
                        advanced.instance,
                        advanced.value,
                    )

        if (
            self._device.sku.upper() == H1270_SKU
            and ATTR_EFFECT not in kwargs
            and kwargs
        ):
            await self.coordinator.async_clear_h1270_effect(
                self._device, "both"
            )

        if self._device.sku.upper() != H1270_SKU and (not self.is_on or not kwargs):
            await self.coordinator.turn_on(self._device)
        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        if (
            self._device.sku.upper() == H1270_SKU
            and not self.coordinator.h1270_screen_sync_blocks_visual_writes(
                self._device
            )
        ):
            await self.coordinator.async_stop_h1270_solar_effect(self._device)
        await self.coordinator.turn_off(self._device)
        self.async_write_ha_state()

    @override
    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        # The first HA state write happens AFTER async_added_to_hass.
        # HA also runs async_on_remove callbacks if that initial write fails.
        # Register cleanup here, rather than only in async_will_remove_from_hass.
        self.async_on_remove(self._remove_device_callback)
        self._device.set_update_callback(self._update_callback)

    @callback
    def _remove_device_callback(self) -> None:
        # A stale entity must not unsubscribe a replacement that already owns
        # this device's single upstream callback.
        if self._device.update_callback == self._update_callback:
            self._device.set_update_callback(None)

    @callback
    def _update_callback(self, device: GoveeDevice) -> None:
        if (
            self.hass is not None
            and self.entity_id is not None
            and device is self._device
            and device.update_callback == self._update_callback
        ):
            self.async_write_ha_state()


class GoveeH1270ZoneLight(
    CoordinatorEntity[GoveeLocalApiCoordinator], LightEntity
):
    """One independently retained H1270 physical light zone."""

    _attr_has_entity_name = True
    _attr_supported_color_modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
    _attr_min_color_temp_kelvin = 2700
    _attr_max_color_temp_kelvin = 6500

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
        zone: int,
        name: str,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._zone = zone
        self._attr_name = name
        self._attr_unique_id = f"{device.fingerprint}_h1270_zone_{zone}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )
        self._attr_supported_features = LightEntityFeature.EFFECT
        self._attr_effect_list = [_NONE_SCENE, *H1270_EFFECT_NAMES]

    @property
    @override
    def available(self) -> bool:
        if self.coordinator.h1270_draw_mode_marks_lights_unavailable(
            self._device
        ):
            return False
        if self.coordinator.h1270_screen_sync_marks_lights_unavailable(
            self._device
        ):
            return False
        if self.coordinator.h1270_screen_sync_keeps_lights_available(
            self._device
        ):
            return True
        if not super().available:
            return False
        if dt_util.utcnow() - self._device.lastseen >= DEVICE_TIMEOUT:
            return False
        return self.coordinator.h1270_zone_state_available(
            self._device, self._zone
        )

    @property
    @override
    def is_on(self) -> bool:
        if self._zone == H1270_ZONE_BACKGROUND:
            return self.coordinator.h1270_background_display_on(self._device)
        return self.coordinator.h1270_main_display_on(self._device)

    @property
    @override
    def brightness(self) -> int:
        state = (
            self.coordinator.h1270_background_aggregate_state(self._device)
            if self._zone == H1270_ZONE_BACKGROUND
            else self.coordinator.h1270_zone_visual_state(self._device, self._zone)
        )
        level = float(
            state.get("aggregation_brightness_exact", state["brightness"])
        )
        return round(level * 255 / 100)

    @property
    @override
    def rgb_color(self) -> tuple[int, int, int] | None:
        state = (
            self.coordinator.h1270_background_aggregate_state(self._device)
            if self._zone == H1270_ZONE_BACKGROUND
            else self.coordinator.h1270_zone_visual_state(self._device, self._zone)
        )
        return tuple(state["rgb"]) if state["color_mode"] == "rgb" else None

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        state = (
            self.coordinator.h1270_background_aggregate_state(self._device)
            if self._zone == H1270_ZONE_BACKGROUND
            else self.coordinator.h1270_zone_visual_state(self._device, self._zone)
        )
        return (
            int(state["color_temp_kelvin"])
            if state["color_mode"] == "color_temp"
            else None
        )

    @property
    @override
    def color_mode(self) -> ColorMode:
        state = (
            self.coordinator.h1270_background_aggregate_state(self._device)
            if self._zone == H1270_ZONE_BACKGROUND
            else self.coordinator.h1270_zone_visual_state(self._device, self._zone)
        )
        return (
            ColorMode.COLOR_TEMP
            if state.get("color_mode") == "color_temp"
            else ColorMode.RGB
        )

    @property
    @override
    def effect(self) -> str | None:
        target = (
            "main"
            if self._zone == H1270_ZONE_MAIN
            else "background"
        )
        return self.coordinator.h1270_active_effect(
            self._device, target
        )

    @property
    @override
    def assumed_state(self) -> bool:
        return False

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = (
            self.coordinator.h1270_background_aggregate_state(self._device)
            if self._zone == H1270_ZONE_BACKGROUND
            else self.coordinator.h1270_zone_visual_state(self._device, self._zone)
        )
        return {
            "zone": (
                "main"
                if self._zone == H1270_ZONE_MAIN
                else "background"
            ),
            "zone_state_source": self.coordinator.zone_source(
                self._device, self._zone
            ),
            "zone_display_state_source": self.coordinator.h1270_zone_display_source(
                self._device, self._zone
            ),
            "zone_power_pending": self.coordinator.h1270_zone_pending_state(
                self._device, self._zone
            ),
            "visual_state_source": state.get("source"),
            "color_is_representative": not state.get("sections_uniform", True),
            "aggregation_model": (
                state.get("aggregation_model")
                if self._zone == H1270_ZONE_BACKGROUND
                else "main_physical_led_weight"
            ),
            "aggregation_basis": "physical_led_count",
            "physical_led_weight": (
                H1270_MAIN_LED_WEIGHT
                if self._zone == H1270_ZONE_MAIN
                else H1270_BACKGROUND_LED_WEIGHT
            ),
            "section_led_weight": (
                H1270_BACKGROUND_SECTION_LED_WEIGHT
                if self._zone == H1270_ZONE_BACKGROUND
                else None
            ),
            "effective_brightness_percent_exact": state.get(
                "aggregation_brightness_exact", state.get("brightness")
            ),
            "power_transport": "local_lan_33_30",
            "rgb_transport": "lan_ptreal_33_05_15_01_ble_v2_fallback",
            "brightness_strategy": "native_segment_15_02",
            "cct_strategy": "native_segment_15_01_kelvin",
            "physical_state_transport": "authenticated_ac03_034130a5",
            "color_temp_rendering": (
                state.get("color_temp_rendering")
                if state.get("color_mode") == "color_temp"
                else None
            ),
            "native_master_ceiling_percent": 100,
            "zone_command_intent_separate_from_physical_state": True,
            "zone_power_acknowledgement": "none_lan_udp",
            "zone_power_redundant_writes": 3,
            "h1270_effect_count": len(H1270_EFFECT_NAMES),
            "h1270_effect_categories": list(H1270_EFFECT_CATEGORIES),
            "h1270_effect_scope": (
                "main"
                if self._zone == H1270_ZONE_MAIN
                else "background"
            ),
            "h1270_effect_transport": "local_authenticated_ble_v2_a4",
            "h1270_matrix_transport": "authenticated_ble_v2_a4",
            "h1270_matrix_main_pixels": H1270_ACTIVE_PIXEL_COUNT,
            "h1270_matrix_halo_pixels": H1270_HALO_PIXEL_COUNT,
            "h1270_matrix_masked_coordinates": H1270_MASKED_COORDINATE_COUNT,
            "h1270_matrix_compositor": (
                "aux_nonblack_over_primary_black_passthrough"
            ),
            "h1270_aux_effects": dict(H1270_AUX_EFFECT_NAMES),
            "h1270_aux_speed_range": [0, H1270_AUX_VISIBLE_SPEED_MAX],
            "h1270_aux_speed_100": "special_no_visible_aux",
            "h1270_aux_cycle_ms_range": [
                H1270_AUX_CYCLE_MIN_MS,
                H1270_AUX_CYCLE_MAX_MS,
            ],
            "h1270_lan_background_sections": 12,
            "h1270_razer_background_regions": 11,
            "h1270_razer_main_regions": 0,
            "h1270_razer_unverified_slots": 2,
        }

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        if ATTR_EFFECT in kwargs:
            effect = str(kwargs[ATTR_EFFECT])
            target = (
                "main"
                if self._zone == H1270_ZONE_MAIN
                else "background"
            )

            if effect != _NONE_SCENE and ATTR_BRIGHTNESS in kwargs:
                brightness_pct = max(
                    1,
                    round(
                        float(kwargs[ATTR_BRIGHTNESS])
                        * 100
                        / 255
                    ),
                )
                await self.coordinator.async_h1270_set_zone_light(
                    self._device,
                    self._zone,
                    brightness=brightness_pct,
                )

            if effect == _NONE_SCENE:
                await self.coordinator.async_clear_h1270_effect(
                    self._device, target
                )
            elif effect in H1270_EFFECT_NAMES:
                result = await (
                    self.coordinator.async_h1270_apply_effect(
                        self._device,
                        effect,
                        target_zone=target,
                    )
                )
                if not result.get("success"):
                    _LOGGER.warning(
                        "H1270 %s effect failed %s: %s",
                        target,
                        effect,
                        result,
                    )
                self.async_write_ha_state()
                return

        brightness_pct: int | None = None
        if ATTR_BRIGHTNESS in kwargs:
            brightness_pct = max(
                1, round(float(kwargs[ATTR_BRIGHTNESS]) * 100 / 255)
            )

        rgb: tuple[int, int, int] | None = None
        color_temp: int | None = None
        if ATTR_RGB_COLOR in kwargs:
            rgb = tuple(int(value) for value in kwargs[ATTR_RGB_COLOR])
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            color_temp = int(kwargs[ATTR_COLOR_TEMP_KELVIN])

        # Without explicit visual attributes, the coordinator sends only this
        # zone's power command. The lamp retains its own appearance.
        result = await self.coordinator.async_h1270_set_zone_light(
            self._device,
            self._zone,
            brightness=brightness_pct,
            rgb=rgb,
            color_temp_kelvin=color_temp,
        )
        if not result.get("success"):
            _LOGGER.warning(
                "H1270 zone light command failed for %s zone=%d: %s",
                self._device.fingerprint,
                self._zone,
                result,
            )
        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        if not self.coordinator.h1270_screen_sync_blocks_visual_writes(
            self._device
        ):
            await self.coordinator.async_stop_h1270_solar_effect(self._device)
        await self.coordinator.async_set_h1270_zone(
            self._device, self._zone, False
        )
        self.async_write_ha_state()


class GoveeH1270BackgroundSectionLight(
    CoordinatorEntity[GoveeLocalApiCoordinator], LightEntity
):
    """One of the twelve independently addressable H1270 Halo sections."""

    _attr_has_entity_name = True
    _attr_supported_color_modes = {ColorMode.RGB, ColorMode.COLOR_TEMP}
    _attr_min_color_temp_kelvin = 2700
    _attr_max_color_temp_kelvin = 6500

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
        section: int,
        name: str,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._section = section
        self._attr_name = name
        self._attr_unique_id = (
            f"{device.fingerprint}_h1270_background_section_{section}"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    @property
    @override
    def available(self) -> bool:
        if self.coordinator.h1270_draw_mode_marks_lights_unavailable(
            self._device
        ):
            return False
        if self.coordinator.h1270_screen_sync_marks_lights_unavailable(
            self._device
        ):
            return False
        if self.coordinator.h1270_screen_sync_keeps_lights_available(
            self._device
        ):
            return True
        if not super().available:
            return False
        if dt_util.utcnow() - self._device.lastseen >= DEVICE_TIMEOUT:
            return False
        return (
            self.coordinator.h1270_zone_state_available(
                self._device, H1270_ZONE_BACKGROUND
            )
            and self.coordinator.h1270_section_visual_state_available(self._device)
        )

    @property
    @override
    def is_on(self) -> bool:
        state = self.coordinator.h1270_background_section_visual_state(
            self._device, self._section
        )
        return bool(
            int(state["brightness"]) > 0
            and any(state["rgb"])
            and self.coordinator.h1270_zone_display_state(
                self._device, H1270_ZONE_BACKGROUND
            )
        )

    @property
    @override
    def brightness(self) -> int:
        state = self.coordinator.h1270_background_section_visual_state(
            self._device, self._section
        )
        return round(int(state["brightness"]) * 255 / 100)

    @property
    @override
    def color_mode(self) -> ColorMode:
        state = self.coordinator.h1270_background_section_visual_state(
            self._device, self._section
        )
        return (
            ColorMode.COLOR_TEMP
            if state.get("color_mode") == "color_temp"
            else ColorMode.RGB
        )

    @property
    @override
    def rgb_color(self) -> tuple[int, int, int] | None:
        state = self.coordinator.h1270_background_section_visual_state(
            self._device, self._section
        )
        return tuple(state["rgb"]) if state.get("color_mode") == "rgb" else None

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        state = self.coordinator.h1270_background_section_visual_state(
            self._device, self._section
        )
        return (
            int(state["color_temp_kelvin"])
            if state.get("color_mode") == "color_temp"
            else None
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        clock = {
            0: "1 o'clock",
            1: "2 o'clock",
            2: "3 o'clock",
            3: "4 o'clock",
            4: "5 o'clock",
            5: "6 o'clock",
            6: "7 o'clock",
            7: "8 o'clock",
            8: "9 o'clock",
            9: "10 o'clock",
            10: "11 o'clock",
            11: "12 o'clock / top",
        }[self._section]
        state = self.coordinator.h1270_background_section_visual_state(
            self._device, self._section
        )
        return {
            "section_index": self._section,
            "segment_mask_hex": f"{1 << self._section:04x}",
            "physical_position": clock,
            "mapping_direction": "clockwise",
            "state_source": state["source"],
            "physical_state_transport": "authenticated_ac03_a5_level_rgb",
            "per_section_rgb_supported": True,
            "per_section_brightness_supported": True,
            "per_section_color_temperature_supported": True,
            "brightness_transport": "33_05_15_02_single_bit_mask_govee_home_captured",
            "cct_transport": "33_05_15_01_native_kelvin_single_bit_mask_govee_home_captured",
            "native_master_ceiling_percent": 100,
            "aggregation_basis": "physical_led_count",
            "physical_led_weight": H1270_BACKGROUND_SECTION_LED_WEIGHT,
            "background_weight_percent": 100 / H1270_BACKGROUND_SECTION_COUNT,
            "whole_lamp_weight_percent": (
                100 * H1270_BACKGROUND_SECTION_LED_WEIGHT / H1270_TOTAL_LED_WEIGHT
            ),
        }

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        state = self.coordinator.h1270_background_section_visual_state(
            self._device, self._section
        )
        brightness_pct: int | None = None
        if ATTR_BRIGHTNESS in kwargs:
            brightness_pct = max(
                1, round(float(kwargs[ATTR_BRIGHTNESS]) * 100 / 255)
            )

        rgb: tuple[int, int, int] | None = None
        color_temp: int | None = None
        if ATTR_RGB_COLOR in kwargs:
            rgb = tuple(int(value) for value in kwargs[ATTR_RGB_COLOR])
        elif ATTR_COLOR_TEMP_KELVIN in kwargs:
            color_temp = int(kwargs[ATTR_COLOR_TEMP_KELVIN])
        else:
            currently_visible = bool(
                int(state["brightness"]) > 0
                and any(state["rgb"])
                and self.coordinator.zone_state(
                    self._device, H1270_ZONE_BACKGROUND
                )
            )
            # A brightness-only update on an already-visible section must not
            # switch color mode. Turning an OFF section on restores its retained
            # mode/color so a level-only command cannot leave it black.
            if not currently_visible or brightness_pct is None:
                if state.get("color_mode") == "color_temp":
                    color_temp = int(state.get("color_temp_kelvin") or 4000)
                else:
                    restore_rgb = (
                        state["rgb"]
                        if any(state["rgb"])
                        else state["last_nonblack_rgb"]
                    )
                    rgb = tuple(int(value) for value in restore_rgb)

        if self.coordinator.h1270_screen_sync_blocks_visual_writes(self._device):
            self.coordinator._record_h1270_suppressed_visual_write(
                self._device,
                f"background_section_{self._section}_visual",
                {
                    "rgb": list(rgb) if rgb is not None else None,
                    "brightness": brightness_pct,
                    "color_temp_kelvin": color_temp,
                    "requested_on": True,
                },
            )
            self.async_write_ha_state()
            return

        result = await self.coordinator.async_h1270_set_background_section(
            self._device,
            self._section,
            rgb,
            brightness=brightness_pct,
            color_temp_kelvin=color_temp,
        )
        if not result.get("success"):
            _LOGGER.warning(
                "H1270 Halo section %d command failed: %s",
                self._section,
                result,
            )
        self.async_write_ha_state()

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        if self.coordinator.h1270_screen_sync_blocks_visual_writes(self._device):
            self.coordinator._record_h1270_suppressed_visual_write(
                self._device,
                f"background_section_{self._section}_visual",
                {"rgb": [0, 0, 0], "requested_on": False},
            )
            self.async_write_ha_state()
            return
        result = await self.coordinator.async_h1270_set_background_section(
            self._device, self._section, (0, 0, 0)
        )
        if not result.get("success"):
            _LOGGER.warning(
                "H1270 Halo section %d OFF failed: %s", self._section, result
            )
        self.async_write_ha_state()


class GoveeAdvancedSegmentLight(
    CoordinatorEntity[GoveeLocalApiCoordinator], LightEntity
):
    """One API-advertised segment, only present after explicit API setup."""

    _attr_has_entity_name = True
    _attr_supported_color_modes = {ColorMode.RGB}
    _attr_assumed_state = True

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        local_device: GoveeDevice,
        advanced: OpenApiDevice,
        index: int,
    ) -> None:
        super().__init__(coordinator)
        self._device = local_device
        self._advanced = advanced
        self._index = index
        self._attr_name = f"Segment {index + 1}"
        self._attr_unique_id = f"{local_device.fingerprint}_segment_{index}"
        self._rgb = (255, 255, 255)
        self._brightness_pct = 100
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, local_device.fingerprint)}
        )

    @property
    def is_on(self) -> bool:
        return self._brightness_pct > 0

    @property
    def color_mode(self) -> ColorMode:
        return ColorMode.RGB

    @property
    def rgb_color(self) -> tuple[int, int, int]:
        return self._rgb

    @property
    def brightness(self) -> int:
        return round(self._brightness_pct * 255 / 100)

    @staticmethod
    def _rgb_int(rgb: tuple[int, int, int]) -> int:
        return (rgb[0] << 16) | (rgb[1] << 8) | rgb[2]

    async def async_turn_on(self, **kwargs: Any) -> None:
        if ATTR_RGB_COLOR in kwargs and self._advanced.capability("segmentedColorRgb"):
            self._rgb = tuple(kwargs[ATTR_RGB_COLOR])
            await self.coordinator.async_control_advanced(
                self._device,
                CAP_SEGMENT,
                "segmentedColorRgb",
                {"segment": [self._index], "rgb": self._rgb_int(self._rgb)},
            )

        if ATTR_BRIGHTNESS in kwargs and self._advanced.capability(
            "segmentedBrightness"
        ):
            self._brightness_pct = round(kwargs[ATTR_BRIGHTNESS] * 100 / 255)
            await self.coordinator.async_control_advanced(
                self._device,
                CAP_SEGMENT,
                "segmentedBrightness",
                {
                    "segment": [self._index],
                    "brightness": self._brightness_pct,
                },
            )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        self._brightness_pct = 0
        if self._advanced.capability("segmentedBrightness"):
            await self.coordinator.async_control_advanced(
                self._device,
                CAP_SEGMENT,
                "segmentedBrightness",
                {"segment": [self._index], "brightness": 0},
            )
        self.async_write_ha_state()
