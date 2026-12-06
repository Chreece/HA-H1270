"""Diagnostic H1270 BLE-v2 sensors."""

from __future__ import annotations

from typing import Any, override

from govee_local_api import GoveeDevice

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, H1270_SKU
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .recorder_snapshot import RecorderSnapshot


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = config_entry.runtime_data

    def entities_for_device(device: GoveeDevice) -> list[SensorEntity]:
        if device.sku.upper() != H1270_SKU:
            return []
        return [
            H1270RenderModeSensor(coordinator, device),
            H1270ScreenSyncStatusSensor(coordinator, device),
            H1270ScreenSyncSourceSensor(coordinator, device),
        ]

    def discovery_callback(device: GoveeDevice, is_new: bool) -> bool:
        if is_new:
            async_add_entities(entities_for_device(device))
        return True

    entities: list[SensorEntity] = []
    for device in coordinator.devices:
        entities.extend(entities_for_device(device))
    async_add_entities(entities)
    await coordinator.set_discovery_callback(discovery_callback)


class _H1270ScreenSyncSensorBase(
    CoordinatorEntity[GoveeLocalApiCoordinator], SensorEntity
):
    """Base for H1270 Screen Sync runtime sensors."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._recorder_snapshot = RecorderSnapshot()
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    def _screen_state(self) -> dict[str, Any]:
        return self.coordinator.h1270_razer_state(self._device).get(
            "screen_sync", {}
        )


class H1270ScreenSyncStatusSensor(_H1270ScreenSyncSensorBase):
    """Expose the Screen Sync state machine as an HA sensor."""

    _unrecorded_attributes = frozenset({'received_frames', 'output_frames', 'coalesced_frames', 'dropped_invalid', 'last_frame_age_seconds', 'last_main_rgb', 'last_ring_nonblack_regions'})

    _attr_translation_key = "screen_sync_status"
    _attr_icon = "mdi:monitor-dashboard"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = [
        "stopped",
        "waiting_for_video",
        "waiting_for_lamp",
        "receiving_video",
        "starting",
        "error",
    ]

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.fingerprint}_h1270_screen_sync_status"

    @property
    @override
    def native_value(self) -> str:
        return str(self._screen_state().get("status", "stopped"))

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self._screen_state()
        return self._recorder_snapshot.view({
            "armed": bool(state.get("armed")),
            "video_active": bool(state.get("video_active")),
            "udp_port": state.get("port") or state.get("configured_port"),
            "auto_start": bool(state.get("auto_start")),
            "received_frames": state.get("received_frames", 0),
            "output_frames": state.get("output_frames", 0),
            "coalesced_frames": state.get("coalesced_frames", 0),
            "target_fps": state.get("target_fps") or state.get("configured_fps"),
            "dropped_invalid": state.get("dropped_invalid", 0),
            "last_frame_age_seconds": state.get("last_frame_age_seconds"),
            "last_main_rgb": state.get("last_main_rgb"),
            "last_ring_nonblack_regions": state.get("last_ring_nonblack_regions"),
            "zones_asserted": state.get("zones_asserted"),
            "zone_prepare_transports": state.get("zone_prepare_transports"),
            "auto_powered_by_screen_sync": bool(
                state.get("auto_powered_by_screen_sync")
            ),
            "power_before_video": state.get("power_before_video"),
            "auto_powered_on_at": state.get("auto_powered_on_at"),
            "auto_powered_off_at": state.get("auto_powered_off_at"),
            "auto_power_release_reason": state.get("auto_power_release_reason"),
            "last_error": state.get("last_error"),
        })


class H1270ScreenSyncSourceSensor(_H1270ScreenSyncSensorBase):
    """Expose the most recent valid udpraw source address."""

    _unrecorded_attributes = frozenset({'last_video_at'})

    _attr_translation_key = "screen_sync_source"
    _attr_icon = "mdi:video-input-component"

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator, device)
        self._attr_unique_id = f"{device.fingerprint}_h1270_screen_sync_source"

    @property
    @override
    def native_value(self) -> str | None:
        source = self._screen_state().get("last_source")
        if not isinstance(source, (list, tuple)) or not source:
            return None
        if len(source) >= 2:
            return f"{source[0]}:{source[1]}"
        return str(source[0])

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        state = self._screen_state()
        source = state.get("last_source")
        attrs: dict[str, Any] = {
            "video_active": bool(state.get("video_active")),
            "last_video_at": state.get("last_video_at"),
        }
        if isinstance(source, (list, tuple)) and source:
            attrs["source_ip"] = source[0]
            if len(source) >= 2:
                attrs["source_port"] = source[1]
        return self._recorder_snapshot.view(attrs)


class H1270RenderModeSensor(
    CoordinatorEntity[GoveeLocalApiCoordinator], SensorEntity
):
    """Latest render mode returned by the manual authenticated BLE probe."""

    _attr_has_entity_name = True
    _attr_translation_key = "render_mode"
    _attr_icon = "mdi:animation"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_h1270_render_mode"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    @property
    @override
    def native_value(self) -> str | None:
        info = self.coordinator.h1270_render_mode_info(self._device)
        return info["render_mode"] if info else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.coordinator.h1270_render_mode_info(self._device)
        if not info:
            return {
                "source": "no_current_renderer_evidence",
                "automatic_polling": False,
            }
        attrs: dict[str, Any] = {
            "source": info.get("source", "unknown"),
            "automatic_polling": False,
            "observed_as": info.get("observed_as"),
            "mapping_basis": info.get("mapping_basis"),
            "verified_physical": info.get("verified_physical", False),
        }
        for key in (
            "mode_code_hex",
            "subtype_hex",
            "parameter_hex",
            "xor_checksum_valid",
            "raw_hex",
        ):
            if key in info:
                attrs["raw_aa05_hex" if key == "raw_hex" else key] = info[key]
        return attrs
