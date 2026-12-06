"""H1270 Screen Sync binary sensors."""

from __future__ import annotations

from typing import override

from govee_local_api import GoveeDevice

from homeassistant.components.binary_sensor import BinarySensorEntity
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
    """Add Screen Sync video-presence sensors for H1270 devices."""
    coordinator = config_entry.runtime_data

    def entities_for_device(device: GoveeDevice) -> list[BinarySensorEntity]:
        if device.sku.upper() != H1270_SKU:
            return []
        return [
            H1270ScreenSyncVideoBinarySensor(coordinator, device),
            H1270RazerModeBinarySensor(coordinator, device),
        ]

    def discovery_callback(device: GoveeDevice, is_new: bool) -> bool:
        if is_new:
            async_add_entities(entities_for_device(device))
        return True

    entities: list[BinarySensorEntity] = []
    for device in coordinator.devices:
        entities.extend(entities_for_device(device))
    async_add_entities(entities)
    await coordinator.set_discovery_callback(discovery_callback)


class H1270ScreenSyncVideoBinarySensor(
    CoordinatorEntity[GoveeLocalApiCoordinator], BinarySensorEntity
):
    """Whether valid udpraw Screen Sync video is currently arriving."""

    _unrecorded_attributes = frozenset({'last_video_at', 'last_frame_age_seconds'})

    _attr_has_entity_name = True
    _attr_translation_key = "screen_sync_video"
    _attr_icon = "mdi:video-wireless"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._recorder_snapshot = RecorderSnapshot()
        self._attr_unique_id = f"{device.fingerprint}_h1270_screen_sync_video"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    @property
    @override
    def is_on(self) -> bool:
        state = self.coordinator.h1270_razer_state(self._device).get(
            "screen_sync", {}
        )
        return bool(state.get("video_active"))

    @property
    @override
    def extra_state_attributes(self) -> dict[str, object]:
        state = self.coordinator.h1270_razer_state(self._device).get(
            "screen_sync", {}
        )
        return self._recorder_snapshot.view({
            "armed": bool(state.get("armed")),
            "status": state.get("status", "stopped"),
            "last_video_at": state.get("last_video_at"),
            "last_frame_age_seconds": state.get("last_frame_age_seconds"),
        })


class H1270RazerModeBinarySensor(
    CoordinatorEntity[GoveeLocalApiCoordinator], BinarySensorEntity
):
    """Physical H1270 Razer/B1 state reported by B2 over LAN."""

    _unrecorded_attributes = frozenset({'reported_at', 'last_b2_packet_hex', 'last_commanded_at', 'screen_sync_guard_attempts'})

    _attr_has_entity_name = True
    _attr_translation_key = "razer_mode"
    _attr_icon = "mdi:razer"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._recorder_snapshot = RecorderSnapshot()
        self._attr_unique_id = f"{device.fingerprint}_h1270_razer_mode_reported"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    @property
    @override
    def is_on(self) -> bool | None:
        state = self.coordinator.h1270_razer_state(self._device)
        reported = state.get("reported_enabled")
        return bool(reported) if reported is not None else None

    @property
    @override
    def extra_state_attributes(self) -> dict[str, object]:
        state = self.coordinator.h1270_razer_state(self._device)
        screen = state.get("screen_sync", {})
        return self._recorder_snapshot.view({
            "reported_status": state.get("reported_status", "unknown"),
            "reported_at": state.get("reported_at"),
            "status_source": state.get("status_source"),
            "last_b2_packet_hex": state.get("last_b2_packet_hex"),
            "commanded_enabled": state.get("commanded_enabled"),
            "last_commanded_at": state.get("last_commanded_at"),
            "screen_sync_guard_attempts": state.get("screen_sync_guard_attempts"),
            "owner": state.get("owner"),
            "screen_sync_armed": bool(screen.get("armed")),
            "screen_sync_razer_verified_off": screen.get(
                "razer_guard_verified_off"
            ),
        })

