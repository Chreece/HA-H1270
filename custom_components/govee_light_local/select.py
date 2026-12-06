"""Optional OpenAPI select entities.

No H1270 local music probes are exposed in the stable local-first build.
"""

from typing import Any

from govee_local_api import GoveeDevice

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CAP_MODE, CAP_WORK_MODE, DOMAIN
from .coordinator import GoveeLocalApiCoordinator, GoveeLocalConfigEntry
from .openapi import enum_options


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: GoveeLocalConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = config_entry.runtime_data
    entities: list[SelectEntity] = []

    for local in coordinator.devices:
        advanced = coordinator.advanced(local)
        if not advanced:
            continue
        for capability in advanced.capabilities:
            if capability.get("type") in (CAP_MODE, CAP_WORK_MODE):
                options = enum_options(capability)
                if options:
                    entities.append(
                        GoveeCapabilitySelect(
                            coordinator, local, capability, options
                        )
                    )
    async_add_entities(entities)


class GoveeCapabilitySelect(
    CoordinatorEntity[GoveeLocalApiCoordinator], SelectEntity
):
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: GoveeLocalApiCoordinator,
        local_device: GoveeDevice,
        capability: dict[str, Any],
        options: list[tuple[str, Any]],
    ) -> None:
        super().__init__(coordinator)
        self._device = local_device
        self._capability = capability
        self._instance = str(capability["instance"])
        self._pairs = options
        self._attr_options = [name for name, _ in options]
        self._attr_name = self._instance
        self._attr_unique_id = (
            f"{local_device.fingerprint}_advanced_{self._instance}_select"
        )
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, local_device.fingerprint)}
        )

    @property
    def current_option(self) -> str | None:
        advanced = self.coordinator.advanced(self._device)
        if not advanced:
            return None
        raw = advanced.state_value(self._instance)
        return next((name for name, value in self._pairs if value == raw), None)

    async def async_select_option(self, option: str) -> None:
        raw = next(value for name, value in self._pairs if name == option)
        await self.coordinator.async_control_advanced(
            self._device,
            str(self._capability["type"]),
            self._instance,
            raw,
        )
        self.async_write_ha_state()
