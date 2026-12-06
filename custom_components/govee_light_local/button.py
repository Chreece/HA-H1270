"""H1270 utility buttons."""

from __future__ import annotations

import logging
from typing import override

from govee_local_api import GoveeDevice

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, H1270_SKU
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = config_entry.runtime_data

    def entities_for_device(device: GoveeDevice) -> list[ButtonEntity]:
        if device.sku.upper() != H1270_SKU:
            return []
        return [H1270BleV2ProbeButton(coordinator, device)]

    def discovery_callback(device: GoveeDevice, is_new: bool) -> bool:
        if is_new:
            async_add_entities(entities_for_device(device))
        return True

    entities: list[ButtonEntity] = []
    for device in coordinator.devices:
        entities.extend(entities_for_device(device))
    async_add_entities(entities)
    await coordinator.set_discovery_callback(discovery_callback)


class H1270BleV2ProbeButton(
    CoordinatorEntity[GoveeLocalApiCoordinator], ButtonEntity
):
    """Refresh authenticated H1270 BLE-v2 state on demand."""

    _attr_has_entity_name = True
    _attr_translation_key = "ble_v2_probe"
    _attr_icon = "mdi:bluetooth-connect"

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        # Preserve the v8.x unique ID so existing installations migrate cleanly.
        self._attr_unique_id = f"{device.fingerprint}_h1270_ble_v2_probe"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    @override
    async def async_press(self) -> None:
        await self.coordinator.async_refresh_h1270_physical_state(
            self._device, reason="manual_button"
        )
