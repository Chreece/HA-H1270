"""Small Govee OpenAPI client used only for capabilities unavailable on LAN."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import logging
from typing import Any
import uuid

from aiohttp import ClientError, ClientSession

from .const import OPENAPI_BASE

_LOGGER = logging.getLogger(__name__)


class GoveeOpenApiError(Exception):
    """Raised when the Govee Platform API call fails."""


@dataclass(slots=True)
class AdvancedEffect:
    """A dynamic scene/DIY/snapshot option."""

    label: str
    capability_type: str
    instance: str
    value: Any


@dataclass(slots=True)
class OpenApiDevice:
    """OpenAPI representation matched to one locally discovered Govee device."""

    sku: str
    device_id: str
    name: str
    capabilities: list[dict[str, Any]]
    state: dict[str, Any] = field(default_factory=dict)
    effects: dict[str, AdvancedEffect] = field(default_factory=dict)
    optimistic: dict[str, Any] = field(default_factory=dict)

    def capability(self, instance: str) -> dict[str, Any] | None:
        """Return an advertised capability by instance name."""
        return next(
            (
                capability
                for capability in self.capabilities
                if capability.get("instance") == instance
            ),
            None,
        )

    def state_value(self, instance: str, default: Any = None) -> Any:
        """Return state with optimistic fallback."""
        return self.state.get(instance, self.optimistic.get(instance, default))


def normalize_device_id(value: str | None) -> str:
    """Normalize MAC-like Govee identifiers for matching."""
    if not value:
        return ""
    return "".join(ch for ch in value.lower() if ch.isalnum())


def enum_options(capability_or_field: dict[str, Any] | None) -> list[tuple[str, Any]]:
    """Return display-name/raw-value pairs from a Govee ENUM descriptor."""
    if not capability_or_field:
        return []
    params = capability_or_field.get("parameters", capability_or_field)
    options = params.get("options")
    if not isinstance(options, list):
        return []
    result: list[tuple[str, Any]] = []
    for option in options:
        if not isinstance(option, dict) or "value" not in option:
            continue
        name = option.get("name", option["value"])
        if isinstance(name, dict):
            name = name.get("en") or name.get("key") or next(
                (value for value in name.values() if isinstance(value, str)),
                option["value"],
            )
        result.append((str(name), option["value"]))
    return result


def struct_field(
    capability: dict[str, Any] | None, field_name: str
) -> dict[str, Any] | None:
    """Return a named field from a STRUCT capability."""
    if not capability:
        return None
    fields = (capability.get("parameters") or {}).get("fields")
    if not isinstance(fields, list):
        return None
    return next(
        (
            field
            for field in fields
            if isinstance(field, dict) and field.get("fieldName") == field_name
        ),
        None,
    )


def segment_indexes(device: OpenApiDevice) -> list[int]:
    """Return all segment indexes explicitly advertised by OpenAPI."""
    indexes: set[int] = set()
    for instance in ("segmentedColorRgb", "segmentedBrightness"):
        field_desc = struct_field(device.capability(instance), "segment")
        if not field_desc:
            continue
        options = field_desc.get("options")
        if isinstance(options, list):
            for option in options:
                if isinstance(option, dict) and isinstance(option.get("value"), int):
                    indexes.add(option["value"])
        rng = field_desc.get("elementRange")
        if (
            isinstance(rng, dict)
            and isinstance(rng.get("min"), int)
            and isinstance(rng.get("max"), int)
            and rng["max"] - rng["min"] <= 4096
        ):
            indexes.update(range(rng["min"], rng["max"] + 1))
    return sorted(indexes)


class GoveeOpenApiClient:
    """Direct Home Assistant -> Govee Platform API client. No MQTT."""

    def __init__(self, session: ClientSession, api_key: str) -> None:
        self._session = session
        self._api_key = api_key

    @property
    def headers(self) -> dict[str, str]:
        """Build request headers."""
        return {
            "Govee-API-Key": self._api_key,
            "Content-Type": "application/json",
        }

    async def _request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Execute one Govee OpenAPI request."""
        try:
            async with self._session.request(
                method,
                f"{OPENAPI_BASE}{path}",
                headers=self.headers,
                json=payload,
                timeout=15,
            ) as response:
                response.raise_for_status()
                body = await response.json(content_type=None)
        except (ClientError, asyncio.TimeoutError, ValueError) as err:
            raise GoveeOpenApiError(str(err)) from err

        if body.get("code") not in (None, 200):
            raise GoveeOpenApiError(
                f"Govee API returned {body.get('code')}: "
                f"{body.get('message') or body.get('msg')}"
            )
        return body

    async def async_devices(self) -> list[dict[str, Any]]:
        """Get devices and capability descriptors."""
        body = await self._request("GET", "/user/devices")
        data = body.get("data")
        return data if isinstance(data, list) else []

    @staticmethod
    def _device_payload(sku: str, device_id: str) -> dict[str, Any]:
        return {
            "requestId": str(uuid.uuid4()),
            "payload": {"sku": sku, "device": device_id},
        }

    async def async_state(self, device: OpenApiDevice) -> dict[str, Any]:
        """Get current OpenAPI state."""
        body = await self._request(
            "POST",
            "/device/state",
            self._device_payload(device.sku, device.device_id),
        )
        return body

    async def async_scenes(
        self, device: OpenApiDevice, *, diy: bool = False
    ) -> dict[str, Any]:
        """Get the dynamic scene or DIY scene catalog."""
        path = "/device/diy-scenes" if diy else "/device/scenes"
        return await self._request(
            "POST",
            path,
            self._device_payload(device.sku, device.device_id),
        )

    async def async_control(
        self,
        device: OpenApiDevice,
        capability_type: str,
        instance: str,
        value: Any,
    ) -> None:
        """Set an advertised capability."""
        payload = self._device_payload(device.sku, device.device_id)
        payload["payload"]["capability"] = {
            "type": capability_type,
            "instance": instance,
            "value": value,
        }
        await self._request("POST", "/device/control", payload)
        device.optimistic[instance] = value


def parse_state(body: dict[str, Any]) -> dict[str, Any]:
    """Normalize a /device/state response to instance -> value."""
    payload = body.get("payload") or {}
    capabilities = payload.get("capabilities") or []
    state: dict[str, Any] = {}
    for capability in capabilities:
        if not isinstance(capability, dict):
            continue
        instance = capability.get("instance")
        if not instance:
            continue
        raw_state = capability.get("state")
        if isinstance(raw_state, dict):
            if "value" in raw_state:
                state[instance] = raw_state["value"]
            elif "status" in raw_state and len(raw_state) == 1:
                state[instance] = raw_state["status"]
        elif raw_state is not None:
            state[instance] = raw_state
        elif "value" in capability:
            state[instance] = capability["value"]
    return state


def parse_effect_response(
    body: dict[str, Any], prefix: str
) -> dict[str, AdvancedEffect]:
    """Extract dynamic effects from a scene endpoint response."""
    payload = body.get("payload") or {}
    capabilities = payload.get("capabilities") or []
    result: dict[str, AdvancedEffect] = {}
    for capability in capabilities:
        if not isinstance(capability, dict):
            continue
        capability_type = capability.get("type")
        instance = capability.get("instance")
        if not capability_type or not instance:
            continue
        for name, value in enum_options(capability):
            label = f"{prefix}: {name}"
            result[label] = AdvancedEffect(
                label=label,
                capability_type=capability_type,
                instance=instance,
                value=value,
            )
    return result
