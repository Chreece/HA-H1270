"""Optional OpenAPI number entities.

No H1270 local music sensitivity probe is exposed in the stable build.
"""

from typing import Any

from govee_local_api import GoveeDevice

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CAP_RANGE, DOMAIN, H1270_SKU
from .h1270_live import H1270_SCREEN_SYNC_MIN_FPS, H1270_SCREEN_SYNC_MAX_FPS
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = config_entry.runtime_data

    def entities_for_device(local: GoveeDevice) -> list[NumberEntity]:
        entities: list[NumberEntity] = []
        if local.sku.upper() == H1270_SKU:
            entities.extend(
                (
                    H1270ScreenSyncUdpPortNumber(coordinator, local),
                    H1270ScreenSyncFpsNumber(coordinator, local),
                )
            )

        advanced = coordinator.advanced(local)
        if advanced:
            for capability in advanced.capabilities:
                if (
                    capability.get("type") == CAP_RANGE
                    and capability.get("instance") != "brightness"
                ):
                    rng = (capability.get("parameters") or {}).get("range")
                    if isinstance(rng, dict):
                        entities.append(
                            GoveeRangeNumber(coordinator, local, capability, rng)
                        )
        return entities

    def discovery_callback(device: GoveeDevice, is_new: bool) -> bool:
        if is_new:
            async_add_entities(entities_for_device(device))
        return True

    entities: list[NumberEntity] = []
    for local in coordinator.devices:
        entities.extend(entities_for_device(local))
    async_add_entities(entities)
    await coordinator.set_discovery_callback(discovery_callback)



class H1270ScreenSyncUdpPortNumber(
    CoordinatorEntity[GoveeLocalApiCoordinator], NumberEntity
):
    """Entity-driven UDP port used by the persistent Screen Sync listener."""

    _attr_has_entity_name = True
    _attr_translation_key = "screen_sync_udp_port"
    _attr_icon = "mdi:lan-connect"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = 1024
    _attr_native_max_value = 65535
    _attr_native_step = 1

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_h1270_screen_sync_udp_port"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    @property
    def native_value(self) -> float:
        return float(
            self.coordinator.h1270_screen_sync_config(self._device)["port"]
        )

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_h1270_screen_sync_config(
            self._device, port=int(value)
        )
        self.async_write_ha_state()


class H1270ScreenSyncFpsNumber(
    CoordinatorEntity[GoveeLocalApiCoordinator], NumberEntity
):
    """Lamp-side frame-rate cap for native Screen Sync output."""

    _attr_has_entity_name = True
    _attr_translation_key = "screen_sync_fps"
    _attr_icon = "mdi:speedometer"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_mode = NumberMode.BOX
    _attr_native_min_value = H1270_SCREEN_SYNC_MIN_FPS
    _attr_native_max_value = H1270_SCREEN_SYNC_MAX_FPS
    _attr_native_step = 1
    _attr_native_unit_of_measurement = "fps"

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        device: GoveeDevice,
    ) -> None:
        super().__init__(coordinator)
        self._device = device
        self._attr_unique_id = f"{device.fingerprint}_h1270_screen_sync_fps"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device.fingerprint)}
        )

    @property
    def native_value(self) -> float:
        return float(
            self.coordinator.h1270_screen_sync_config(self._device)["fps"]
        )

    async def async_set_native_value(self, value: float) -> None:
        await self.coordinator.async_set_h1270_screen_sync_config(
            self._device, fps=int(round(value))
        )
        self.async_write_ha_state()


class GoveeRangeNumber(
    CoordinatorEntity[GoveeLocalApiCoordinator], NumberEntity
):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        local_device: GoveeDevice,
        capability: dict[str, Any],
        rng: dict[str, Any],
    ) -> None:
        super().__init__(coordinator)
        self._device = local_device
        self._capability = capability
        self._instance = str(capability["instance"])
        self._attr_name = self._instance
        self._attr_unique_id = (
            f"{local_device.fingerprint}_advanced_{self._instance}_number"
        )
        self._attr_native_min_value = float(rng.get("min", 0))
        self._attr_native_max_value = float(rng.get("max", 100))
        self._attr_native_step = float(rng.get("precision", 1))
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, local_device.fingerprint)}
        )

    @property
    def native_value(self) -> float | None:
        advanced = self.coordinator.advanced(self._device)
        if not advanced:
            return None
        value = advanced.state_value(self._instance)
        return float(value) if isinstance(value, (int, float)) else None

    async def async_set_native_value(self, value: float) -> None:
        raw: int | float = int(value) if float(value).is_integer() else value
        await self.coordinator.async_control_advanced(
            self._device,
            str(self._capability["type"]),
            self._instance,
            raw,
        )
        self.async_write_ha_state()
