"""Switches for additional advertised Govee toggle capabilities."""

from typing import Any

from govee_local_api import GoveeDevice

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ADVANCED_TOGGLE_NAMES, CAP_TOGGLE, DOMAIN, H1270_SKU
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .openapi import enum_options

_ZONE_INSTANCES = {"mainLightToggle", "backgroundLightToggle"}


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add non-zone toggle capabilities; H1270 zones live on light platform."""
    coordinator = config_entry.runtime_data

    def entities_for_device(local: GoveeDevice) -> list[SwitchEntity]:
        entities: list[SwitchEntity] = []
        if local.sku.upper() == H1270_SKU:
            entities.extend(
                (
                    H1270ScreenSyncSwitch(coordinator, local),
                    H1270ScreenSyncAutoStartSwitch(coordinator, local),
                    H1270ScreenSyncLightsUnavailableSwitch(coordinator, local),
                    H1270DrawModeSwitch(coordinator, local),
                    H1270DrawModeLightsUnavailableSwitch(coordinator, local),
                )
            )

        advanced = coordinator.advanced(local)
        if advanced:
            for capability in advanced.capabilities:
                if capability.get("type") != CAP_TOGGLE:
                    continue
                instance = str(capability.get("instance"))
                if instance in _ZONE_INSTANCES:
                    continue
                entities.append(
                    GoveeCapabilitySwitch(coordinator, local, capability)
                )
        return entities

    def discovery_callback(device: GoveeDevice, is_new: bool) -> bool:
        if is_new:
            async_add_entities(entities_for_device(device))
        return True

    entities: list[SwitchEntity] = []
    for local in coordinator.devices:
        entities.extend(entities_for_device(local))
    async_add_entities(entities)
    await coordinator.set_discovery_callback(discovery_callback)



class _H1270ScreenSyncSwitchBase(
    CoordinatorEntity[GoveeLocalApiCoordinator], SwitchEntity
):
    """Base for entity-driven H1270 Screen Sync switches."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )


class H1270ScreenSyncSwitch(_H1270ScreenSyncSwitchBase):
    """Arm or disarm the persistent Screen Sync UDP listener."""

    _attr_translation_key = "screen_sync"
    _attr_icon = "mdi:monitor-shimmer"

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.fingerprint}_h1270_screen_sync"

    @property
    def is_on(self) -> bool:
        state = self.coordinator.h1270_razer_state(self._device).get(
            "screen_sync", {}
        )
        return bool(state.get("armed"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self.coordinator.h1270_razer_state(self._device).get(
            "screen_sync", {}
        )
        return {
            "status": state.get("status", "stopped"),
            "video_active": bool(state.get("video_active")),
            "udp_port": state.get("port") or state.get("configured_port"),
            "auto_start": bool(state.get("auto_start")),
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        if self.coordinator.h1270_draw_mode_state(self._device).get("active"):
            exited = await self.coordinator.async_exit_h1270_draw_mode(
                self._device, reason="screen_sync_switch_on"
            )
            if not exited.get("success"):
                raise HomeAssistantError(
                    f"Could not exit H1270 Draw Mode before Screen Sync: {exited}"
                )
        config = self.coordinator.h1270_screen_sync_config(self._device)
        await self.coordinator.async_start_h1270_screen_sync(
            self._device, port=int(config["port"])
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_stop_h1270_screen_sync(self._device)
        self.async_write_ha_state()


class H1270ScreenSyncAutoStartSwitch(_H1270ScreenSyncSwitchBase):
    """Persist whether Screen Sync should arm when the integration starts."""

    _attr_translation_key = "screen_sync_auto_start"
    _attr_icon = "mdi:restart"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.fingerprint}_h1270_screen_sync_auto_start"

    @property
    def is_on(self) -> bool:
        return bool(
            self.coordinator.h1270_screen_sync_config(self._device)["auto_start"]
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_h1270_screen_sync_config(
            self._device, auto_start=True
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_h1270_screen_sync_config(
            self._device, auto_start=False
        )
        self.async_write_ha_state()


class H1270ScreenSyncLightsUnavailableSwitch(_H1270ScreenSyncSwitchBase):
    """Optionally mark H1270 light entities unavailable during live video."""

    _attr_translation_key = "screen_sync_lights_unavailable"
    _attr_icon = "mdi:lightbulb-off-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = (
            f"{device.fingerprint}_h1270_screen_sync_lights_unavailable"
        )

    @property
    def is_on(self) -> bool:
        return bool(
            self.coordinator.h1270_screen_sync_config(self._device)[
                "lights_unavailable"
            ]
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_h1270_screen_sync_config(
            self._device, lights_unavailable=True
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_h1270_screen_sync_config(
            self._device, lights_unavailable=False
        )
        self.async_write_ha_state()


class H1270DrawModeSwitch(_H1270ScreenSyncSwitchBase):
    """Reflect verified Studio/A4 renderer ownership and restore normal mode."""

    _attr_translation_key = "draw_mode"
    _attr_icon = "mdi:draw"

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.fingerprint}_h1270_draw_mode"

    @property
    def is_on(self) -> bool:
        return bool(
            self.coordinator.h1270_draw_mode_state(self._device).get("active")
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return self.coordinator.h1270_draw_mode_state(self._device)

    async def async_turn_on(self, **kwargs: Any) -> None:
        # There is no evidence-backed standalone packet that means "enter draw
        # mode". Renderer ownership starts only after a verified A4 upload.
        raise HomeAssistantError(
            "Draw mode starts automatically after a verified Studio/A4 send"
        )

    async def async_turn_off(self, **kwargs: Any) -> None:
        result = await self.coordinator.async_exit_h1270_draw_mode(
            self._device, reason="draw_mode_switch_off"
        )
        if not result.get("success"):
            raise HomeAssistantError(
                f"Could not exit H1270 Draw Mode: {result.get('restore', result)}"
            )
        self.async_write_ha_state()


class H1270DrawModeLightsUnavailableSwitch(_H1270ScreenSyncSwitchBase):
    """Optionally mark all H1270 light entities unavailable during Draw Mode."""

    _attr_translation_key = "draw_mode_lights_unavailable"
    _attr_icon = "mdi:lightbulb-off-outline"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = (
            f"{device.fingerprint}_h1270_draw_mode_lights_unavailable"
        )

    @property
    def is_on(self) -> bool:
        return bool(
            self.coordinator.h1270_draw_mode_config(self._device)[
                "lights_unavailable"
            ]
        )

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_h1270_draw_mode_config(
            self._device, lights_unavailable=True
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_set_h1270_draw_mode_config(
            self._device, lights_unavailable=False
        )
        self.async_write_ha_state()


class GoveeCapabilitySwitch(
    CoordinatorEntity[GoveeLocalApiCoordinator], SwitchEntity
):
    """A non-light Govee toggle exposed by its capability descriptor."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        local_device: GoveeDevice,
        capability: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._device = local_device
        self._capability = capability
        self._instance = str(capability["instance"])
        self._attr_name = ADVANCED_TOGGLE_NAMES.get(
            self._instance,
            "".join(
                (" " + char if char.isupper() else char)
                for char in self._instance
            ).strip().title(),
        )
        self._attr_unique_id = (
            f"{local_device.fingerprint}_advanced_{self._instance}"
        )
        options = enum_options(capability)
        self._on_value = next(
            (value for name, value in options if name.lower() == "on"), 1
        )
        self._off_value = next(
            (value for name, value in options if name.lower() == "off"), 0
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, local_device.fingerprint)}
        )

    @property
    def is_on(self) -> bool | None:
        advanced = self.coordinator.advanced(self._device)
        if not advanced:
            return None
        value = advanced.state_value(self._instance)
        if value in ("", None):
            value = advanced.optimistic.get(self._instance)
        if value is None:
            return None
        return value == self._on_value or value in (1, True, "on")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.coordinator.async_control_advanced(
            self._device, CAP_TOGGLE, self._instance, self._on_value
        )
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.coordinator.async_control_advanced(
            self._device, CAP_TOGGLE, self._instance, self._off_value
        )
        self.async_write_ha_state()
