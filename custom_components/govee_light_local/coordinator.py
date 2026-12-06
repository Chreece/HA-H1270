"""Coordinator for Govee light local, extended safely for H1270."""

from __future__ import annotations

import asyncio
from io import BytesIO
import base64
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import struct
from typing import Any, override

from PIL import Image

from govee_local_api import GoveeController, GoveeDevice
from govee_local_api.light_capabilities import (
    GOVEE_LIGHT_CAPABILITIES,
    create_with_capabilities,
)
from govee_local_api.message import GoveeMessage, PtRealMessage, ScanResponse, StatusMessage
from govee_local_api.protocol import GoveeControllerProtocol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util.color import color_temperature_to_rgb

from .const import (
    CAP_TOGGLE,
    CONF_API_KEY,
    CONF_DISCOVERY_INTERVAL_DEFAULT,
    CONF_LISTENING_PORT_DEFAULT,
    CONF_MULTICAST_ADDRESS_DEFAULT,
    CONF_TARGET_PORT_DEFAULT,
    CONF_H1270_SCREEN_SYNC,
    CONF_H1270_DRAW_MODE,
    CONF_DRAW_MODE_LIGHTS_UNAVAILABLE,
    CONF_SCREEN_SYNC_AUTO_START,
    CONF_SCREEN_SYNC_PORT,
    CONF_SCREEN_SYNC_FPS,
    CONF_SCREEN_SYNC_LIGHTS_UNAVAILABLE,
    H1270_SKU,
    H1270_ZONE_BACKGROUND,
    H1270_ZONE_INSTANCE,
    H1270_ZONE_MAIN,
    INITIAL_STATE_TIMEOUT,
    MAX_PT_TRANSITIONS,
    MAX_STATUS_HISTORY,
    OPENAPI_REFRESH,
    PASSIVE_CAPTURE_VERSION,
    SCAN_INTERVAL,
)
from .openapi import (
    AdvancedEffect,
    GoveeOpenApiClient,
    GoveeOpenApiError,
    OpenApiDevice,
    enum_options,
    normalize_device_id,
    parse_effect_response,
    parse_state,
)
from .protocol_capture import diff_summary, frame_summary
from .h1270_solar import build_solar_frames
from .h1270_matrix_builder import (
    CAPTURED_ANIMATION_ACTIVATE,
    CAPTURED_STATIC_ACTIVATE,
    GENERATED_BLACK_PNG,
    H1270_ACTIVE_PIXEL_COUNT,
    H1270_AUX_EFFECT_NAMES,
    H1270_HALO_PIXEL_COUNT,
    build_a4_frames,
    build_animation_payload,
    build_static_payload,
)
from .h1270_live import (
    H1270_NATIVE_LIVE_REGIONS,
    H1270_RAZER_STREAM_FPS,
    H1270_RAZER_WARMUP_SECONDS,
    H1270_SCREEN_SYNC_DEFAULT_PORT,
    H1270_SCREEN_SYNC_DEFAULT_FPS,
    H1270_SCREEN_SYNC_MIN_FPS,
    H1270_SCREEN_SYNC_MAX_FPS,
    H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS,
    H1270_SCREEN_SYNC_KEYFRAME_SECONDS,
    H1270_SCREEN_SYNC_MAX_DELTA_REGIONS,
    H1270_SCREEN_SYNC_MAIN_DELTA_THRESHOLD,
    H1270_SCREEN_SYNC_RING_DELTA_THRESHOLD,
    H1270_STUDIO_LIVE_COLORS,
    H1270ScreenSyncUdpProtocol,
    build_razer_frame_packet,
    build_razer_mode_packet,
    parse_razer_status_packet,
    resample_colors,
    select_native_screen_sync_delta,
)
from .h1270_effects import (
    H1270_EFFECT_BY_NAME,
    H1270_EFFECT_CATEGORIES,
    H1270_EFFECT_NAMES,
    build_effect_frames,
    effect_metadata,
)
from .h1270_aggregate import (
    H1270_BACKGROUND_LED_WEIGHT,
    H1270_BACKGROUND_SECTION_COUNT,
    H1270_BACKGROUND_SECTION_LED_WEIGHT,
    H1270_MAIN_LED_WEIGHT,
    H1270_TOTAL_LED_WEIGHT,
    aggregate_background_sections,
    aggregate_merged_state,
)
from .h1270_ble_v2 import (
    H1270BleV2Probe,
    H1270_BACKGROUND_ALL_SEGMENTS_MASK,
    H1270_MAIN_SEGMENT_MASK,
    h1270_global_brightness_frame,
    h1270_segment_brightness_frame,
    h1270_segment_color_frame,
    h1270_segment_color_temperature_frame,
    h1270_cct_companion_rgb,
    h1270_normalize_color_temperature_kelvin,
    h1270_zone_frame,
    ble_address_from_fingerprint,
    parse_aa05_render_status,
)

_LOGGER = logging.getLogger(__name__)

# H1270 zone-power (33/30) uses unacknowledged LAN UDP.  A single lost packet
# can leave one physical zone OFF while HA has already retained the commanded
# state.  Keep these writes deliberately small and redundant; zone power is a
# low-frequency control path, unlike Screen Sync pixel traffic.
H1270_ZONE_POWER_LAN_REPEATS = 3
H1270_ZONE_POWER_LAN_REPEAT_DELAY = 0.035
H1270_MASTER_POWER_SETTLE_SECONDS = 0.12
H1270_MASTER_FINAL_ZONE_SETTLE_SECONDS = 0.08
H1270_MASTER_POWER_COMMAND_REPEATS = 3
H1270_MASTER_POWER_REPEAT_DELAY = 0.06
H1270_MASTER_POWER_VERIFY_ATTEMPTS = 4
H1270_MASTER_POWER_VERIFY_DELAY = 0.16
H1270_STATIC_MODE_ACQUIRE_REPEATS = 2
H1270_STATIC_MODE_ACQUIRE_DELAY = 0.045
H1270_SCREEN_SYNC_RAZER_GUARD_ATTEMPTS = 3
H1270_SCREEN_SYNC_RAZER_GUARD_RETRY_DELAY = 0.08
H1270_SCREEN_SYNC_RAZER_GUARD_TIMEOUT = 0.45

# Keep the H1270 capability profile limited to the controls that
# have actually been verified through the normal Govee LAN API on this H1270.
# Do not claim legacy segments/scenes as the 616-pixel matrix.
GOVEE_LIGHT_CAPABILITIES[H1270_SKU] = create_with_capabilities(
    rgb=True,
    temperature=True,
    brightness=True,
    segments=0,
    scenes=False,
)

type GoveeLocalConfigEntry = ConfigEntry[GoveeLocalApiCoordinator]


def _bool_value(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in ("1", "true", "on", "yes"):
            return True
        if normalized in ("0", "false", "off", "no", ""):
            return False
    return bool(value)


def _decode_b64(value: Any) -> bytes | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        return None


class _PartialStatus:
    """Adapter for H1270's newer `status` response."""

    def __init__(self, device: GoveeDevice, data: dict[str, Any]) -> None:
        self.is_on = _bool_value(data.get("onOff"), device.on)

        try:
            self.brightness = int(data.get("brightness", device.brightness))
        except (TypeError, ValueError):
            self.brightness = device.brightness

        color = data.get("color")
        if isinstance(color, dict):
            try:
                self.color = (
                    int(color.get("r", device.rgb_color[0])),
                    int(color.get("g", device.rgb_color[1])),
                    int(color.get("b", device.rgb_color[2])),
                )
            except (TypeError, ValueError):
                self.color = device.rgb_color
        else:
            self.color = device.rgb_color

        try:
            self.color_temperature = int(
                data.get("colorTemInKelvin", device.temperature_color)
            )
        except (TypeError, ValueError):
            self.color_temperature = device.temperature_color


class H1270RazerMessage(GoveeMessage):
    """Undocumented local Govee Razer/DreamView binary envelope."""

    command = "razer"

    def __init__(self, packet: bytes) -> None:
        super().__init__({"pt": base64.b64encode(packet).decode("ascii")})


class H1270AwareGoveeController(GoveeController):
    """Upstream controller plus H1270 dual-status and verified zone writes."""

    def __init__(
        self,
        *args: Any,
        status_callback: Callable[
            [GoveeDevice, str, dict[str, Any]], None
        ]
        | None = None,
        razer_callback: Callable[[GoveeDevice, bytes], None] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._h1270_status_callback = status_callback
        self._h1270_razer_callback = razer_callback

    def _send_update_message(self, device: GoveeDevice) -> None:
        """Use both known safe LAN status requests for H1270."""
        super()._send_update_message(device)
        if device.sku.upper() == H1270_SKU:
            self._send_message(StatusMessage(), device)

    async def _handle_scan_response(
        self, message: ScanResponse, addr: tuple, protocol: GoveeControllerProtocol
    ) -> None:
        if self._closing:
            return
        await super()._handle_scan_response(message, addr, protocol)
        if not message.device:
            return
        device = self.get_device_by_fingerprint(message.device)
        if device is not None and device.sku.upper() == H1270_SKU:
            self._send_update_message(device)

    def send_h1270_zone_frame(
        self, device: GoveeDevice, zone: int, enabled: bool
    ) -> None:
        """Verified H1270 independent main/background power write."""
        body = bytes([0x33, 0x30, zone & 0xFF, 1 if enabled else 0]) + bytes(15)
        self._send_message(PtRealMessage([body]), device)

    def send_h1270_ptreal_frames(
        self, device: GoveeDevice, frames: tuple[bytes, ...]
    ) -> None:
        """Send already-checksummed H1270 frames via the hidden LAN channel."""
        if not frames:
            return
        self._send_message(
            PtRealMessage(list(frames), do_checksum=False), device
        )

    def send_h1270_razer_packet(
        self, device: GoveeDevice, packet: bytes
    ) -> None:
        """Send one Razer/DreamView packet over the local UDP channel."""
        self._send_message(H1270RazerMessage(packet), device)

    async def _handle_datagram_received(
        self, data: bytes, addr: tuple, protocol: GoveeControllerProtocol
    ) -> None:
        # govee-local-api 3.x supplies the receiving interface. Keep its
        # shutdown and transport-routing semantics for our custom responses.
        if self._closing:
            return
        try:
            decoded = json.loads(data)
            inner = decoded.get("msg") or {}
            command = inner.get("cmd")
            payload = inner.get("data")
        except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, TypeError):
            command = None
            payload = None

        device = self.get_device_by_ip(addr[0])
        if (
            device is not None
            and device.sku.upper() == H1270_SKU
            and isinstance(payload, dict)
            and command in ("razer", "status", "devStatus")
            and protocol.transport is not None
        ):
            device.update_transport(protocol.transport)

        # H1270 B2 has been observed on the LAN binary channel, but firmware
        # wrappers are not guaranteed to use only cmd="razer". Decode a valid
        # B2 from any H1270 payload carrying ``pt``; only consume the datagram
        # early for the dedicated razer command so normal status handling still
        # runs when firmware embeds B2 in a status-style envelope.
        if (
            device is not None
            and device.sku.upper() == H1270_SKU
            and isinstance(payload, dict)
        ):
            packet = _decode_b64(payload.get("pt"))
            if packet and self._h1270_razer_callback is not None:
                try:
                    parse_razer_status_packet(packet)
                except ValueError:
                    pass
                else:
                    self._h1270_razer_callback(device, packet)
                    if command == "razer":
                        return

        if (
            device is not None
            and device.sku.upper() == H1270_SKU
            and command in ("status", "devStatus")
            and isinstance(payload, dict)
            and self._h1270_status_callback is not None
        ):
            self._h1270_status_callback(device, str(command), payload)

        if (
            device is not None
            and device.sku.upper() == H1270_SKU
            and command == "status"
            and isinstance(payload, dict)
        ):
            device.update(_PartialStatus(device, payload))  # type: ignore[arg-type]
            _LOGGER.debug(
                "H1270 status update from %s: on=%s brightness=%s pt=%s",
                addr[0],
                device.on,
                device.brightness,
                bool(payload.get("pt")),
            )
            return

        await super()._handle_datagram_received(data, addr, protocol)


class GoveeLocalApiCoordinator(DataUpdateCoordinator[list[GoveeDevice]]):
    """Coordinate stable Govee LAN operation and optional later OpenAPI."""

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: GoveeLocalConfigEntry,
        source_ips: set[str],
    ) -> None:
        super().__init__(
            hass=hass,
            logger=_LOGGER,
            config_entry=config_entry,
            name="GoveeLightLocalApi",
            update_interval=SCAN_INTERVAL,
        )
        self._hass = hass
        self._config_entry = config_entry

        self._last_local_status: dict[str, dict[str, Any]] = {}
        self._status_history: dict[str, list[dict[str, Any]]] = {}
        self._last_passive_pt_hex: dict[str, str] = {}
        self._last_passive_pt_raw: dict[str, bytes] = {}
        self._pt_transitions: dict[str, list[dict[str, Any]]] = {}
        self._pt_transition_seq: dict[str, int] = {}
        self._initial_state_events: dict[str, asyncio.Event] = {}
        self._h1270_ble_probe = H1270BleV2Probe(hass)
        self._h1270_ble_probe_results: dict[str, dict[str, Any]] = {}
        self._h1270_matrix_replay_results: dict[str, dict[str, Any]] = {}
        self._h1270_background_map_results: dict[str, dict[str, Any]] = {}
        self._h1270_generated_matrix_results: dict[str, dict[str, Any]] = {}
        self._h1270_segment_test_results: dict[str, dict[str, Any]] = {}
        self._h1270_chase_results: dict[str, dict[str, Any]] = {}
        self._h1270_ble_probe_locks: dict[str, asyncio.Lock] = {}

        # Physical H1270 zone state is read with the authenticated captured
        # AC03/034130A5 query. Never seed Main/Halo from fixture-wide LAN
        # onOff or HA history: those cannot distinguish the two physical zones.
        self._zone_state: dict[str, dict[int, bool]] = {}
        self._zone_source: dict[str, dict[int, str]] = {}
        self._h1270_zone_state_known: dict[str, set[int]] = {}
        # Command intent is deliberately separate from physical state. H1270
        # 33/30 LAN writes are unacknowledged. The UI may optimistically show a
        # pending command immediately, but only AC03/EE30 is allowed to replace
        # the authoritative per-zone physical readback below.
        self._h1270_zone_desired_state: dict[str, dict[int, bool]] = {}
        self._h1270_zone_desired_source: dict[str, dict[int, str]] = {}
        self._h1270_zone_pending_state: dict[str, dict[int, bool]] = {}
        self._h1270_zone_pending_source: dict[str, dict[int, str]] = {}
        self._h1270_zone_pending_generation: dict[str, dict[int, int]] = {}
        self._h1270_zone_pending_sequence = 0
        self._discovery_callbacks: list[Callable[[GoveeDevice, bool], bool]] = []
        self._h1270_physical_visual_known: set[str] = set()
        self._h1270_physical_state_results: dict[str, dict[str, Any]] = {}
        self._h1270_physical_state_tasks: dict[str, asyncio.Task[None]] = {}
        self._h1270_physical_state_last_attempt_monotonic: dict[str, float] = {}
        self._h1270_last_local_status_monotonic: dict[str, float] = {}
        # Latest fixture-wide LAN onOff report.  Keep this separate from the
        # retained per-zone command intent: an unacknowledged 33/30 write can
        # say "zone on" in our cache while the physical master is still OFF.
        self._h1270_fixture_reported_on: dict[str, bool] = {}
        self._h1270_fixture_reported_at: dict[str, str] = {}
        # A confirmed master-OFF issued by this integration is authoritative.
        # Plain LAN onOff=False is not: H1270 firmware can report fixture OFF
        # while a zone addressed through 33/30 remains visibly lit.
        self._h1270_master_forced_off: set[str] = set()
        self._h1270_global_level_normalized: set[str] = set()
        self._h1270_zone_visual_state: dict[
            str, dict[int, dict[str, Any]]
        ] = {}
        # Low-frequency normal controls must finish their serialized masked write before
        # Screen Sync can acquire the fixture. This does not serialize the video
        # frame scheduler or publish a state for each video frame.
        self._h1270_normal_visual_in_progress: set[str] = set()
        self._h1270_production_results: dict[str, dict[str, Any]] = {}
        self._h1270_solar_tasks: dict[str, asyncio.Task[None]] = {}
        self._h1270_solar_state: dict[str, dict[str, Any]] = {}
        self._h1270_active_effects: dict[
            str, dict[str, str | None]
        ] = {}
        self._h1270_effect_results: dict[str, dict[str, Any]] = {}
        self._h1270_razer_state: dict[str, dict[str, Any]] = {}
        self._h1270_razer_status_events: dict[str, asyncio.Event] = {}
        self._h1270_razer_packets: dict[str, bytes] = {}
        self._h1270_razer_stream_tasks: dict[str, asyncio.Task[None]] = {}
        self._h1270_screen_sync_protocols: dict[str, H1270ScreenSyncUdpProtocol] = {}
        self._h1270_screen_sync_transports: dict[str, asyncio.DatagramTransport] = {}
        self._h1270_screen_sync_ports: dict[str, int] = {}
        self._h1270_screen_sync_watchdogs: dict[str, asyncio.Task[None]] = {}
        self._h1270_screen_sync_latest_colors: dict[
            str, tuple[tuple[int, int, int], ...]
        ] = {}
        self._h1270_screen_sync_state: dict[str, dict[str, Any]] = {}
        # Draw mode is integration renderer ownership, not a physical readback.
        # It becomes active only after authenticated A4 + activation ACKs and
        # remains active until the explicit Draw Mode switch restores the
        # retained normal renderer (or another owner deliberately clears it).
        self._h1270_draw_mode_state: dict[str, dict[str, Any]] = {}
        self._h1270_screen_sync_render_state: dict[str, dict[str, Any]] = {}
        self._h1270_screen_sync_reconcile_locks: dict[str, asyncio.Lock] = {}
        # A merged H1270 power-on is a multi-command transaction (master +
        # Main + Background).  Screen Sync must not start Razer in the middle
        # of that transition, otherwise status replies can make the two paths
        # fight each other and produce visible on/off flicker.
        self._h1270_master_power_in_progress: set[str] = set()
        self._h1270_power_on_grace_until: dict[str, float] = {}
        self._h1270_live_locks: dict[str, asyncio.Lock] = {}

        self._controllers: list[H1270AwareGoveeController] = [
            H1270AwareGoveeController(
                loop=hass.loop,
                logger=_LOGGER,
                listening_addresses=source_ip,
                broadcast_address=CONF_MULTICAST_ADDRESS_DEFAULT,
                broadcast_port=CONF_TARGET_PORT_DEFAULT,
                listening_port=CONF_LISTENING_PORT_DEFAULT,
                discovery_enabled=True,
                discovery_interval=CONF_DISCOVERY_INTERVAL_DEFAULT,
                update_enabled=False,
                status_callback=self._record_local_status,
                razer_callback=self._record_h1270_razer_packet,
            )
            for source_ip in source_ips
        ]

        self._api_key = str(config_entry.options.get(CONF_API_KEY, "")).strip()
        self._openapi = (
            GoveeOpenApiClient(async_get_clientsession(hass), self._api_key)
            if self._api_key
            else None
        )
        self._advanced_by_fingerprint: dict[str, OpenApiDevice] = {}
        self._last_openapi_refresh: datetime | None = None

    @staticmethod
    def _fingerprint(device: GoveeDevice) -> str:
        return normalize_device_id(device.fingerprint)

    def _set_zone_state(
        self,
        device: GoveeDevice,
        zone: int,
        enabled: bool,
        source: str,
    ) -> None:
        """Publish physically observed H1270 zone power."""
        key = self._fingerprint(device)
        self._zone_state.setdefault(key, {})[zone] = bool(enabled)
        self._zone_source.setdefault(key, {})[zone] = source
        self._h1270_zone_state_known.setdefault(key, set()).add(zone)

    def _set_zone_desired_state(
        self,
        device: GoveeDevice,
        zone: int,
        enabled: bool,
        source: str,
    ) -> None:
        """Record command intent without claiming physical state."""
        key = self._fingerprint(device)
        self._h1270_zone_desired_state.setdefault(key, {})[zone] = bool(enabled)
        self._h1270_zone_desired_source.setdefault(key, {})[zone] = source

    def _set_zone_pending_state(
        self,
        device: GoveeDevice,
        zone: int,
        enabled: bool,
        source: str,
        *,
        reuse_same: bool = False,
    ) -> int:
        """Publish optimistic UI power while physical confirmation is pending."""
        key = self._fingerprint(device)
        if reuse_same:
            current_state = self._h1270_zone_pending_state.get(key, {}).get(zone)
            current_generation = self._h1270_zone_pending_generation.get(key, {}).get(
                zone
            )
            if current_generation is not None and current_state == bool(enabled):
                self._h1270_zone_pending_source.setdefault(key, {})[zone] = source
                return current_generation
        self._h1270_zone_pending_sequence += 1
        generation = self._h1270_zone_pending_sequence
        self._h1270_zone_pending_state.setdefault(key, {})[zone] = bool(enabled)
        self._h1270_zone_pending_source.setdefault(key, {})[zone] = source
        self._h1270_zone_pending_generation.setdefault(key, {})[zone] = generation
        return generation

    def _clear_zone_pending_state(
        self,
        device: GoveeDevice,
        zone: int,
        *,
        expected_generation: int | None = None,
    ) -> bool:
        """Clear one pending UI state unless a newer command replaced it."""
        key = self._fingerprint(device)
        generations = self._h1270_zone_pending_generation.get(key, {})
        if expected_generation is not None and generations.get(zone) != expected_generation:
            return False
        for mapping in (
            self._h1270_zone_pending_state,
            self._h1270_zone_pending_source,
            self._h1270_zone_pending_generation,
        ):
            per_device = mapping.get(key)
            if per_device is None:
                continue
            per_device.pop(zone, None)
            if not per_device:
                mapping.pop(key, None)
        return True

    def _commit_zone_pending_command(
        self,
        device: GoveeDevice,
        zone: int,
        generation: int,
        enabled: bool,
        source: str,
    ) -> bool:
        """Record transmitted intent only when this is still the newest command."""
        key = self._fingerprint(device)
        current = self._h1270_zone_pending_generation.get(key, {}).get(zone)
        if current != generation:
            return False
        self._set_zone_desired_state(device, zone, enabled, source)
        self._h1270_zone_pending_source.setdefault(key, {})[zone] = source
        return True

    def h1270_zone_pending_state(
        self, device: GoveeDevice, zone: int
    ) -> bool | None:
        """Return an optimistic pending power request, if one exists."""
        key = self._fingerprint(device)
        pending = self._h1270_zone_pending_state.get(key, {})
        if zone not in pending:
            return None
        return bool(pending[zone])

    def h1270_zone_pending_source(self, device: GoveeDevice, zone: int) -> str | None:
        """Return the source of a pending optimistic power request."""
        return self._h1270_zone_pending_source.get(self._fingerprint(device), {}).get(
            zone
        )

    def h1270_zone_display_state(self, device: GoveeDevice, zone: int) -> bool:
        """Return the HA-facing state: pending request first, physical otherwise."""
        pending = self.h1270_zone_pending_state(device, zone)
        if pending is not None:
            return pending
        return self.zone_state(device, zone)

    def h1270_zone_display_source(self, device: GoveeDevice, zone: int) -> str:
        """Describe whether HA is showing pending intent or physical readback."""
        source = self.h1270_zone_pending_source(device, zone)
        if source is not None:
            return f"optimistic_pending:{source}"
        return self.zone_source(device, zone)

    def _invalidate_h1270_zone_physical_state(
        self, device: GoveeDevice, zone: int
    ) -> None:
        """Mark one zone unknown until a physical readback confirms a write."""
        key = self._fingerprint(device)
        known = self._h1270_zone_state_known.get(key)
        if known is not None:
            known.discard(zone)
            if not known:
                self._h1270_zone_state_known.pop(key, None)
        self._zone_state.get(key, {}).pop(zone, None)
        self._zone_source.get(key, {}).pop(zone, None)

    def h1270_merged_visual_state(self, device: GoveeDevice) -> dict[str, Any]:
        """Return the weighted physical whole-lamp state.

        Main contributes 616/652 of the model and Background contributes 36/652.
        Background is itself derived from the twelve equal 3-LED Halo sections,
        so the Halo can never be double-counted here.
        """
        main = self.h1270_zone_visual_state(device, H1270_ZONE_MAIN)
        background = self.h1270_background_aggregate_state(device)
        main_active = self.h1270_main_effective_on(device)
        background_active = self.h1270_background_effective_on(device)

        # When everything is OFF, preserve retained visual attributes rather than
        # replacing them with black/zero. Power state remains independently OFF.
        active = (main_active, background_active)
        if not any(active):
            active = (True, True)

        state = aggregate_merged_state(
            main,
            background,
            main_active=active[0],
            background_active=active[1],
            fallback=main,
        )
        state["aggregation_model"] = "hierarchical_physical_led_weighted"
        state["main_led_weight"] = H1270_MAIN_LED_WEIGHT
        state["background_led_weight"] = H1270_BACKGROUND_LED_WEIGHT
        state["total_led_weight"] = H1270_TOTAL_LED_WEIGHT
        return state

    def h1270_all_children_on(self, device: GoveeDevice) -> bool:
        """Return whether Main and every Halo section are visibly ON."""
        return bool(
            self.h1270_main_effective_on(device)
            and self.h1270_background_all_sections_on(device)
        )

    def _h1270_power_grace_active(self, device: GoveeDevice) -> bool:
        """Return whether an H1270 master-ON transaction may still be settling."""
        key = self._fingerprint(device)
        if key in self._h1270_master_power_in_progress:
            return True
        grace_until = self._h1270_power_on_grace_until.get(key, 0.0)
        if grace_until > self._hass.loop.time():
            return True
        if grace_until:
            self._h1270_power_on_grace_until.pop(key, None)
        return False

    def h1270_fixture_reported_on(self, device: GoveeDevice) -> bool:
        """Return the latest real fixture-wide LAN power report."""
        key = self._fingerprint(device)
        return bool(self._h1270_fixture_reported_on.get(key, device.on))

    def h1270_fixture_effective_on(self, device: GoveeDevice) -> bool:
        """Return the best physically reported whole-fixture power view.

        Command intent is never used here. When both independent zones have
        authenticated physical state, that readback wins. Otherwise fall back
        to the latest fixture-wide LAN report.
        """
        key = self._fingerprint(device)
        if self._h1270_power_grace_active(device):
            return True
        known = self._h1270_zone_state_known.get(key, set())
        if {H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND}.issubset(known):
            states = self._zone_state.get(key, {})
            return bool(
                states.get(H1270_ZONE_MAIN, False)
                or states.get(H1270_ZONE_BACKGROUND, False)
            )
        return self.h1270_fixture_reported_on(device)

    def restore_h1270_zone_state(
        self, device: GoveeDevice, zone: int, enabled: bool
    ) -> None:
        """Ignore HA history for H1270 zone power.

        Kept as a compatibility no-op for older entity code. Physical Main/Halo
        power comes from authenticated AC03 readback or a command sent in this
        runtime; historical HA state is not evidence of the lamp's current state.
        """
        return

    def h1270_zone_state_available(self, device: GoveeDevice, zone: int) -> bool:
        """Return whether HA can present this zone without an unavailable flash."""
        key = self._fingerprint(device)
        return bool(
            zone in self._h1270_zone_pending_state.get(key, {})
            or zone in self._h1270_zone_state_known.get(key, set())
        )

    def h1270_section_visual_state_available(self, device: GoveeDevice) -> bool:
        """Return whether section appearance was physically read or locally written."""
        return self._fingerprint(device) in self._h1270_physical_visual_known

    def _invalidate_h1270_physical_state(self, device: GoveeDevice, reason: str) -> None:
        """Invalidate stale power/visual readback after a real LAN status gap."""
        key = self._fingerprint(device)
        self._zone_state.pop(key, None)
        self._zone_source.pop(key, None)
        self._h1270_zone_state_known.pop(key, None)
        self._h1270_physical_visual_known.discard(key)
        self._h1270_global_level_normalized.discard(key)
        self._h1270_physical_state_results[key] = {
            "success": False,
            "invalidated": True,
            "reason": reason,
            "time": datetime.now(timezone.utc).isoformat(),
        }

    def h1270_zone_desired_state(self, device: GoveeDevice, zone: int) -> bool:
        """Return retained command intent without presenting it as readback."""
        key = self._fingerprint(device)
        desired = self._h1270_zone_desired_state.get(key, {}).get(zone)
        if desired is not None:
            return bool(desired)
        if zone in self._h1270_zone_state_known.get(key, set()):
            return bool(self._zone_state.get(key, {}).get(zone, False))
        return bool(device.on)

    def h1270_zone_desired_source(self, device: GoveeDevice, zone: int) -> str:
        """Return the source of the latest zone command intent."""
        key = self._fingerprint(device)
        return self._h1270_zone_desired_source.get(key, {}).get(
            zone, "no_command_intent"
        )

    async def _async_h1270_master_power_verified(
        self, device: GoveeDevice, enabled: bool
    ) -> dict[str, Any]:
        """Send master power redundantly and verify it from real LAN status."""
        key = self._fingerprint(device)
        attempts: list[dict[str, Any]] = []
        for attempt in range(1, H1270_MASTER_POWER_COMMAND_REPEATS + 1):
            if enabled:
                await device.turn_on()
            else:
                await device.turn_off()
            await asyncio.sleep(H1270_MASTER_POWER_REPEAT_DELAY)

            reported: bool | None = None
            for verify in range(1, H1270_MASTER_POWER_VERIFY_ATTEMPTS + 1):
                self._request_device_status(device)
                await asyncio.sleep(H1270_MASTER_POWER_VERIFY_DELAY)
                if key in self._h1270_fixture_reported_on:
                    reported = bool(self._h1270_fixture_reported_on[key])
                    if reported is bool(enabled):
                        break
            attempts.append(
                {
                    "command_attempt": attempt,
                    "reported_on": reported,
                    "verified": reported is bool(enabled),
                }
            )
            if reported is bool(enabled):
                return {
                    "success": True,
                    "requested_on": bool(enabled),
                    "reported_on": reported,
                    "verified": True,
                    "attempt_count": attempt,
                    "attempts": attempts,
                    "reported_at": self._h1270_fixture_reported_at.get(key),
                }

        return {
            "success": False,
            "requested_on": bool(enabled),
            "reported_on": self._h1270_fixture_reported_on.get(key),
            "verified": False,
            "attempt_count": H1270_MASTER_POWER_COMMAND_REPEATS,
            "attempts": attempts,
            "reported_at": self._h1270_fixture_reported_at.get(key),
            "error": "H1270 master power command was not confirmed by LAN status",
        }

    def _ensure_h1270_zone_visual_state(
        self, device: GoveeDevice, zone: int
    ) -> dict[str, Any]:
        """Return the shared retained appearance cache for one H1270 zone.

        Until AC03 physical readback arrives this is only a command fallback;
        entity availability is tracked separately so startup fixture-wide colour
        can never masquerade as authoritative per-zone/per-section state.
        """
        key = self._fingerprint(device)
        zones = self._h1270_zone_visual_state.setdefault(key, {})
        if zone not in zones:
            rgb = tuple(int(value) for value in (device.rgb_color or (0, 0, 0)))
            reported_temperature = int(device.temperature_color or 0)
            temperature = reported_temperature or 4000
            mode = "color_temp" if reported_temperature > 0 else "rgb"
            nonblack = rgb if any(rgb) else (255, 255, 255)
            zones[zone] = {
                "brightness": max(1, int(device.brightness or 100)),
                "rgb": rgb,
                "last_nonblack_rgb": nonblack,
                "color_temp_kelvin": temperature,
                "color_mode": mode,
                "source": "startup_fixture_fallback_unverified",
            }
        state = zones[zone]
        if zone == H1270_ZONE_BACKGROUND and "section_colors" not in state:
            color = self._h1270_visual_rgb(state)
            brightness = max(0, min(100, int(state.get("brightness", 100))))
            temperature = int(state.get("color_temp_kelvin") or 4000)
            mode = str(state.get("color_mode") or "rgb")
            source = str(state.get("source") or "startup_fixture_fallback_unverified")
            state["section_colors"] = (color,) * 12
            state["section_last_nonblack"] = (
                color if any(color) else tuple(state["last_nonblack_rgb"]),
            ) * 12
            state["section_brightness"] = (brightness,) * 12
            state["section_color_temp_kelvin"] = (temperature,) * 12
            state["section_color_modes"] = (mode,) * 12
            state["section_sources"] = (source,) * 12
            state["sections_uniform"] = True
        return state

    @staticmethod
    def _h1270_visual_rgb(state: dict[str, Any]) -> tuple[int, int, int]:
        """Return a representative RGB triplet for UI/cache fallback purposes."""
        if state.get("color_mode") == "color_temp":
            # Keep this helper for legacy/UI representation only. Production CCT
            # writes use the native Kelvin field captured from Govee Home.
            return tuple(
                round(value)
                for value in color_temperature_to_rgb(
                    int(state.get("color_temp_kelvin") or 4000)
                )
            )
        return tuple(int(value) for value in state.get("rgb", (0, 0, 0)))

    def h1270_zone_visual_state(
        self, device: GoveeDevice, zone: int
    ) -> dict[str, Any]:
        return dict(self._ensure_h1270_zone_visual_state(device, zone))

    def h1270_background_section_visual_state(
        self, device: GoveeDevice, section: int
    ) -> dict[str, Any]:
        """Read one section from the same cache used by halo-wide commands."""
        if not 0 <= section < 12:
            raise ValueError("H1270 Background section must be 0..11")
        state = self._ensure_h1270_zone_visual_state(device, H1270_ZONE_BACKGROUND)
        return {
            "rgb": state["section_colors"][section],
            "last_nonblack_rgb": state["section_last_nonblack"][section],
            "brightness": state["section_brightness"][section],
            "color_temp_kelvin": state["section_color_temp_kelvin"][section],
            "color_mode": state["section_color_modes"][section],
            "source": state["section_sources"][section],
        }

    def h1270_background_aggregate_state(self, device: GoveeDevice) -> dict[str, Any]:
        """Return Background as the weighted state of its twelve physical sections."""
        state = self._ensure_h1270_zone_visual_state(device, H1270_ZONE_BACKGROUND)
        self._recompute_h1270_background_aggregate(
            state, source=str(state.get("source") or "weighted_background_read")
        )
        return dict(state)

    def h1270_background_effective_on(self, device: GoveeDevice) -> bool:
        """Return whether the Halo zone is powered and at least one section emits."""
        if not self.zone_state(device, H1270_ZONE_BACKGROUND):
            return False
        state = self.h1270_background_aggregate_state(device)
        return bool(
            float(state.get("aggregation_brightness_exact", state.get("brightness", 0))) > 0
            and any(state.get("rgb", (0, 0, 0)))
        )

    def h1270_background_display_on(self, device: GoveeDevice) -> bool:
        """Return HA-facing Halo power, using optimistic state while pending."""
        pending = self.h1270_zone_pending_state(device, H1270_ZONE_BACKGROUND)
        if pending is not None:
            return pending
        return self.h1270_background_effective_on(device)

    def h1270_main_effective_on(self, device: GoveeDevice) -> bool:
        """Return whether Main is powered and its retained visual state emits."""
        if not self.zone_state(device, H1270_ZONE_MAIN):
            return False
        state = self.h1270_zone_visual_state(device, H1270_ZONE_MAIN)
        return bool(
            int(state.get("brightness", 0)) > 0
            and any(state.get("rgb", (0, 0, 0)))
        )

    def h1270_main_display_on(self, device: GoveeDevice) -> bool:
        """Return HA-facing Main power, using optimistic state while pending."""
        pending = self.h1270_zone_pending_state(device, H1270_ZONE_MAIN)
        if pending is not None:
            return pending
        return self.h1270_main_effective_on(device)

    def h1270_background_all_sections_on(self, device: GoveeDevice) -> bool:
        """Return whether Halo power is on and all twelve section entities emit."""
        if not self.zone_state(device, H1270_ZONE_BACKGROUND):
            return False
        for section in range(H1270_BACKGROUND_SECTION_COUNT):
            state = self.h1270_background_section_visual_state(device, section)
            if int(state["brightness"]) <= 0 or not any(state["rgb"]):
                return False
        return True

    def _recompute_h1270_background_aggregate(
        self, state: dict[str, Any], *, source: str
    ) -> None:
        """Recompute Background as the weighted state of its twelve sections."""
        section_states = tuple(
            {
                "rgb": state["section_colors"][section],
                "brightness": state["section_brightness"][section],
                "color_temp_kelvin": state["section_color_temp_kelvin"][section],
                "color_mode": state["section_color_modes"][section],
            }
            for section in range(H1270_BACKGROUND_SECTION_COUNT)
        )
        colors = tuple(state["section_colors"])
        brightness = tuple(int(value) for value in state["section_brightness"])
        modes = tuple(str(value) for value in state["section_color_modes"])
        temperatures = tuple(int(value) for value in state["section_color_temp_kelvin"])
        state["sections_uniform"] = len(
            set(zip(colors, brightness, modes, temperatures, strict=True))
        ) == 1

        aggregate = aggregate_background_sections(section_states, fallback=state)
        for field in (
            "brightness",
            "aggregation_brightness_exact",
            "aggregation_weight_total",
            "aggregation_emission_weight",
            "aggregation_source",
            "aggregation_visible_children",
            "rgb",
            "last_nonblack_rgb",
            "color_mode",
            "color_temp_kelvin",
            "color_temp_rendering",
        ):
            if field in aggregate:
                state[field] = aggregate[field]
            elif field == "color_temp_rendering":
                state.pop(field, None)
        state["source"] = source
        state["aggregation_model"] = "12x3_physical_led_weighted"
        state["background_led_weight"] = H1270_BACKGROUND_LED_WEIGHT
        state["section_led_weight"] = H1270_BACKGROUND_SECTION_LED_WEIGHT

    def _update_h1270_background_section_visuals(
        self,
        device: GoveeDevice,
        updates: dict[int, dict[str, Any]],
        *,
        source: str,
        authoritative: bool = True,
    ) -> None:
        """Commit successful per-section brightness/RGB/CCT changes."""
        state = self._ensure_h1270_zone_visual_state(device, H1270_ZONE_BACKGROUND)
        colors = list(state["section_colors"])
        nonblack = list(state["section_last_nonblack"])
        brightness = list(state["section_brightness"])
        temperatures = list(state["section_color_temp_kelvin"])
        modes = list(state["section_color_modes"])
        sources = list(state["section_sources"])
        for section, fields in updates.items():
            if not 0 <= section < 12:
                raise ValueError("H1270 Background section must be 0..11")
            if fields.get("brightness") is not None:
                brightness[section] = max(0, min(100, int(fields["brightness"])))
            if fields.get("rgb") is not None:
                color = tuple(int(value) for value in fields["rgb"])
                colors[section] = color
                if any(color):
                    nonblack[section] = color
                    modes[section] = "rgb"
                elif fields.get("color_mode") is not None:
                    modes[section] = str(fields["color_mode"])
            elif fields.get("color_temp_kelvin") is not None:
                kelvin = max(2700, min(6500, int(fields["color_temp_kelvin"])))
                temperatures[section] = kelvin
                colors[section] = h1270_cct_companion_rgb(kelvin)
                nonblack[section] = colors[section]
                modes[section] = "color_temp"
            sources[section] = source
        state["section_colors"] = tuple(colors)
        state["section_last_nonblack"] = tuple(nonblack)
        state["section_brightness"] = tuple(brightness)
        state["section_color_temp_kelvin"] = tuple(temperatures)
        state["section_color_modes"] = tuple(modes)
        state["section_sources"] = tuple(sources)
        self._recompute_h1270_background_aggregate(state, source=source)
        if authoritative:
            self._h1270_physical_visual_known.add(self._fingerprint(device))

    def _update_h1270_background_section_colors(
        self,
        device: GoveeDevice,
        updates: dict[int, tuple[int, int, int]],
        *,
        source: str,
    ) -> None:
        """Compatibility wrapper for existing multi-section RGB paths."""
        self._update_h1270_background_section_visuals(
            device,
            {section: {"rgb": color} for section, color in updates.items()},
            source=source,
        )

    def _update_h1270_zone_visual_state(
        self,
        device: GoveeDevice,
        zone: int,
        *,
        brightness: int | None = None,
        rgb: tuple[int, int, int] | None = None,
        color_temp_kelvin: int | None = None,
        color_temp_rendering: str | None = None,
        source: str = "local_command",
    ) -> None:
        if zone == H1270_ZONE_BACKGROUND:
            fields: dict[str, Any] = {}
            if brightness is not None:
                fields["brightness"] = brightness
            if rgb is not None:
                fields["rgb"] = rgb
            elif color_temp_kelvin is not None:
                fields["color_temp_kelvin"] = color_temp_kelvin
            if fields:
                self._update_h1270_background_section_visuals(
                    device,
                    {section: dict(fields) for section in range(12)},
                    source=source,
                )
                state = self._ensure_h1270_zone_visual_state(
                    device, H1270_ZONE_BACKGROUND
                )
                if color_temp_kelvin is not None:
                    state["color_temp_rendering"] = (
                        color_temp_rendering or "native_segment_kelvin"
                    )
            return

        state = self._ensure_h1270_zone_visual_state(device, zone)
        if brightness is not None:
            state["brightness"] = max(0, min(100, int(brightness)))
        if rgb is not None:
            normalized_rgb = tuple(int(value) for value in rgb)
            state["rgb"] = normalized_rgb
            if any(normalized_rgb):
                state["last_nonblack_rgb"] = normalized_rgb
            state["color_mode"] = "rgb"
            state.pop("color_temp_rendering", None)
        elif color_temp_kelvin is not None:
            kelvin = max(2700, min(6500, int(color_temp_kelvin)))
            state["color_temp_kelvin"] = kelvin
            state["rgb"] = h1270_cct_companion_rgb(kelvin)
            state["last_nonblack_rgb"] = state["rgb"]
            state["color_mode"] = "color_temp"
            state["color_temp_rendering"] = (
                color_temp_rendering or "native_segment_kelvin"
            )
        state["source"] = source
        self._h1270_physical_visual_known.add(self._fingerprint(device))

    @asynccontextmanager
    async def _async_h1270_normal_visual_transaction(
        self, device: GoveeDevice
    ) -> AsyncIterator[None]:
        """Serialize normal writes and defer Screen Sync during zone-scoped updates."""
        key = self._fingerprint(device)
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            # Seed both caches BEFORE an isolated device write changes the
            # fixture-level colour used for initialisation.
            for zone in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND):
                self._ensure_h1270_zone_visual_state(device, zone)
            self._h1270_normal_visual_in_progress.add(key)
            try:
                yield
            finally:
                self._h1270_normal_visual_in_progress.discard(key)

    def _h1270_safe_normal_rgb(
        self, device: GoveeDevice, zone: int
    ) -> tuple[int, int, int]:
        """Return a visible retained RGB color, never Screen Sync black."""
        state = self._ensure_h1270_zone_visual_state(device, zone)
        rgb = tuple(int(value) for value in state.get("rgb", (0, 0, 0)))
        if any(rgb):
            return rgb
        last_nonblack = tuple(
            int(value) for value in state.get("last_nonblack_rgb", (255, 255, 255))
        )
        if any(last_nonblack):
            return last_nonblack
        return (255, 255, 255)

    async def _async_h1270_acquire_static_render_mode(
        self,
        device: GoveeDevice,
        *,
        reason: str,
        baseline_rgb: tuple[int, int, int] | None = None,
    ) -> dict[str, Any]:
        """Force the physical H1270 out of scene/DIY/effect render modes.

        H1270 zone-power 33/30 and segmented RGB 33/05 writes do not by
        themselves prove that the lamp left a previously active A4/scene/DIY
        renderer.  A normal Govee static RGB command is the capture-proven
        transition into the AA05 15/01 static-colour family.  Use it as a
        low-frequency ownership barrier before normal-state restoration or
        native Screen Sync.

        This helper deliberately calls the device method directly so the
        temporary baseline never becomes the retained HA/Main/Background
        colour.  The subsequent per-zone/native writes replace it immediately.
        """
        if device.sku.upper() != H1270_SKU:
            return {"success": False, "reason": "not_h1270"}

        key = self._fingerprint(device)
        if baseline_rgb is None:
            preferred_zone = (
                H1270_ZONE_MAIN
                if self.zone_state(device, H1270_ZONE_MAIN)
                else H1270_ZONE_BACKGROUND
            )
            baseline_rgb = self._h1270_safe_normal_rgb(device, preferred_zone)
        rgb = tuple(max(0, min(255, int(value))) for value in baseline_rgb)
        if not any(rgb):
            rgb = (255, 255, 255)

        result: dict[str, Any] = {
            "success": False,
            "reason": reason,
            "baseline_rgb": list(rgb),
            "command": "normal_static_rgb",
            "expected_render_family": "aa05_15_01_static_color",
            "delivery": "govee_lan_unacknowledged",
            "tx_repeats": H1270_STATIC_MODE_ACQUIRE_REPEATS,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        try:
            for attempt in range(H1270_STATIC_MODE_ACQUIRE_REPEATS):
                await device.set_rgb_color(*rgb)
                if attempt + 1 < H1270_STATIC_MODE_ACQUIRE_REPEATS:
                    await asyncio.sleep(H1270_STATIC_MODE_ACQUIRE_DELAY)
            await asyncio.sleep(H1270_STATIC_MODE_ACQUIRE_DELAY)
            # Only now clear our local effect labels: unlike the old
            # async_clear_h1270_effect() bookkeeping-only path, a real static
            # render command has just been sent to the physical lamp.
            self._set_h1270_active_effect(device, "both", None)
            result.update(
                {
                    "success": True,
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
            )
        except Exception as err:
            result.update(
                {
                    "error": f"{type(err).__name__}: {err}",
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            _LOGGER.warning(
                "H1270 static render-mode acquisition failed (%s): %s",
                reason,
                err,
            )

        self._h1270_production_results[f"{key}:static_mode_acquire"] = dict(result)
        screen = self._h1270_screen_sync_state.setdefault(key, {})
        screen["last_static_mode_acquire"] = dict(result)
        return result

    async def async_restore_h1270_normal_visual_state(
        self,
        device: GoveeDevice,
        *,
        reason: str,
        zones: tuple[int, ...] | None = None,
        turn_on_all_sections: bool = False,
        acquire_static_mode: bool = True,
        ensure_zone_power: bool = True,
        converge_power: bool = True,
    ) -> dict[str, Any]:
        """Restore retained normal appearance and converge physical render mode.

        A powered H1270 can resume a scene/DIY/A4 renderer after a power cycle.
        Zone 33/30 and segmented 33/05 commands alone are not a reliable
        render-mode exit when a tracked effect owns the renderer. Callers that
        already established normal ownership and zone power can skip the
        temporary static-mode barrier and redundant power convergence. Screen
        Sync frames never update this retained normal cache.
        """
        if device.sku.upper() != H1270_SKU:
            return {"success": False, "reason": "not_h1270"}
        if self.h1270_screen_sync_video_active(device):
            return {"success": False, "reason": "screen_sync_active"}

        requested = zones or (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND)
        # Restoration follows retained transmitted command intent. Optimistic
        # HA display state is tracked separately and is never treated as
        # physical evidence for this restore target.
        zone_intent = {
            H1270_ZONE_MAIN: self.h1270_zone_desired_state(
                device, H1270_ZONE_MAIN
            ),
            H1270_ZONE_BACKGROUND: self.h1270_zone_desired_state(
                device, H1270_ZONE_BACKGROUND
            ),
        }
        powered_requested = tuple(zone for zone in requested if zone_intent.get(zone))
        static_mode: dict[str, Any] = {
            "success": True, "skipped": True, "reason": "no_powered_requested_zone"
        }
        single_zone_restore = len(tuple(requested)) == 1
        if powered_requested and single_zone_restore:
            static_mode = {
                "success": True, "skipped": True, "reason": "zone_scoped_restore"
            }
        if powered_requested and not single_zone_restore:
            if acquire_static_mode:
                baseline_zone = (
                    H1270_ZONE_MAIN
                    if zone_intent.get(H1270_ZONE_MAIN)
                    else H1270_ZONE_BACKGROUND
                )
                static_mode = await self._async_h1270_acquire_static_render_mode(
                    device,
                    reason=f"normal_restore:{reason}",
                    baseline_rgb=self._h1270_safe_normal_rgb(device, baseline_zone),
                )
            else:
                # A plain power-cycle from our retained normal renderer does not
                # need the temporary whole-fixture colorwc ownership barrier.
                # The 2026-09-12 LAN capture showed that temporary write sitting
                # between initial power and the native per-zone restore.
                static_mode = {
                    "success": True,
                    "skipped": True,
                    "reason": "retained_normal_renderer_power_cycle",
                }

        restored: dict[str, Any] = {}
        for zone in requested:
            if not zone_intent.get(zone, False):
                restored[str(zone)] = {"skipped": True, "reason": "zone_off"}
                continue
            visual = self._ensure_h1270_zone_visual_state(device, zone)
            mode = str(visual.get("color_mode") or "rgb")
            try:
                if zone == H1270_ZONE_BACKGROUND and not visual.get(
                    "sections_uniform", True
                ):
                    result = await self.async_h1270_restore_background_sections(
                        device,
                        turn_on_all_sections=turn_on_all_sections,
                        ensure_power=ensure_zone_power,
                    )
                elif mode == "color_temp":
                    result = await self.async_h1270_set_zone_light(
                        device,
                        zone,
                        color_temp_kelvin=int(
                            visual.get("color_temp_kelvin") or 4000
                        ),
                        ensure_power=ensure_zone_power,
                    )
                else:
                    result = await self.async_h1270_set_zone_light(
                        device,
                        zone,
                        rgb=self._h1270_safe_normal_rgb(device, zone),
                        ensure_power=ensure_zone_power,
                    )
                restored[str(zone)] = result
            except Exception as err:
                restored[str(zone)] = {"success": False, "error": str(err)}

        # Reassert exact power intent after visual restoration when requested.
        # Merged ON already performed a repeated paired assertion before this
        # helper, so it can skip this inner convergence entirely.
        power_convergence: dict[str, Any] = {}
        if converge_power:
            converge_zones = (
                requested
                if single_zone_restore
                else (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND)
            )
            for zone in converge_zones:
                try:
                    transport = await self.async_set_h1270_zone(
                        device, zone, bool(zone_intent[zone])
                    )
                    power_convergence[str(zone)] = {
                        "success": True,
                        "enabled": bool(zone_intent[zone]),
                        "transport": transport,
                    }
                except Exception as err:
                    power_convergence[str(zone)] = {
                        "success": False,
                        "enabled": bool(zone_intent[zone]),
                        "error": f"{type(err).__name__}: {err}",
                    }
                await asyncio.sleep(0.04)

        restore_success = all(
            item.get("success", True)
            for item in restored.values()
            if not item.get("skipped")
        )
        convergence_success = (
            True
            if not converge_power
            else all(
                item.get("success", False)
                for item in power_convergence.values()
            )
        )
        success = bool(static_mode.get("success")) and restore_success and convergence_success
        key = self._fingerprint(device)
        screen = self._h1270_screen_sync_state.setdefault(key, {})
        screen["last_normal_restore"] = {
            "time": datetime.now(timezone.utc).isoformat(),
            "reason": reason,
            "success": success,
            "static_mode": static_mode,
            "zone_intent": {str(k): bool(v) for k, v in zone_intent.items()},
            "zones": restored,
            "power_convergence": power_convergence,
            "power_convergence_enabled": converge_power,
            "static_mode_acquire_enabled": acquire_static_mode,
            "zone_power_ensure_enabled": ensure_zone_power,
        }
        return {
            "success": success,
            "reason": reason,
            "static_mode": static_mode,
            "zone_intent": {str(k): bool(v) for k, v in zone_intent.items()},
            "zones": restored,
            "power_convergence": power_convergence,
            "power_convergence_enabled": converge_power,
            "static_mode_acquire_enabled": acquire_static_mode,
            "zone_power_ensure_enabled": ensure_zone_power,
        }

    def _append_history(self, device: GoveeDevice, entry: dict[str, Any]) -> None:
        key = self._fingerprint(device)
        history = self._status_history.setdefault(key, [])
        entry = {"time": datetime.now(timezone.utc).isoformat(), **entry}

        if history and {
            k: v for k, v in history[-1].items() if k != "time"
        } == {k: v for k, v in entry.items() if k != "time"}:
            return

        history.append(entry)
        if len(history) > MAX_STATUS_HISTORY:
            del history[:-MAX_STATUS_HISTORY]

    def _record_local_status(
        self,
        device: GoveeDevice,
        command: str,
        payload: dict[str, Any],
    ) -> None:
        """Record LAN status and refresh authoritative H1270 state after gaps."""
        key = self._fingerprint(device)
        if device.sku.upper() == H1270_SKU:
            now_monotonic = self._hass.loop.time()
            previous_status = self._h1270_last_local_status_monotonic.get(key)
            self._h1270_last_local_status_monotonic[key] = now_monotonic
            if previous_status is None:
                self._schedule_h1270_physical_state_refresh(
                    device, reason="first_lan_status"
                )
            elif now_monotonic - previous_status > 15.0:
                gap = now_monotonic - previous_status
                self._invalidate_h1270_physical_state(
                    device, f"lan_status_gap_{gap:.1f}s"
                )
                self._schedule_h1270_physical_state_refresh(
                    device, reason="lan_reconnect_after_gap"
                )
            elif (
                len(self._h1270_zone_state_known.get(key, set())) < 2
                or key not in self._h1270_physical_visual_known
                or bool(self._h1270_zone_pending_state.get(key))
            ):
                # A proxy/adapter may have been unavailable during setup. Keep
                # retrying while physical state is unknown OR an optimistic
                # power command is still awaiting AC03 confirmation. The task
                # coalescer prevents overlapping BLE connections.
                self._schedule_h1270_physical_state_refresh(
                    device, reason="physical_state_missing_retry"
                )

        raw_pt = _decode_b64(payload.get("pt"))
        pt_hex = raw_pt.hex() if raw_pt else None

        # Some firmware revisions can surface the compact B2 status inside a
        # status/devStatus PT envelope instead of a dedicated razer datagram.
        # Accept it here too, but only when the full packet passes the strict
        # B2 parser/checksum; ordinary status PT blobs are untouched.
        if raw_pt:
            try:
                parse_razer_status_packet(raw_pt)
            except ValueError:
                pass
            else:
                self._record_h1270_razer_packet(device, raw_pt)

        record = {
            "command": command,
            "onOff": payload.get("onOff"),
            "brightness": payload.get("brightness"),
            "color": payload.get("color"),
            "colorTemInKelvin": payload.get("colorTemInKelvin"),
            "pt_hex": pt_hex,
        }
        self._last_local_status[key] = record
        self._append_history(device, record)

        # Record only actual PT transitions. This is passive: the blob came
        # from the lamp's ordinary status reply and causes no extra command.
        if raw_pt and self._last_passive_pt_hex.get(key) != pt_hex:
            previous = self._last_passive_pt_raw.get(key)
            sequence = self._pt_transition_seq.get(key, 0) + 1
            self._pt_transition_seq[key] = sequence

            transition = {
                "sequence": sequence,
                "time": datetime.now(timezone.utc).isoformat(),
                "fixture_state": {
                    "on": _bool_value(payload.get("onOff"), device.on),
                    "brightness": payload.get("brightness"),
                    "color": payload.get("color"),
                    "color_temperature": payload.get("colorTemInKelvin"),
                },
                "blob": frame_summary(raw_pt),
                "diff_from_previous": diff_summary(previous, raw_pt),
            }

            transitions = self._pt_transitions.setdefault(key, [])
            transitions.append(transition)
            if len(transitions) > MAX_PT_TRANSITIONS:
                del transitions[:-MAX_PT_TRANSITIONS]

            self._last_passive_pt_hex[key] = pt_hex
            self._last_passive_pt_raw[key] = raw_pt

            diff = transition["diff_from_previous"]
            _LOGGER.info(
                "H1270 passive PT #%d changed: len=%d changed=%s offsets=%s hex=%s",
                sequence,
                len(raw_pt),
                diff["changed_count"],
                diff["changed_offsets"][:24],
                pt_hex,
            )

        fixture_on = _bool_value(payload.get("onOff"), device.on)
        previous_fixture = self._h1270_fixture_reported_on.get(key)
        self._h1270_fixture_reported_on[key] = bool(fixture_on)
        self._h1270_fixture_reported_at[key] = datetime.now(timezone.utc).isoformat()
        if fixture_on:
            self._h1270_master_forced_off.discard(key)
        reported_brightness = payload.get("brightness")
        if (
            reported_brightness is not None
            and key not in self._h1270_normal_visual_in_progress
            and int(reported_brightness) < 100
        ):
            # A merged/external controller changed the shared native ceiling.
            # Re-normalize before the next independent zone brightness write.
            self._h1270_global_level_normalized.discard(key)

        # Fixture-wide LAN onOff never seeds Main/Halo. The authenticated AC03
        # read (or a command sent by this runtime) is the only zone-state source.

        if previous_fixture is None or previous_fixture != bool(fixture_on):
            if previous_fixture is not None:
                self._invalidate_h1270_physical_state(
                    device, "fixture_lan_power_transition"
                )
                self._schedule_h1270_physical_state_refresh(
                    device, reason="fixture_lan_power_transition"
                )
            self.async_set_updated_data(self.devices)

        event = self._initial_state_events.get(key)
        if event is not None:
            event.set()

        # Screen Sync is backend-owned and independent of the Studio card.
        # Reconcile external/app/HA power changes against an armed receiver.
        if (
            device.sku.upper() == H1270_SKU
            and key in self._h1270_screen_sync_protocols
        ):
            self._hass.async_create_task(
                self._async_reconcile_h1270_screen_sync(
                    device, lamp_on=fixture_on
                ),
                f"govee_h1270_screen_sync_power_{key}",
            )

    def _record_h1270_razer_packet(
        self, device: GoveeDevice, packet: bytes
    ) -> None:
        """Record decoded B2 Razer status replies without guessing other Bx data."""
        try:
            enabled = parse_razer_status_packet(packet)
        except ValueError:
            return
        key = self._fingerprint(device)
        state = self._h1270_razer_state.setdefault(key, {})
        state.update(
            {
                "enabled": enabled,
                "commanded_enabled": state.get("commanded_enabled"),
                "reported_enabled": enabled,
                "reported_status": "enabled" if enabled else "disabled",
                "status_source": "razer_b2_lan",
                "reported_at": datetime.now(timezone.utc).isoformat(),
                "last_b2_packet_hex": packet.hex(),
            }
        )
        waiter = self._h1270_razer_status_events.get(key)
        if waiter is not None:
            waiter.set()
        if not enabled:
            state["owner"] = None
            self._stop_h1270_razer_stream_task(key)
        else:
            # Production Screen Sync uses native 33/05 output and requires B1
            # Razer mode to be OFF because B1 blanks Main. If an external app
            # or diagnostic action enables Razer while Screen Sync is armed,
            # immediately reconcile back to the native renderer.
            protocol = self._h1270_screen_sync_protocols.get(key)
            if (
                protocol is not None
                and self.h1270_screen_sync_effective_lamp_on(device)
                and key not in self._h1270_master_power_in_progress
            ):
                self._hass.async_create_task(
                    self._async_reconcile_h1270_screen_sync(device),
                    f"govee_h1270_screen_sync_razer_guard_{key}",
                )
        self.async_set_updated_data(self.devices)

    def local_status(self, device: GoveeDevice) -> dict[str, Any] | None:
        return self._last_local_status.get(self._fingerprint(device))

    def status_history(self, device: GoveeDevice) -> list[dict[str, Any]]:
        return list(self._status_history.get(self._fingerprint(device), []))

    def passive_pt_transitions(
        self, device: GoveeDevice
    ) -> list[dict[str, Any]]:
        """Return bounded, byte-diffed passive PT transition history."""
        return list(self._pt_transitions.get(self._fingerprint(device), []))

    @property
    def passive_capture_version(self) -> int:
        return PASSIVE_CAPTURE_VERSION

    def h1270_ble_address(self, device: GoveeDevice) -> str | None:
        """Return the BLE MAC encoded in the H1270's Govee fingerprint."""
        return ble_address_from_fingerprint(device.fingerprint)

    def h1270_ble_probe_result(
        self, device: GoveeDevice
    ) -> dict[str, Any] | None:
        result = self._h1270_ble_probe_results.get(self._fingerprint(device))
        return dict(result) if result else None

    def h1270_render_mode_info(
        self, device: GoveeDevice
    ) -> dict[str, Any] | None:
        """Return effective renderer first, with physical AA05 evidence when known."""
        key = self._fingerprint(device)
        screen = self._h1270_screen_sync_state.get(key, {})
        if (
            screen.get("armed")
            and screen.get("video_active")
            and screen.get("status") in {"starting", "receiving_video"}
        ):
            return {
                "render_mode": "screen_sync_native",
                "source": "integration_runtime",
                "observed_as": "native_33_05_main_plus_background",
                "mapping_basis": "active_screen_sync_runtime",
                "verified_physical": False,
            }

        result = self._h1270_ble_probe_results.get(key)
        if result:
            query = result.get("read_queries", {}).get("aa0501", {})
            reply_hex = query.get("reply_hex")
            if isinstance(reply_hex, str):
                try:
                    frame = bytes.fromhex(reply_hex)
                except ValueError:
                    pass
                else:
                    parsed = parse_aa05_render_status(frame)
                    parsed["source"] = "authenticated_ble_v2_manual_probe"
                    parsed["verified_physical"] = True
                    return parsed

        static_mode = self._h1270_production_results.get(f"{key}:static_mode_acquire")
        if isinstance(static_mode, dict) and static_mode.get("success"):
            return {
                "render_mode": "static_color_commanded",
                "source": "lan_command_unacknowledged",
                "observed_as": static_mode.get("expected_render_family"),
                "mapping_basis": "last_static_mode_acquire",
                "verified_physical": False,
            }
        return None

    @staticmethod
    def _h1270_zone_output_rgb(
        visual: dict[str, Any], rgb: tuple[int, int, int]
    ) -> tuple[int, int, int]:
        """Return the unscaled zone colour.

        H1270 uses the segmented 33/05/15/02 command for per-zone
        brightness, so RGB values must remain the retained full-level colour.
        This avoids cumulative/double dimming and lets 100% mean 100%.
        """
        return tuple(max(0, min(255, int(value))) for value in rgb)

    async def _async_h1270_ensure_full_native_level_locked(
        self, device: GoveeDevice
    ) -> None:
        """Reserve the shared 33/04 brightness layer as a 100% ceiling.

        Authenticated captures proved that shared/master brightness is retained
        independently of 15/02 segment brightness. Lowering it can therefore
        cap a zone that correctly reports 100%. Production independent control
        keeps this shared layer at 100 and never invents a composition formula.
        """
        key = self._fingerprint(device)
        if key in self._h1270_global_level_normalized:
            return
        if int(getattr(device, "brightness", 100) or 100) < 100:
            await device.set_brightness(100)
            await asyncio.sleep(0.04)
        self._h1270_global_level_normalized.add(key)

    async def _async_h1270_main_visual_locked(
        self,
        device: GoveeDevice,
        *,
        brightness: int | None,
        rgb: tuple[int, int, int] | None,
        color_temp_kelvin: int | None,
        ensure_power: bool = True,
    ) -> dict[str, Any]:
        """Apply Main appearance exclusively through the native 0x1000 mask."""
        visual = self._ensure_h1270_zone_visual_state(device, H1270_ZONE_MAIN)
        try:
            # Shared 33/04 is a separate retained layer. Keep it at 100% so a
            # zone that requests 100% through 15/02 can reach real full output.
            await self._async_h1270_ensure_full_native_level_locked(device)
            if ensure_power:
                await self.async_set_h1270_zone(device, H1270_ZONE_MAIN, True)
                await asyncio.sleep(0.06)

            frames: list[bytes] = []
            if rgb is not None:
                frames.append(
                    h1270_segment_color_frame(*rgb, H1270_MAIN_SEGMENT_MASK)
                )
            elif color_temp_kelvin is not None:
                frames.append(
                    h1270_segment_color_temperature_frame(
                        color_temp_kelvin, H1270_MAIN_SEGMENT_MASK
                    )
                )
            if brightness is not None:
                frames.append(
                    h1270_segment_brightness_frame(
                        brightness, H1270_MAIN_SEGMENT_MASK
                    )
                )

            # A no-visual turn-on restores the retained native mode.
            if not frames:
                if visual.get("color_mode") == "color_temp":
                    frames.append(
                        h1270_segment_color_temperature_frame(
                            int(visual.get("color_temp_kelvin") or 4000),
                            H1270_MAIN_SEGMENT_MASK,
                        )
                    )
                else:
                    frames.append(
                        h1270_segment_color_frame(
                            *self._h1270_safe_normal_rgb(device, H1270_ZONE_MAIN),
                            H1270_MAIN_SEGMENT_MASK,
                        )
                    )

            sent = await self._async_h1270_send_frames_lan_first(
                device,
                frames=tuple(frames),
                expected_prefix=b"\x33\x05",
                label="h1270_main_visual_native",
            )
            if not sent.get("success"):
                return sent

            self._update_h1270_zone_visual_state(
                device,
                H1270_ZONE_MAIN,
                brightness=brightness,
                rgb=rgb,
                color_temp_kelvin=color_temp_kelvin,
                color_temp_rendering=(
                    "native_15_01_kelvin" if color_temp_kelvin is not None else None
                ),
                source="retained_local_zone_control",
            )
            visual["brightness_strategy"] = "segmented_15_02_native_relative"
            visual["native_master_ceiling_percent"] = 100
            transport = {
                **sent,
                "segment_mask_hex": "1000",
                "brightness_strategy": "segmented_15_02_native_relative",
                "native_master_ceiling_percent": 100,
                "background_power_command_sent": False,
            }
            result: dict[str, Any] = {
                "success": True,
                "zone": H1270_ZONE_MAIN,
                "other_zone_restored": False,
                "background_power_command_sent": False,
                "brightness": brightness,
                "rgb": list(rgb) if rgb is not None else None,
                "color_temp_kelvin": color_temp_kelvin,
                "visual_transport": transport,
            }
            if color_temp_kelvin is not None:
                result["color_temp_transport"] = {
                    **transport,
                    "rendering": "native_15_01_kelvin",
                    "requested_kelvin": color_temp_kelvin,
                    "companion_rgb": list(
                        h1270_cct_companion_rgb(color_temp_kelvin)
                    ),
                }
            elif rgb is not None:
                result["rgb_transport"] = transport
            key = self._fingerprint(device)
            self._h1270_production_results[f"{key}:zone:{H1270_ZONE_MAIN}"] = result
            return result
        finally:
            self.async_set_updated_data(self.devices)
            self._schedule_post_write_refresh(device)

    @staticmethod
    def _h1270_background_output_rgb(
        visual: dict[str, Any], rgb: tuple[int, int, int]
    ) -> tuple[int, int, int]:
        """Backward-compatible alias for the shared masked-zone scaler."""
        return GoveeLocalApiCoordinator._h1270_zone_output_rgb(visual, rgb)

    def _h1270_background_output_frames(
        self, visual: dict[str, Any], colors: tuple[tuple[int, int, int], ...]
    ) -> tuple[bytes, ...]:
        """Build normal halo output; Screen Sync never uses this retained gain."""
        if len(colors) != 12:
            raise ValueError("H1270 Background requires exactly 12 colors")
        output = tuple(
            self._h1270_background_output_rgb(visual, rgb) for rgb in colors
        )
        if len(set(output)) == 1:
            return (
                h1270_segment_color_frame(
                    *output[0], H1270_BACKGROUND_ALL_SEGMENTS_MASK
                ),
            )
        return tuple(
            h1270_segment_color_frame(*rgb, 1 << index)
            for index, rgb in enumerate(output)
        )

    async def _async_h1270_background_visual_locked(
        self,
        device: GoveeDevice,
        *,
        brightness: int | None,
        rgb: tuple[int, int, int] | None,
        color_temp_kelvin: int | None,
        ensure_power: bool = True,
    ) -> dict[str, Any]:
        """Apply whole-Halo appearance through mask 0x0fff without touching Main."""
        visual = self._ensure_h1270_zone_visual_state(
            device, H1270_ZONE_BACKGROUND
        )
        try:
            await self._async_h1270_ensure_full_native_level_locked(device)
            if ensure_power:
                await self.async_set_h1270_zone(device, H1270_ZONE_BACKGROUND, True)
                await asyncio.sleep(0.06)

            frames: list[bytes] = []
            restored_parent_sections: dict[int, dict[str, Any]] = {}
            brightness_only_parent = (
                brightness is not None
                and rgb is None
                and color_temp_kelvin is None
            )

            # A Background light.turn_on carrying only brightness is still a
            # parent write. Restore any individually OFF/black Halo children
            # first, preserving each retained RGB/CCT mode, then apply the one
            # proven all-Halo 15/02 brightness frame. This converges all twelve
            # children without flattening mixed colors or touching Main.
            if brightness_only_parent:
                colors = tuple(visual["section_colors"])
                last_nonblack = tuple(visual["section_last_nonblack"])
                modes = tuple(visual.get("section_color_modes", ("rgb",) * 12))
                temperatures = tuple(
                    visual.get("section_color_temp_kelvin", (4000,) * 12)
                )
                for section in range(12):
                    if any(colors[section]):
                        continue
                    mask = 1 << section
                    if modes[section] == "color_temp":
                        kelvin = h1270_normalize_color_temperature_kelvin(
                            int(temperatures[section])
                        )
                        frames.append(
                            h1270_segment_color_temperature_frame(kelvin, mask)
                        )
                        restored_parent_sections[section] = {
                            "color_temp_kelvin": kelvin
                        }
                    else:
                        restore_rgb = tuple(int(v) for v in last_nonblack[section])
                        if not any(restore_rgb):
                            restore_rgb = (255, 255, 255)
                        frames.append(h1270_segment_color_frame(*restore_rgb, mask))
                        restored_parent_sections[section] = {"rgb": restore_rgb}

            if rgb is not None:
                frames.append(
                    h1270_segment_color_frame(
                        *rgb, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                    )
                )
            elif color_temp_kelvin is not None:
                frames.append(
                    h1270_segment_color_temperature_frame(
                        color_temp_kelvin, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                    )
                )
            if brightness is not None:
                frames.append(
                    h1270_segment_brightness_frame(
                        brightness, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                    )
                )

            if not frames:
                # Restore all retained section appearances. Uniform native CCT
                # can use one frame; mixed sections are restored one-by-one.
                if visual.get("sections_uniform", True) and visual.get(
                    "color_mode"
                ) == "color_temp":
                    frames.append(
                        h1270_segment_color_temperature_frame(
                            int(visual.get("color_temp_kelvin") or 4000),
                            H1270_BACKGROUND_ALL_SEGMENTS_MASK,
                        )
                    )
                else:
                    modes = tuple(visual.get("section_color_modes", ("rgb",) * 12))
                    colors = tuple(visual["section_colors"])
                    temperatures = tuple(
                        visual.get("section_color_temp_kelvin", (4000,) * 12)
                    )
                    for section in range(12):
                        mask = 1 << section
                        if modes[section] == "color_temp":
                            frames.append(
                                h1270_segment_color_temperature_frame(
                                    int(temperatures[section]), mask
                                )
                            )
                        else:
                            color = colors[section]
                            if not any(color):
                                color = visual["section_last_nonblack"][section]
                            frames.append(h1270_segment_color_frame(*color, mask))

            sent = await self._async_h1270_send_frames_lan_first(
                device,
                frames=tuple(frames),
                expected_prefix=b"\x33\x05",
                label="h1270_background_visual_native",
            )
            if not sent.get("success"):
                return sent

            self._update_h1270_zone_visual_state(
                device,
                H1270_ZONE_BACKGROUND,
                brightness=brightness,
                rgb=rgb,
                color_temp_kelvin=color_temp_kelvin,
                color_temp_rendering=(
                    "native_15_01_kelvin" if color_temp_kelvin is not None else None
                ),
                source="retained_local_zone_control",
            )
            if restored_parent_sections:
                self._update_h1270_background_section_visuals(
                    device,
                    restored_parent_sections,
                    source="background_parent_brightness_restore",
                )
            visual["brightness_strategy"] = "segmented_15_02_native_relative"
            visual["native_master_ceiling_percent"] = 100
            transport = {
                **sent,
                "segment_mask_hex": "0fff",
                "brightness_strategy": "segmented_15_02_native_relative",
                "native_master_ceiling_percent": 100,
                "main_power_command_sent": False,
            }
            result: dict[str, Any] = {
                "success": True,
                "zone": H1270_ZONE_BACKGROUND,
                "other_zone_restored": False,
                "main_power_command_sent": False,
                "brightness": brightness,
                "rgb": list(rgb) if rgb is not None else None,
                "color_temp_kelvin": color_temp_kelvin,
                "parent_restored_sections": sorted(restored_parent_sections),
                "visual_transport": transport,
            }
            if color_temp_kelvin is not None:
                result["color_temp_transport"] = {
                    **transport,
                    "rendering": "native_15_01_kelvin",
                    "requested_kelvin": color_temp_kelvin,
                    "companion_rgb": list(
                        h1270_cct_companion_rgb(color_temp_kelvin)
                    ),
                }
            elif rgb is not None:
                result["rgb_transport"] = transport
            key = self._fingerprint(device)
            self._h1270_production_results[
                f"{key}:zone:{H1270_ZONE_BACKGROUND}"
            ] = result
            return result
        finally:
            self.async_set_updated_data(self.devices)
            self._schedule_post_write_refresh(device)

    async def async_h1270_set_zone_light(
        self,
        device: GoveeDevice,
        zone: int,
        *,
        brightness: int | None = None,
        rgb: tuple[int, int, int] | None = None,
        color_temp_kelvin: int | None = None,
        ensure_power: bool = True,
    ) -> dict[str, Any]:
        """Apply an independent zone appearance without touching its peer.

        Main uses mask 0x1000 and Background uses mask 0x0fff. Brightness uses
        native 15/02 and Kelvin uses native 15/01, so neither path power-toggles
        or visually mutates the peer. RGB takes precedence over CCT.
        """
        if device.sku.upper() != H1270_SKU:
            raise ValueError("H1270 zone-light control is H1270-only")
        if zone not in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND):
            raise ValueError("invalid H1270 zone")
        if rgb is not None:
            rgb = tuple(int(value) for value in rgb)
            if len(rgb) != 3 or any(value < 0 or value > 255 for value in rgb):
                raise ValueError("RGB must contain three values in 0..255")
            color_temp_kelvin = None
        if brightness is not None:
            brightness = max(1, min(100, int(brightness)))
        if color_temp_kelvin is not None:
            color_temp_kelvin = h1270_normalize_color_temperature_kelvin(
                color_temp_kelvin
            )
        has_visual_write = any(
            value is not None for value in (brightness, rgb, color_temp_kelvin)
        )
        key = self._fingerprint(device)
        other = (
            H1270_ZONE_BACKGROUND if zone == H1270_ZONE_MAIN else H1270_ZONE_MAIN
        )

        async with self._async_h1270_normal_visual_transaction(device):
            # Recheck after waiting for the lock, not just when the call starts.
            if (
                has_visual_write
                and self.h1270_screen_sync_blocks_visual_writes(device)
            ):
                zone_was_on = self.zone_state(device, zone)
                self._record_h1270_suppressed_visual_write(
                    device,
                    f"zone_{zone}_visual",
                    {
                        "brightness": brightness,
                        "rgb": list(rgb) if rgb is not None else None,
                        "color_temp_kelvin": color_temp_kelvin,
                        "zone_was_on": zone_was_on,
                        "power_preserved": True,
                    },
                )
                return {
                    "success": True,
                    "zone": zone,
                    "screen_sync_owned": True,
                    "visual_write_suppressed": True,
                    "zone_was_on": zone_was_on,
                    "power_changed": False,
                }
            if has_visual_write:
                await self.async_clear_h1270_effect(
                    device, "main" if zone == H1270_ZONE_MAIN else "background"
                )
            if has_visual_write:
                if zone == H1270_ZONE_BACKGROUND:
                    return await self._async_h1270_background_visual_locked(
                        device, brightness=brightness, rgb=rgb,
                        color_temp_kelvin=color_temp_kelvin,
                        ensure_power=ensure_power,
                    )
                return await self._async_h1270_main_visual_locked(
                    device, brightness=brightness, rgb=rgb,
                    color_temp_kelvin=color_temp_kelvin,
                    ensure_power=ensure_power,
                )

            # A power-only request addresses only its own 33/30 zone.
            transport = await self.async_set_h1270_zone(device, zone, True)
            self.async_set_updated_data(self.devices)
            self._schedule_post_write_refresh(device)
            result = {
                "success": True, "zone": zone, "enabled": True,
                "power_transport": transport, "other_zone_restored": False,
            }
            self._h1270_production_results[f"{key}:zone:{zone}"] = result
            return result

    async def async_h1270_set_background_section(
        self,
        device: GoveeDevice,
        section: int,
        rgb: tuple[int, int, int] | None = None,
        *,
        brightness: int | None = None,
        color_temp_kelvin: int | None = None,
    ) -> dict[str, Any]:
        """Set one Halo section's RGB, brightness and/or native CCT."""
        if not 0 <= section < 12:
            raise ValueError("H1270 Background section must be 0..11")
        if rgb is not None:
            rgb = tuple(int(value) for value in rgb)
            if len(rgb) != 3 or any(value < 0 or value > 255 for value in rgb):
                raise ValueError("RGB must contain three values in 0..255")
            color_temp_kelvin = None
        if brightness is not None:
            brightness = max(1, min(100, int(brightness)))
        if color_temp_kelvin is not None:
            color_temp_kelvin = h1270_normalize_color_temperature_kelvin(
                color_temp_kelvin
            )
        if rgb is None and brightness is None and color_temp_kelvin is None:
            raise ValueError("section control requires RGB, brightness or color temperature")

        key = self._fingerprint(device)
        mask = 1 << section
        async with self._async_h1270_normal_visual_transaction(device):
            if self.h1270_screen_sync_blocks_visual_writes(device):
                self._record_h1270_suppressed_visual_write(
                    device,
                    f"background_section_{section}_visual",
                    {
                        "rgb": list(rgb) if rgb is not None else None,
                        "brightness": brightness,
                        "color_temp_kelvin": color_temp_kelvin,
                    },
                )
                return {
                    "success": True,
                    "visual_write_suppressed": True,
                    "screen_sync_owned": True,
                }
            await self.async_clear_h1270_effect(device, "background")
            await self._async_h1270_ensure_full_native_level_locked(device)

            # Black means section OFF and must not power an otherwise OFF Halo on.
            makes_visible = (
                (rgb is not None and any(rgb))
                or color_temp_kelvin is not None
                or brightness is not None
            )
            if makes_visible and not self.zone_state(device, H1270_ZONE_BACKGROUND):
                await self.async_set_h1270_zone(
                    device, H1270_ZONE_BACKGROUND, True
                )
                await asyncio.sleep(0.06)

            frames: list[bytes] = []
            if rgb is not None:
                frames.append(h1270_segment_color_frame(*rgb, mask))
            elif color_temp_kelvin is not None:
                frames.append(
                    h1270_segment_color_temperature_frame(color_temp_kelvin, mask)
                )
            if brightness is not None:
                frames.append(h1270_segment_brightness_frame(brightness, mask))

            result = await self._async_h1270_send_frames_lan_first(
                device,
                frames=tuple(frames),
                expected_prefix=b"\x33\x05",
                label=f"h1270_background_section_{section}_native",
            )
            result = {
                **result,
                "section": section,
                "segment_mask_hex": f"{mask:04x}",
                # Govee Home capture 2026-09-07 physically proved single-bit
                # section masks for RGB, 15/02 brightness and native 15/01 CCT.
                "per_section_brightness_transport": (
                    "15_02_single_bit_mask_govee_home_captured"
                    if brightness is not None else None
                ),
                "per_section_cct_transport": (
                    "15_01_single_bit_mask_govee_home_captured"
                    if color_temp_kelvin is not None else None
                ),
            }
            self._h1270_production_results[
                f"{key}:background_section:{section}"
            ] = result
            if result.get("success"):
                update: dict[str, Any] = {}
                if brightness is not None:
                    update["brightness"] = brightness
                if rgb is not None:
                    update["rgb"] = rgb
                elif color_temp_kelvin is not None:
                    update["color_temp_kelvin"] = color_temp_kelvin
                self._update_h1270_background_section_visuals(
                    device,
                    {section: update},
                    source="retained_local_section_control",
                )
                self.async_set_updated_data(self.devices)
                self._schedule_post_write_refresh(device)
            return result

    async def async_h1270_restore_background_sections(
        self,
        device: GoveeDevice,
        *,
        schedule_refresh: bool = True,
        turn_on_all_sections: bool = False,
        ensure_power: bool = True,
    ) -> dict[str, Any]:
        """Restore retained Halo sections; merged ON may resurrect OFF sections."""
        key = self._fingerprint(device)
        async with self._async_h1270_normal_visual_transaction(device):
            if self.h1270_screen_sync_blocks_visual_writes(device):
                self._record_h1270_suppressed_visual_write(
                    device, "background_section_restore", "12 retained sections"
                )
                return {
                    "success": True,
                    "visual_write_suppressed": True,
                    "screen_sync_owned": True,
                }
            await self.async_clear_h1270_effect(device, "background")
            await self._async_h1270_ensure_full_native_level_locked(device)
            if ensure_power and not self.zone_state(device, H1270_ZONE_BACKGROUND):
                await self.async_set_h1270_zone(
                    device, H1270_ZONE_BACKGROUND, True
                )
                await asyncio.sleep(0.06)

            state = self._ensure_h1270_zone_visual_state(
                device, H1270_ZONE_BACKGROUND
            )
            colors = tuple(state["section_colors"])
            levels = tuple(int(value) for value in state["section_brightness"])
            modes = tuple(str(value) for value in state["section_color_modes"])
            temperatures = tuple(
                int(value) for value in state["section_color_temp_kelvin"]
            )
            frames: list[bytes] = []
            for section in range(12):
                mask = 1 << section
                if modes[section] == "color_temp":
                    frames.append(
                        h1270_segment_color_temperature_frame(
                            temperatures[section], mask
                        )
                    )
                else:
                    color = colors[section]
                    if turn_on_all_sections and not any(color):
                        color = tuple(state["section_last_nonblack"][section])
                    frames.append(h1270_segment_color_frame(*color, mask))
                frames.append(
                    h1270_segment_brightness_frame(levels[section], mask)
                )

            result = await self._async_h1270_send_frames_lan_first(
                device,
                frames=tuple(frames),
                expected_prefix=b"\x33\x05",
                label="h1270_background_restore_12_sections",
                schedule_refresh=schedule_refresh,
            )
            result = {
                **result,
                "section_count": 12,
                "frame_count": len(frames),
                "preserved_mixed_state": True,
            }
            self._h1270_production_results[
                f"{key}:background_section_restore"
            ] = result
            if result.get("success") and turn_on_all_sections:
                updates: dict[int, dict[str, Any]] = {}
                for section in range(12):
                    if modes[section] == "color_temp":
                        continue
                    if not any(colors[section]):
                        updates[section] = {
                            "rgb": tuple(state["section_last_nonblack"][section])
                        }
                if updates:
                    self._update_h1270_background_section_visuals(
                        device,
                        updates,
                        source="merged_turn_on_restore",
                    )
            if result.get("success") and schedule_refresh:
                self.async_set_updated_data(self.devices)
            return result

    async def async_h1270_set_background_segments(
        self,
        device: GoveeDevice,
        colors: tuple[tuple[int, int, int], ...],
        *,
        schedule_refresh: bool = True,
    ) -> dict[str, Any]:
        """Set twelve sections and commit one shared state after the batch."""
        if len(colors) != 12:
            raise ValueError("H1270 Background requires exactly 12 colors")
        if any(
            len(rgb) != 3 or any(value < 0 or value > 255 for value in rgb)
            for rgb in colors
        ):
            raise ValueError("RGB must contain three values in 0..255")
        key = self._fingerprint(device)
        async with self._async_h1270_normal_visual_transaction(device):
            if self.h1270_screen_sync_blocks_visual_writes(device):
                self._record_h1270_suppressed_visual_write(
                    device, "background_strip_visual", "12 sections"
                )
                return {
                    "success": True,
                    "visual_write_suppressed": True,
                    "screen_sync_owned": True,
                }
            await self.async_clear_h1270_effect(device, "background")
            await self._async_h1270_ensure_full_native_level_locked(device)
            if any(any(rgb) for rgb in colors) and not self.zone_state(
                device, H1270_ZONE_BACKGROUND
            ):
                await self.async_set_h1270_zone(device, H1270_ZONE_BACKGROUND, True)
                await asyncio.sleep(0.06)
            visual = self._ensure_h1270_zone_visual_state(
                device, H1270_ZONE_BACKGROUND
            )
            # Keep section ordering here for the existing strip service contract.
            frames = tuple(
                h1270_segment_color_frame(
                    *self._h1270_background_output_rgb(visual, rgb), 1 << index
                )
                for index, rgb in enumerate(colors)
            )
            result = await self._async_h1270_send_frames_lan_first(
                device,
                frames=frames,
                expected_prefix=b"\x33\x05",
                label="h1270_background_strip_rgb",
                schedule_refresh=schedule_refresh,
            )
            self._h1270_production_results[f"{key}:background_strip_drawing"] = result
            if result.get("success"):
                self._update_h1270_background_section_colors(
                    device, dict(enumerate(colors)), source="retained_local_strip_control"
                )
                # Studio live drawing can be rapid. Preserve its existing
                # no-per-frame-publication contract; normal calls publish once.
                if schedule_refresh:
                    self.async_set_updated_data(self.devices)
            return result

    @staticmethod
    def _sync_read_h1270_png(
        path_value: str,
        normalize_static: bool = False,
    ) -> bytes:
        """Read/validate one PNG. MUST run in an executor.

        For static A4 resources, normalize the primary PNG to an uncompressed
        28x28 RGB PNG. This is the representation used by the first arbitrary
        generated static fixture that was physically proven on the H1270 and
        prevents very small/sparse drawings from collapsing to a single A4
        FFFF packet.
        """
        root = Path("/config/www/h1270").resolve()
        path = Path(path_value).resolve()
        if path != root and root not in path.parents:
            raise ValueError(
                "H1270 image files must be inside /config/www/h1270"
            )
        if path.suffix.lower() != ".png":
            raise ValueError("H1270 matrix content must be PNG")

        data = path.read_bytes()
        if len(data) > 256 * 1024:
            raise ValueError("H1270 PNG exceeds 256 KiB")
        if data[:8] != b"\x89PNG\r\n\x1a\n" or len(data) < 33:
            raise ValueError("invalid PNG")

        ihdr_len = struct.unpack(">I", data[8:12])[0]
        if ihdr_len != 13 or data[12:16] != b"IHDR":
            raise ValueError("invalid PNG IHDR")

        width, height = struct.unpack(">II", data[16:24])
        bit_depth = data[24]
        color_type = data[25]
        interlace = data[28]
        if (width, height) != (28, 28):
            raise ValueError(
                f"H1270 PNG must be exactly 28x28, got {width}x{height}"
            )
        if bit_depth != 8 or color_type != 2 or interlace != 0:
            raise ValueError(
                "H1270 PNG must be non-interlaced 8-bit RGB "
                "(PNG color type 2)"
            )

        if normalize_static:
            with Image.open(BytesIO(data)) as source:
                image = source.convert("RGB")
            output = BytesIO()
            image.save(
                output,
                format="PNG",
                compress_level=0,
                optimize=False,
            )
            data = output.getvalue()

        return data

    @classmethod
    def _sync_load_h1270_animation_directory(
        cls, directory: str
    ) -> tuple[str, tuple[bytes, ...]]:
        """Resolve/list/read an animation directory entirely off-loop."""
        root = Path("/config/www/h1270").resolve()
        directory_path = Path(directory).resolve()
        if directory_path != root and root not in directory_path.parents:
            raise ValueError(
                "H1270 animation directory must be inside /config/www/h1270"
            )
        if not directory_path.is_dir():
            raise ValueError("H1270 animation directory does not exist")

        paths = sorted(directory_path.glob("*.png"))
        if not paths:
            raise ValueError(
                "H1270 animation directory contains no PNG files"
            )
        if len(paths) > 30:
            raise ValueError("H1270 animation is limited to 30 PNG frames")

        pngs = tuple(cls._sync_read_h1270_png(str(path)) for path in paths)
        return directory_path.name, pngs

    def _h1270_effect_blank_frames(
        self, target_zone: str
    ) -> tuple[bytes, ...]:
        """Return black RGB frames that blank a target without powering it off."""
        if target_zone == "main":
            masks = (H1270_MAIN_SEGMENT_MASK,)
        elif target_zone == "background":
            masks = (H1270_BACKGROUND_ALL_SEGMENTS_MASK,)
        elif target_zone == "both":
            # Keep the two physically established masks separate instead of
            # inventing a new all-zones command.  These writes are pure RGB=0
            # and therefore do not change either zone's logical power state.
            masks = (
                H1270_MAIN_SEGMENT_MASK,
                H1270_BACKGROUND_ALL_SEGMENTS_MASK,
            )
        else:
            raise ValueError(
                "target_zone must be main, background or both"
            )
        return tuple(
            h1270_segment_color_frame(0, 0, 0, mask) for mask in masks
        )

    async def _async_h1270_stage_effect_blank(
        self,
        device: GoveeDevice,
        target_zone: str,
        *,
        label: str,
    ) -> dict[str, Any]:
        """Stage black while preserving logical power before effect activation.

        This is intentionally a color write, never a zone/master OFF command.
        When the fixture is currently off the black color is staged first, so
        the subsequent required ON transition reveals black rather than the
        previously retained normal-light color while A4/Razer starts.
        """
        frames = self._h1270_effect_blank_frames(target_zone)
        result = await self._async_h1270_send_frames_lan_first(
            device,
            frames=frames,
            expected_prefix=b"\x33\x05",
            label=f"{label}_preblank",
            # Do not publish/refresh the temporary black transition.  The A4 or
            # Razer activation that follows owns the externally visible state.
            schedule_refresh=False,
        )
        result["blank_target"] = target_zone
        result["logical_power_changed"] = False
        return result

    async def _async_prepare_h1270_a4_target(
        self,
        device: GoveeDevice,
        target_zone: str,
        *,
        preblank: bool = True,
        label: str = "h1270_a4",
    ) -> dict[str, Any]:
        preblank_result: dict[str, Any] | None = None
        if preblank:
            # Stage black BEFORE any required zone ON command.  This prevents
            # the first-use white/normal-color flash while keeping the target
            # logically powered throughout the visible blank -> effect swap.
            preblank_result = await self._async_h1270_stage_effect_blank(
                device, target_zone, label=label
            )
            if not preblank_result.get("success"):
                return {
                    "success": False,
                    "stage": "preblank",
                    "preblank": preblank_result,
                    "error": preblank_result.get("error")
                    or "H1270 effect preblank failed",
                }
            await asyncio.sleep(0.03)

        if target_zone == "main":
            await self.async_set_h1270_zone(
                device, H1270_ZONE_BACKGROUND, False
            )
            await self.async_set_h1270_zone(device, H1270_ZONE_MAIN, True)
        elif target_zone == "background":
            await self.async_set_h1270_zone(device, H1270_ZONE_MAIN, False)
            await self.async_set_h1270_zone(
                device, H1270_ZONE_BACKGROUND, True
            )
        elif target_zone == "both":
            await self.async_set_h1270_zone(device, H1270_ZONE_MAIN, True)
            await self.async_set_h1270_zone(
                device, H1270_ZONE_BACKGROUND, True
            )
        else:
            raise ValueError(
                "target_zone must be main, background or both"
            )
        await asyncio.sleep(0.10)
        return {
            "success": True,
            "preblank": preblank_result,
            "transition": "blank_to_effect" if preblank else "continuous_effect_update",
        }

    async def async_h1270_upload_static_file(
        self,
        device: GoveeDevice,
        *,
        path: str,
        aux_path: str | None,
        target_zone: str,
        primary_brightness: int = 100,
        aux_effect: int = 4,
        aux_speed: int = 76,
        aux_brightness: int = 100,
        aux_cycle_ms: int = 10_000,
        preblank: bool = True,
    ) -> dict[str, Any]:
        """Upload local PRIMARY/AUX 28x28 PNG resources through verified BLE-v2."""
        primary = await self._hass.async_add_executor_job(
            self._sync_read_h1270_png, path, True
        )
        aux = (
            await self._hass.async_add_executor_job(
                self._sync_read_h1270_png, aux_path
            )
            if aux_path
            else None
        )
        key = self._fingerprint(device)
        result = await self._async_h1270_upload_static_content(
            device,
            primary_png=primary,
            aux_png=aux,
            target_zone=target_zone,
            label=f"custom static {Path(path).name} -> {target_zone}",
            primary_brightness=primary_brightness,
            aux_effect=aux_effect,
            aux_speed=aux_speed,
            aux_brightness=aux_brightness,
            aux_cycle_ms=aux_cycle_ms,
            preblank=preblank,
        )
        result["source_path"] = path
        result["aux_path"] = aux_path
        self._h1270_production_results[f"{key}:custom_static"] = result
        await self.async_request_refresh()
        return result

    async def async_h1270_upload_animation_directory(
        self,
        device: GoveeDevice,
        *,
        directory: str,
        target_zone: str,
    ) -> dict[str, Any]:
        """Upload a PNG frame animation through verified authenticated BLE-v2."""
        directory_name, pngs = await self._hass.async_add_executor_job(
            self._sync_load_h1270_animation_directory, directory
        )
        key = self._fingerprint(device)
        result = await self._async_h1270_upload_animation_content(
            device,
            pngs=pngs,
            target_zone=target_zone,
            label=(
                f"custom animation {directory_name} "
                f"({len(pngs)} frames) -> {target_zone}"
            ),
        )
        result["directory"] = directory
        self._h1270_production_results[f"{key}:custom_animation"] = result
        await self.async_request_refresh()
        return result

    def h1270_effect_list(self) -> tuple[str, ...]:
        """Return all locally generated H1270 effects."""
        return H1270_EFFECT_NAMES

    def h1270_effect_categories(self) -> tuple[str, ...]:
        """Return effect categories in UI order."""
        return H1270_EFFECT_CATEGORIES

    def h1270_active_effect(
        self,
        device: GoveeDevice,
        target_zone: str,
    ) -> str | None:
        state = self._h1270_active_effects.get(
            self._fingerprint(device), {}
        )
        if target_zone == "both":
            main = state.get("main")
            background = state.get("background")
            return main if main and main == background else None
        return state.get(target_zone)

    def _set_h1270_active_effect(
        self,
        device: GoveeDevice,
        target_zone: str,
        effect: str | None,
    ) -> None:
        key = self._fingerprint(device)
        state = self._h1270_active_effects.setdefault(
            key, {"main": None, "background": None}
        )
        if target_zone in ("main", "both"):
            state["main"] = effect
        if target_zone in ("background", "both"):
            state["background"] = effect

    async def async_clear_h1270_effect(
        self,
        device: GoveeDevice,
        target_zone: str,
        *,
        cancel_solar: bool = True,
    ) -> None:
        """Clear tracked local effect and cancel an active solar task."""
        if cancel_solar:
            key = self._fingerprint(device)
            task = self._h1270_solar_tasks.get(key)
            if task is not None and not task.done():
                await self.async_stop_h1270_solar_effect(device)
        self._set_h1270_active_effect(device, target_zone, None)

    async def _async_h1270_send_frames_lan_first(
        self,
        device: GoveeDevice,
        *,
        frames: tuple[bytes, ...],
        expected_prefix: bytes | None,
        label: str,
        schedule_refresh: bool = True,
    ) -> dict[str, Any]:
        """Send H1270 command frames over ptReal, with authenticated BLE fallback."""
        controller = self._controller_for(device)
        fallback_reason: str | None = None
        if controller is not None:
            try:
                controller.send_h1270_ptreal_frames(device, frames)
                self._append_history(
                    device,
                    {
                        "command": label,
                        "transport": "lan",
                        "frame_count": len(frames),
                    },
                )
                if schedule_refresh:
                    self._schedule_post_write_refresh(device)
                return {
                    "success": True,
                    "transport": "lan",
                    "delivery": "udp_unacknowledged",
                    "frame_count": len(frames),
                }
            except Exception as err:
                fallback_reason = f"{type(err).__name__}: {err}"
                _LOGGER.warning(
                    "H1270 %s LAN send failed, falling back to BLE: %s",
                    label,
                    err,
                )
        else:
            fallback_reason = "no LAN controller currently owns the H1270"

        address = self.h1270_ble_address(device)
        if address is None:
            return {
                "success": False,
                "transport": "none",
                "fallback_reason": fallback_reason,
                "error": "H1270 BLE address unavailable after LAN path failed",
            }
        ble = await self._h1270_ble_probe.async_send_authenticated_frames(
            address,
            frames=tuple((frame, expected_prefix) for frame in frames),
            label=f"{label} BLE fallback",
        )
        ble["transport"] = "ble"
        ble["fallback_reason"] = fallback_reason
        return ble

    async def _async_h1270_upload_a4_lan_first(
        self,
        device: GoveeDevice,
        *,
        frames: tuple[bytes, ...],
        activation: bytes,
        label: str,
        ble_fallback: Callable[[], Any],
    ) -> dict[str, Any]:
        """Upload H1270 A4 bulk through the authenticated BLE-v2 path.

        H1270 accepts the small ptReal command family over LAN, but physical
        testing showed that a syntactically successful UDP A4 send may be
        silently ignored by the lamp.  UDP provides no application-level A4
        acknowledgement, so treating socket send success as upload success
        broke Studio Main and Live Main.

        Keep LAN-first for the proven small commands (power/zone/RGB/segments),
        but require the captured authenticated A4 58 + 33 05 acknowledgements
        for matrix resources until a verifiable H1270 LAN bulk protocol is
        established.
        """
        result = await ble_fallback()
        result["transport"] = "ble"
        result["fallback_reason"] = (
            "H1270 A4-over-LAN is unacknowledged and was physically observed "
            "to be silently ignored; authenticated BLE-v2 is required for "
            "verified matrix bulk until LAN bulk is reverse engineered"
        )
        return result

    async def _async_h1270_upload_static_content(
        self,
        device: GoveeDevice,
        *,
        primary_png: bytes,
        aux_png: bytes | None,
        target_zone: str,
        label: str,
        primary_brightness: int = 100,
        aux_effect: int = 4,
        aux_speed: int = 76,
        aux_brightness: int = 100,
        aux_cycle_ms: int = 10_000,
        preblank: bool = True,
        progress_cb: Callable[[str, int, str, dict[str, Any] | None], None] | None = None,
    ) -> dict[str, Any]:
        frames = build_a4_frames(
            build_static_payload(
                primary_png,
                aux_png if aux_png is not None else GENERATED_BLACK_PNG,
                primary_brightness=primary_brightness,
                aux_effect=aux_effect,
                aux_speed=aux_speed,
                aux_brightness=aux_brightness,
                aux_cycle_ms=aux_cycle_ms,
            )
        )
        address = self.h1270_ble_address(device)
        key = self._fingerprint(device)
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if progress_cb:
                progress_cb(
                    "prepare_target",
                    15,
                    "Preparing target; temporary black is expected" if preblank
                    else "Preparing target",
                    {"preblank": bool(preblank), "target_zone": target_zone},
                )
            preparation = await self._async_prepare_h1270_a4_target(
                device,
                target_zone,
                preblank=preblank,
                label=label,
            )
            if not preparation.get("success"):
                preparation["target_zone"] = target_zone
                if progress_cb:
                    progress_cb(
                        "failed",
                        15,
                        str(preparation.get("error") or "Target preparation failed"),
                        {"failed_stage": str(preparation.get("stage") or "prepare_target")},
                    )
                return preparation
            if progress_cb:
                progress_cb(
                    "target_ready",
                    25,
                    "Target power state prepared",
                    {"target_zone": target_zone},
                )

            async def ble_fallback() -> dict[str, Any]:
                if address is None:
                    return {
                        "success": False,
                        "error": "H1270 BLE address unavailable",
                    }
                return await self._h1270_ble_probe.async_upload_custom_static(
                    address,
                    primary_png=primary_png,
                    aux_png=aux_png,
                    primary_brightness=primary_brightness,
                    aux_effect=aux_effect,
                    aux_speed=aux_speed,
                    aux_brightness=aux_brightness,
                    aux_cycle_ms=aux_cycle_ms,
                    label=label,
                    progress_cb=progress_cb,
                )

            result = await self._async_h1270_upload_a4_lan_first(
                device,
                frames=frames,
                activation=CAPTURED_STATIC_ACTIVATE,
                label=label,
                ble_fallback=ble_fallback,
            )
        result["target_zone"] = target_zone
        result["preblank"] = preparation.get("preblank")
        result["transition"] = preparation.get("transition")
        result["matrix_geometry"] = {
            "logical": [28, 28],
            "main_pixels": H1270_ACTIVE_PIXEL_COUNT,
            "halo_source_pixels": H1270_HALO_PIXEL_COUNT,
            "masked_coordinates": 168,
        }
        result["primary"] = {
            "brightness": primary_brightness,
            "role": "persistent_base",
        }
        result["aux"] = {
            "effect": aux_effect,
            "effect_name": H1270_AUX_EFFECT_NAMES.get(aux_effect, "unknown"),
            "speed": aux_speed,
            "brightness": aux_brightness,
            "cycle_ms": aux_cycle_ms,
            "role": "nonblack_foreground",
        }
        result["compositor"] = "aux_nonblack_over_primary_black_passthrough"
        return result

    async def _async_h1270_upload_animation_content(
        self,
        device: GoveeDevice,
        *,
        pngs: tuple[bytes, ...],
        target_zone: str,
        label: str,
        preblank: bool = True,
    ) -> dict[str, Any]:
        frames = build_a4_frames(build_animation_payload(pngs))
        address = self.h1270_ble_address(device)
        key = self._fingerprint(device)
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            preparation = await self._async_prepare_h1270_a4_target(
                device,
                target_zone,
                preblank=preblank,
                label=label,
            )
            if not preparation.get("success"):
                preparation["target_zone"] = target_zone
                preparation["frame_count"] = len(pngs)
                return preparation

            async def ble_fallback() -> dict[str, Any]:
                if address is None:
                    return {
                        "success": False,
                        "error": "H1270 BLE address unavailable",
                    }
                return await self._h1270_ble_probe.async_upload_custom_animation(
                    address,
                    pngs=pngs,
                    label=label,
                )

            result = await self._async_h1270_upload_a4_lan_first(
                device,
                frames=frames,
                activation=CAPTURED_ANIMATION_ACTIVATE,
                label=label,
                ble_fallback=ble_fallback,
            )
        result["target_zone"] = target_zone
        result["frame_count"] = len(pngs)
        result["preblank"] = preparation.get("preblank")
        result["transition"] = preparation.get("transition")
        return result

    async def async_h1270_upload_animation_bytes(
        self,
        device: GoveeDevice,
        *,
        pngs: tuple[bytes, ...],
        target_zone: str,
        label: str,
        preblank: bool = True,
    ) -> dict[str, Any]:
        """Upload generated animation from memory through verified BLE-v2 A4."""
        key = self._fingerprint(device)
        result = await self._async_h1270_upload_animation_content(
            device,
            pngs=pngs,
            target_zone=target_zone,
            label=label,
            preblank=preblank,
        )
        self._h1270_production_results[f"{key}:effect_animation"] = result
        return result

    async def async_h1270_apply_effect(
        self,
        device: GoveeDevice,
        effect_name: str,
        *,
        target_zone: str,
    ) -> dict[str, Any]:
        """Apply one effect from the native H1270 local catalog."""
        if effect_name not in H1270_EFFECT_BY_NAME:
            raise ValueError(f"Unknown H1270 effect {effect_name!r}")
        if target_zone not in ("main", "background", "both"):
            raise ValueError(
                "target_zone must be main, background or both"
            )

        key = self._fingerprint(device)
        running_solar = self._h1270_solar_tasks.get(key)
        if running_solar is not None and not running_solar.done():
            await self.async_stop_h1270_solar_effect(device)

        effect = H1270_EFFECT_BY_NAME[effect_name]

        if effect.solar_effect is not None:
            result = await self.async_start_h1270_solar_effect(
                device,
                effect=effect.solar_effect,
                duration_seconds=float(
                    effect.solar_duration_seconds or 1800
                ),
                target_zone=target_zone,
            )
        else:
            frames = await self._hass.async_add_executor_job(
                build_effect_frames, effect_name
            )
            if len(frames) == 1:
                result = await self.async_h1270_upload_static_bytes(
                    device,
                    png_bytes=frames[0],
                    target_zone=target_zone,
                    label=f"effect {effect_name}",
                )
            else:
                result = await self.async_h1270_upload_animation_bytes(
                    device,
                    pngs=frames,
                    target_zone=target_zone,
                    label=f"effect {effect_name}",
                )

        result["effect"] = effect_name
        result["effect_metadata"] = effect_metadata(effect_name)
        self._h1270_effect_results[
            f"{key}:{target_zone}"
        ] = result

        if result.get("success"):
            self._set_h1270_active_effect(
                device, target_zone, effect_name
            )
            _LOGGER.info(
                "H1270 effect applied name=%s target=%s animated=%s",
                effect_name,
                target_zone,
                effect.animated,
            )
        else:
            _LOGGER.warning(
                "H1270 effect failed name=%s target=%s error=%s",
                effect_name,
                target_zone,
                result.get("error"),
            )

        self.async_set_updated_data(self.devices)
        return result

    async def async_h1270_upload_layered_bytes(
        self,
        device: GoveeDevice,
        *,
        primary_png: bytes,
        aux_png: bytes,
        target_zone: str,
        primary_brightness: int = 100,
        aux_effect: int = 4,
        aux_speed: int = 76,
        aux_brightness: int = 100,
        aux_cycle_ms: int = 10_000,
        label: str = "Studio layered A4",
        preblank: bool = True,
        progress_cb: Callable[[str, int, str, dict[str, Any] | None], None] | None = None,
    ) -> dict[str, Any]:
        """Upload the fully decoded PRIMARY/AUX compositor from memory."""
        if target_zone not in ("main", "background", "both"):
            raise ValueError("target_zone must be main, background or both")
        key = self._fingerprint(device)
        result = await self._async_h1270_upload_static_content(
            device,
            primary_png=primary_png,
            aux_png=aux_png,
            target_zone=target_zone,
            label=label,
            primary_brightness=primary_brightness,
            aux_effect=aux_effect,
            aux_speed=aux_speed,
            aux_brightness=aux_brightness,
            aux_cycle_ms=aux_cycle_ms,
            preblank=preblank,
            progress_cb=progress_cb,
        )
        self._h1270_production_results[f"{key}:layered_a4"] = result
        return result

    async def async_h1270_upload_static_bytes(
        self,
        device: GoveeDevice,
        *,
        png_bytes: bytes,
        target_zone: str,
        label: str,
        preblank: bool = True,
    ) -> dict[str, Any]:
        """Upload canonical static PNG bytes through verified BLE-v2 A4."""
        key = self._fingerprint(device)
        result = await self._async_h1270_upload_static_content(
            device,
            primary_png=png_bytes,
            aux_png=None,
            target_zone=target_zone,
            label=label,
            preblank=preblank,
        )
        self._h1270_production_results[f"{key}:solar_static"] = result
        return result

    async def async_start_h1270_solar_effect(
        self,
        device: GoveeDevice,
        *,
        effect: str,
        duration_seconds: float,
        target_zone: str,
    ) -> dict[str, Any]:
        """Start non-blocking sunrise/sunset simulation."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("H1270 solar effect is H1270-only")
        if effect not in ("sunrise", "sunset"):
            raise ValueError("effect must be sunrise or sunset")
        if target_zone not in ("main", "background", "both"):
            raise ValueError("target_zone must be main, background or both")

        duration_seconds = float(duration_seconds)
        if duration_seconds < 10:
            raise ValueError("H1270 solar duration must be at least 10 seconds")
        if duration_seconds > 6 * 60 * 60:
            raise ValueError("H1270 solar duration may not exceed 6 hours")

        key = self._fingerprint(device)
        previous = self._h1270_solar_tasks.pop(key, None)
        if previous is not None and not previous.done():
            previous.cancel()

        # Timed solar mode uploads independent static keyframes, so it is not
        # limited to the ten-frame stored-animation envelope. Use more frames
        # for long wake-up periods while keeping BLE traffic reasonable.
        if duration_seconds < 120:
            frame_count = max(6, min(18, round(duration_seconds / 3) + 1))
        else:
            frame_count = max(12, min(60, round(duration_seconds / 30) + 1))
        frames = await self._hass.async_add_executor_job(
            build_solar_frames, effect, frame_count
        )

        state = {
            "effect": effect,
            "target_zone": target_zone,
            "duration_seconds": duration_seconds,
            "frame_count": len(frames),
            "current_frame": 0,
            "progress": 0.0,
            "status": "starting",
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        self._h1270_solar_state[key] = state

        task = self._hass.async_create_task(
            self._async_run_h1270_solar_effect(
                device,
                frames=frames,
                effect=effect,
                duration_seconds=duration_seconds,
                target_zone=target_zone,
            ),
            f"govee_h1270_{effect}_{key}",
        )
        self._h1270_solar_tasks[key] = task

        def _done(done_task: asyncio.Task[None]) -> None:
            current = self._h1270_solar_tasks.get(key)
            if current is done_task:
                self._h1270_solar_tasks.pop(key, None)

        task.add_done_callback(_done)

        _LOGGER.info(
            "H1270 %s started target=%s duration=%.1fs frames=%d",
            effect,
            target_zone,
            duration_seconds,
            len(frames),
        )
        return {
            "success": True,
            "started": True,
            **state,
        }

    async def async_stop_h1270_solar_effect(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Cancel the running sunrise/sunset task for one H1270."""
        key = self._fingerprint(device)
        task = self._h1270_solar_tasks.pop(key, None)
        if task is None or task.done():
            return {
                "success": True,
                "stopped": False,
                "reason": "no active solar effect",
            }
        task.cancel()
        state = self._h1270_solar_state.setdefault(key, {})
        state["status"] = "cancelled"
        state["finished_at"] = datetime.now(timezone.utc).isoformat()
        self._set_h1270_active_effect(
            device,
            str(state.get("target_zone") or "both"),
            None,
        )
        _LOGGER.info("H1270 solar effect cancelled for %s", key)
        return {
            "success": True,
            "stopped": True,
            "state": dict(state),
        }

    async def _async_run_h1270_solar_effect(
        self,
        device: GoveeDevice,
        *,
        frames: tuple[bytes, ...],
        effect: str,
        duration_seconds: float,
        target_zone: str,
    ) -> None:
        """Run timed solar keyframes without blocking the service call."""
        key = self._fingerprint(device)
        state = self._h1270_solar_state[key]
        loop = asyncio.get_running_loop()
        started = loop.time()
        steps = len(frames)

        try:
            for index, png_bytes in enumerate(frames):
                # Each frame is scheduled against the original start time.
                # Upload latency therefore does not accumulate across a long
                # 20/30/60-minute wake-up sequence.
                target_time = (
                    started
                    + duration_seconds * index / (steps - 1)
                )
                delay = target_time - loop.time()
                if delay > 0:
                    await asyncio.sleep(delay)

                state.update(
                    {
                        "status": "running",
                        "current_frame": index + 1,
                        "progress": round(index / (steps - 1), 4),
                    }
                )
                _LOGGER.info(
                    "H1270 %s frame %d/%d progress=%.1f%% target=%s",
                    effect,
                    index + 1,
                    steps,
                    100 * index / (steps - 1),
                    target_zone,
                )

                result = await self.async_h1270_upload_static_bytes(
                    device,
                    png_bytes=png_bytes,
                    target_zone=target_zone,
                    label=f"{effect} frame {index + 1}/{steps}",
                    # Blank once when entering solar mode; later keyframes must
                    # transition continuously or the long effect would flicker.
                    preblank=index == 0,
                )
                state["last_upload"] = result
                if not result.get("success"):
                    raise RuntimeError(
                        result.get("error")
                        or f"{effect} frame {index + 1} upload failed"
                    )

            # Sunrise remains on at bright daylight. Sunset ends with the
            # selected physical target(s) actually powered off after the final
            # black/dark frame.
            if effect == "sunset":
                if target_zone in ("main", "both"):
                    await self.async_set_h1270_zone(
                        device, H1270_ZONE_MAIN, False
                    )
                if target_zone in ("background", "both"):
                    await self.async_set_h1270_zone(
                        device, H1270_ZONE_BACKGROUND, False
                    )

            state.update(
                {
                    "status": "complete",
                    "progress": 1.0,
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            if effect == "sunset":
                self._set_h1270_active_effect(
                    device, target_zone, None
                )
            _LOGGER.info(
                "H1270 %s completed target=%s duration=%.1fs",
                effect,
                target_zone,
                duration_seconds,
            )

        except asyncio.CancelledError:
            state.update(
                {
                    "status": "cancelled",
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            raise
        except Exception as err:
            state.update(
                {
                    "status": "failed",
                    "error_type": type(err).__name__,
                    "error": str(err) or repr(err),
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            _LOGGER.warning(
                "H1270 %s failed frame=%s target=%s type=%s error=%r",
                effect,
                state.get("current_frame"),
                target_zone,
                type(err).__name__,
                err,
            )

    def h1270_solar_state(
        self, device: GoveeDevice
    ) -> dict[str, Any] | None:
        state = self._h1270_solar_state.get(self._fingerprint(device))
        return dict(state) if state is not None else None

    async def async_h1270_generated_matrix_test(
        self, device: GoveeDevice, kind: str
    ) -> dict[str, Any]:
        if device.sku.upper() != H1270_SKU:
            raise ValueError("generated matrix test is H1270-only")
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if kind == "static_orientation":
                result = await self._h1270_ble_probe.async_upload_generated_static_orientation(address)
            elif kind == "animation":
                result = await self._h1270_ble_probe.async_upload_generated_animation(address)
            elif kind == "primary_only_orientation":
                result = await self._h1270_ble_probe.async_upload_primary_only_orientation(address)
            elif kind == "aux_only_orientation":
                result = await self._h1270_ble_probe.async_upload_aux_only_orientation(address)
            elif kind == "masked_corners_red":
                result = await self._h1270_ble_probe.async_upload_masked_corners_red(address)
            elif kind == "edge_wheel":
                result = await self._h1270_ble_probe.async_upload_edge_wheel(address)
            elif kind == "primary_red_aux_black":
                result = await self._h1270_ble_probe.async_upload_primary_red_aux_black(address)
            elif kind == "primary_black_aux_green":
                result = await self._h1270_ble_probe.async_upload_primary_black_aux_green(address)
            elif kind == "a4_static_main_only":
                result = await self._h1270_ble_probe.async_upload_static_red_zone_test(address, 0)
            elif kind == "a4_static_background_only":
                result = await self._h1270_ble_probe.async_upload_static_red_zone_test(address, 1)
            elif kind == "a4_animation_main_only":
                result = await self._h1270_ble_probe.async_upload_animation_zone_test(address, 0)
            elif kind == "a4_animation_background_only":
                result = await self._h1270_ble_probe.async_upload_animation_zone_test(address, 1)
            elif kind == "a4_primary_aux_overlay":
                result = await self._h1270_ble_probe.async_upload_primary_aux_overlay_test(address)
            else:
                raise ValueError(f"unknown generated matrix test {kind!r}")
            self._h1270_generated_matrix_results[f"{key}:{kind}"] = result
            await self.async_request_refresh()
            return result

    async def async_h1270_segment_test(
        self,
        device: GoveeDevice,
        *,
        zone: int,
        segment_mask: int,
        rgb: tuple[int, int, int],
        brightness: int | None = None,
    ) -> dict[str, Any]:
        if device.sku.upper() != H1270_SKU:
            raise ValueError("segment test is H1270-only")
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_set_isolated_segment_test(
                address,
                zone=zone,
                segment_mask=segment_mask,
                rgb=rgb,
                brightness=brightness,
            )
            self._h1270_segment_test_results[f"{key}:{zone}:{segment_mask:04x}"] = result
            if result.get("success"):
                self._set_zone_desired_state(device, 1 - zone, False, "ble_segment_test_isolation")
                self._set_zone_desired_state(device, zone, True, "ble_segment_test_isolation")
            await self.async_request_refresh()
            return result

    async def async_h1270_segment_chase(
        self, device: GoveeDevice, zone: int
    ) -> dict[str, Any]:
        if device.sku.upper() != H1270_SKU:
            raise ValueError("segment chase is H1270-only")
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_chase_segments(address, zone=zone)
            self._h1270_chase_results[f"{key}:{zone}"] = result
            if result.get("success"):
                self._set_zone_desired_state(device, 1 - zone, False, "ble_segment_chase_isolation")
                self._set_zone_desired_state(device, zone, True, "ble_segment_chase_isolation")
            await self.async_request_refresh()
            return result

    async def async_h1270_restore_both_zones(self, device: GoveeDevice) -> None:
        await self.async_set_h1270_zone(device, H1270_ZONE_MAIN, True)
        await asyncio.sleep(0.08)
        await self.async_set_h1270_zone(device, H1270_ZONE_BACKGROUND, True)

    async def async_h1270_background_anchor_test(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Run the three-color Background wrap/orientation anchor."""
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_background_anchor_test(
                address
            )
            self._h1270_segment_test_results[f"{key}:background_anchor"] = result
            if result.get("success"):
                self._set_zone_desired_state(device, H1270_ZONE_MAIN, False, "background_anchor")
                self._set_zone_desired_state(device, H1270_ZONE_BACKGROUND, True, "background_anchor")
            await self.async_request_refresh()
            return result

    async def async_h1270_main_three_mask_anchor_test(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Test the three component bits of capture-proven Main mask 0x1021."""
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_main_three_mask_anchor_test(
                address
            )
            self._h1270_segment_test_results[f"{key}:main_three_mask_anchor"] = result
            if result.get("success"):
                self._set_zone_desired_state(device, H1270_ZONE_MAIN, True, "main_three_mask_anchor")
                self._set_zone_desired_state(device, H1270_ZONE_BACKGROUND, False, "main_three_mask_anchor")
            await self.async_request_refresh()
            return result

    async def async_h1270_background_brightness_retention_test(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Verify zone brightness does not destroy 12-section Background RGB state."""
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_background_brightness_retention_test(
                address
            )
            self._h1270_segment_test_results[f"{key}:background_brightness_retention"] = result
            if result.get("success"):
                self._set_zone_desired_state(device, H1270_ZONE_MAIN, False, "background_brightness_test")
                self._set_zone_desired_state(device, H1270_ZONE_BACKGROUND, True, "background_brightness_test")
            await self.async_request_refresh()
            return result

    async def async_h1270_zone_cct_test(
        self, device: GoveeDevice, zone: int
    ) -> None:
        """Exercise the zone's normal Kelvin route without extra power isolation."""
        if zone not in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND):
            raise ValueError("H1270 CCT test zone must be Main or Background")
        _LOGGER.info("H1270 zone CCT test zone=%d -> 2700K", zone)
        await self.async_h1270_set_zone_light(
            device, zone, color_temp_kelvin=2700
        )
        await asyncio.sleep(1.75)
        _LOGGER.info("H1270 zone CCT test zone=%d -> 6500K", zone)
        await self.async_h1270_set_zone_light(
            device, zone, color_temp_kelvin=6500
        )

    async def async_h1270_v89_locator_test(
        self, device: GoveeDevice, kind: str
    ) -> dict[str, Any]:
        """Run one of the focused v8.9 locator/retention tests."""
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}
        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if kind == "background_anchor_locator":
                result = await self._h1270_ble_probe.async_background_anchor_locator(address)
                self._set_zone_desired_state(
                    device, H1270_ZONE_MAIN, False, kind
                )
                self._set_zone_desired_state(
                    device, H1270_ZONE_BACKGROUND, True, kind
                )
            elif kind == "main_bit_locator":
                result = await self._h1270_ble_probe.async_main_bit_locator(address)
                self._set_zone_desired_state(
                    device, H1270_ZONE_MAIN, True, kind
                )
                self._set_zone_desired_state(
                    device, H1270_ZONE_BACKGROUND, False, kind
                )
            elif kind == "background_brightness_slow":
                result = await self._h1270_ble_probe.async_background_brightness_retention_slow(address)
                self._set_zone_desired_state(
                    device, H1270_ZONE_MAIN, False, kind
                )
                self._set_zone_desired_state(
                    device, H1270_ZONE_BACKGROUND, True, kind
                )
            else:
                raise ValueError(f"unknown v8.9 locator test {kind!r}")
            self._h1270_segment_test_results[f"{key}:v89:{kind}"] = result
            await self.async_request_refresh()
            return result

    async def async_h1270_v90_test(
        self, device: GoveeDevice, kind: str
    ) -> dict[str, Any] | None:
        """Run one final v9.0 independence/retention test."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("v9.0 H1270 test is H1270-only")

        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            return {"success": False, "error": "unable to derive BLE address"}

        if kind == "dual_cct":
            # The normal route handles both zones through their peer-safe masked RGB paths.
            # Do not wrap Background in the old destructive Main OFF/ON test.
            await self.async_h1270_set_zone_light(
                device, H1270_ZONE_MAIN, color_temp_kelvin=2700
            )
            await asyncio.sleep(1.0)

            await self.async_h1270_set_zone_light(
                device, H1270_ZONE_BACKGROUND, color_temp_kelvin=6500
            )
            await asyncio.sleep(1.0)

            _LOGGER.info(
                "H1270 dual CCT FINAL HOLD: Main 2700K warm, "
                "Background 6500K cool expected"
            )
            return {
                "success": True,
                "operation": "dual_cct_retention",
                "expected_main_kelvin": 2700,
                "expected_background_kelvin": 6500,
            }

        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            if kind == "dual_rgb":
                result = await self._h1270_ble_probe.async_dual_zone_rgb_retention_test(
                    address
                )
            elif kind == "background_wrap":
                result = await self._h1270_ble_probe.async_background_wrap_anchor_test(
                    address
                )
            elif kind == "dual_a4_main_animation":
                # Program Main animation first, then Background static red.
                first = await self._h1270_ble_probe.async_upload_animation_zone_test(
                    address, H1270_ZONE_MAIN
                )
                await asyncio.sleep(0.25)
                second = await self._h1270_ble_probe.async_upload_static_red_zone_test(
                    address, H1270_ZONE_BACKGROUND
                )
                result = {
                    "success": bool(first.get("success") and second.get("success")),
                    "operation": "dual_a4_main_animation_background_static",
                    "main_animation": first,
                    "background_static": second,
                }
            elif kind == "dual_a4_background_animation":
                # Reverse order/roles.
                first = await self._h1270_ble_probe.async_upload_static_red_zone_test(
                    address, H1270_ZONE_MAIN
                )
                await asyncio.sleep(0.25)
                second = await self._h1270_ble_probe.async_upload_animation_zone_test(
                    address, H1270_ZONE_BACKGROUND
                )
                result = {
                    "success": bool(first.get("success") and second.get("success")),
                    "operation": "dual_a4_main_static_background_animation",
                    "main_static": first,
                    "background_animation": second,
                }
            else:
                raise ValueError(f"unknown v9.0 H1270 test {kind!r}")

            self._h1270_segment_test_results[f"{key}:v90:{kind}"] = result

        if kind.startswith("dual_a4"):
            # Restore both only after both resources have been activated.
            await self.async_set_h1270_zone(device, H1270_ZONE_MAIN, True)
            await asyncio.sleep(0.10)
            await self.async_set_h1270_zone(device, H1270_ZONE_BACKGROUND, True)
            _LOGGER.info("H1270 %s FINAL HOLD with both zones ON", kind)

        await self.async_request_refresh()
        return result

    async def async_h1270_map_background_segments(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Run the controlled 12-section Background color map."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("background segment mapper is H1270-only")
        key = self._fingerprint(device)
        address = ble_address_from_fingerprint(device.fingerprint)
        if address is None:
            result = {
                "success": False,
                "error": "Could not derive BLE address from Govee fingerprint",
            }
            self._h1270_background_map_results[key] = result
            return result

        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_map_background_segments(
                address
            )
            self._h1270_background_map_results[key] = result
            if result.get("success"):
                # The controlled mapper deliberately leaves Background isolated.
                self._set_zone_desired_state(
                    device, H1270_ZONE_MAIN, False, "ble_background_mapper"
                )
                self._set_zone_desired_state(
                    device, H1270_ZONE_BACKGROUND, True, "ble_background_mapper"
                )
            await self.async_request_refresh()
            return result

    async def async_h1270_replay_captured_matrix_scene(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Run the exact captured H1270 matrix replay test."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("captured matrix replay is H1270-only")
        key = self._fingerprint(device)
        address = ble_address_from_fingerprint(device.fingerprint)
        if address is None:
            result = {
                "success": False,
                "error": "Could not derive BLE address from Govee fingerprint",
            }
            self._h1270_matrix_replay_results[key] = result
            return result

        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_replay_captured_matrix_scene(
                address
            )
            self._h1270_matrix_replay_results[key] = result
            await self.async_request_refresh()
            return result

    async def async_h1270_ble_v2_probe(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Run the captured-safe authenticated BLE read-only query suite."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("BLE-v2 probe is H1270-only")
        key = self._fingerprint(device)
        address = self.h1270_ble_address(device)
        if address is None:
            result = {
                "success": False,
                "error": "unable to derive H1270 BLE address from fingerprint",
            }
            self._h1270_ble_probe_results[key] = result
            self.async_set_updated_data(self.devices)
            return result

        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_probe(address)
            self._h1270_ble_probe_results[key] = result
            if result.get("success"):
                _LOGGER.info(
                    "H1270 BLE-v2 probe succeeded for %s: authenticated "
                    "handshake, AA00=%s read_suite_complete=%s queries=%s",
                    address,
                    result.get("aa00_reply_hex"),
                    result.get("read_suite_complete"),
                    {
                        name: query_result.get("reply_hex")
                        for name, query_result in result.get("read_queries", {}).items()
                    },
                )

            # The EE30 parser is based on repeated controlled app-capture
            # transitions. Only use it when the lamp actually emits an
            # authenticated report during this read-only session.
            zone_reports = result.get("zone_reports", [])
            if zone_reports:
                report = zone_reports[-1]
                self._set_zone_state(
                    device, H1270_ZONE_MAIN, bool(report["main_on"]), "ble_v2_ee30"
                )
                self._set_zone_state(
                    device,
                    H1270_ZONE_BACKGROUND,
                    bool(report["background_on"]),
                    "ble_v2_ee30",
                )
                self._set_zone_desired_state(
                    device,
                    H1270_ZONE_MAIN,
                    bool(report["main_on"]),
                    "ble_v2_ee30_reconciled",
                )
                self._set_zone_desired_state(
                    device,
                    H1270_ZONE_BACKGROUND,
                    bool(report["background_on"]),
                    "ble_v2_ee30_reconciled",
                )
                _LOGGER.info(
                    "H1270 BLE-v2 EE30 authoritative zone state: main=%s "
                    "background=%s fixture=%s raw=%s",
                    report["main_on"],
                    report["background_on"],
                    report["fixture_on"],
                    report["raw_hex"],
                )
            self.async_set_updated_data(self.devices)
            return result

    async def async_refresh_h1270_physical_state(
        self, device: GoveeDevice, *, reason: str
    ) -> dict[str, Any]:
        """Read and publish non-destructive physical H1270 power/section state."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("physical state read is H1270-only")
        key = self._fingerprint(device)
        pending_generation_at_start = dict(
            self._h1270_zone_pending_generation.get(key, {})
        )
        address = self.h1270_ble_address(device)
        if address is None:
            result = {
                "success": False,
                "reason": reason,
                "error": "unable to derive H1270 BLE address from fingerprint",
            }
            self._h1270_physical_state_results[key] = result
            self.async_set_updated_data(self.devices)
            return result

        lock = self._h1270_ble_probe_locks.setdefault(key, asyncio.Lock())
        async with lock:
            result = await self._h1270_ble_probe.async_read_physical_state(address)
        result["reason"] = reason
        self._h1270_physical_state_results[key] = result
        if result.get("success"):
            main_on = bool(result["main_on"])
            background_on = bool(result["background_on"])
            self._set_zone_state(
                device, H1270_ZONE_MAIN, main_on, "ble_ac03_physical"
            )
            self._set_zone_state(
                device,
                H1270_ZONE_BACKGROUND,
                background_on,
                "ble_ac03_physical",
            )
            if main_on or background_on:
                self._h1270_master_forced_off.discard(key)
            desired = dict(self._h1270_zone_desired_state.get(key, {}))
            mismatches: list[dict[str, Any]] = []
            for zone, physical in (
                (H1270_ZONE_MAIN, main_on),
                (H1270_ZONE_BACKGROUND, background_on),
            ):
                pending_generation = pending_generation_at_start.get(zone)
                current_pending_generation = self._h1270_zone_pending_generation.get(
                    key, {}
                ).get(zone)
                newer_pending_exists = (
                    current_pending_generation is not None
                    and current_pending_generation != pending_generation
                )
                if (
                    not newer_pending_exists
                    and zone in desired
                    and bool(desired[zone]) != physical
                ):
                    mismatches.append(
                        {
                            "zone": zone,
                            "desired": bool(desired[zone]),
                            "physical": physical,
                        }
                    )
                if not newer_pending_exists:
                    self._clear_zone_pending_state(
                        device,
                        zone,
                        expected_generation=pending_generation,
                    )
                    self._set_zone_desired_state(
                        device, zone, physical, "ble_ac03_reconciled"
                    )
            if mismatches:
                result["desired_mismatches_before_reconcile"] = mismatches
                _LOGGER.warning(
                    "H1270 AC03 corrected optimistic zone state (%s): %s",
                    reason,
                    mismatches,
                )

            if result.get("section_visuals_available"):
                updates: dict[int, dict[str, Any]] = {}
                for section, visual in enumerate(result.get("section_visuals", ())):
                    updates[section] = {
                        "brightness": int(visual["brightness"]),
                        "rgb": tuple(int(value) for value in visual["rgb"]),
                        "color_mode": "rgb",
                    }
                if len(updates) == 12:
                    self._update_h1270_background_section_visuals(
                        device,
                        updates,
                        source="ble_ac03_physical_a5",
                        authoritative=True,
                    )
                main_visual = result.get("main_visual")
                if isinstance(main_visual, dict):
                    self._update_h1270_zone_visual_state(
                        device,
                        H1270_ZONE_MAIN,
                        brightness=int(main_visual["brightness"]),
                        rgb=tuple(int(value) for value in main_visual["rgb"]),
                        source="ble_ac03_physical_a5",
                    )

            _LOGGER.info(
                "H1270 physical AC03 state %s: Main=%s Halo=%s sections=%s",
                reason,
                result.get("main_on"),
                result.get("background_on"),
                result.get("section_visuals_available"),
            )
        else:
            _LOGGER.debug(
                "H1270 physical AC03 state read unavailable (%s): %s",
                reason,
                result.get("error"),
            )
        self.async_set_updated_data(self.devices)
        return result

    def _schedule_h1270_physical_state_refresh(
        self, device: GoveeDevice, *, reason: str, delay: float = 0.0
    ) -> asyncio.Task[None] | None:
        """Schedule one serialized physical-state refresh; coalesce duplicates."""
        if device.sku.upper() != H1270_SKU:
            return None
        key = self._fingerprint(device)
        current = self._h1270_physical_state_tasks.get(key)
        if current is not None and not current.done():
            return current
        now = self._hass.loop.time()
        if (
            reason == "physical_state_missing_retry"
            and now - self._h1270_physical_state_last_attempt_monotonic.get(key, 0.0)
            < 10.0
        ):
            return None
        self._h1270_physical_state_last_attempt_monotonic[key] = now

        async def _runner() -> None:
            try:
                if delay > 0:
                    await asyncio.sleep(delay)
                await self.async_refresh_h1270_physical_state(device, reason=reason)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                _LOGGER.debug("H1270 scheduled physical-state read failed: %s", err)

        task = self._hass.async_create_task(
            _runner(), f"govee_h1270_physical_state_{key}"
        )
        self._h1270_physical_state_tasks[key] = task

        def _clear(finished: asyncio.Task[None]) -> None:
            if self._h1270_physical_state_tasks.get(key) is finished:
                self._h1270_physical_state_tasks.pop(key, None)

        task.add_done_callback(_clear)
        return task

    @property
    def advanced_enabled(self) -> bool:
        return self._openapi is not None

    async def start(self) -> None:
        for controller in self._controllers:
            await controller.start()

    def _dispatch_discovery_callbacks(
        self, device: GoveeDevice, is_new: bool
    ) -> bool:
        """Fan one library discovery event out to all HA entity platforms."""
        accepted = True
        for callback in tuple(self._discovery_callbacks):
            try:
                if callback(device, is_new) is False:
                    accepted = False
            except Exception:
                _LOGGER.exception("Govee discovery callback failed")
        return accepted

    async def set_discovery_callback(
        self, callback: Callable[[GoveeDevice, bool], bool]
    ) -> None:
        if callback not in self._discovery_callbacks:
            self._discovery_callbacks.append(callback)
        for controller in self._controllers:
            controller.set_device_discovered_callback(
                self._dispatch_discovery_callbacks
            )

    def cleanup(self) -> list[asyncio.Event]:
        for task in list(self._h1270_physical_state_tasks.values()):
            task.cancel()
        self._h1270_physical_state_tasks.clear()
        self._h1270_physical_state_last_attempt_monotonic.clear()
        for task in list(self._h1270_solar_tasks.values()):
            task.cancel()
        self._h1270_solar_tasks.clear()
        for task in list(self._h1270_razer_stream_tasks.values()):
            task.cancel()
        self._h1270_razer_stream_tasks.clear()
        self._h1270_razer_status_events.clear()
        self._h1270_razer_packets.clear()
        for task in list(self._h1270_screen_sync_watchdogs.values()):
            task.cancel()
        self._h1270_screen_sync_watchdogs.clear()
        for protocol in list(self._h1270_screen_sync_protocols.values()):
            protocol.close()
        self._h1270_screen_sync_protocols.clear()
        self._h1270_screen_sync_transports.clear()
        self._h1270_screen_sync_ports.clear()
        self._h1270_screen_sync_latest_colors.clear()
        self._h1270_screen_sync_state.clear()
        self._h1270_screen_sync_render_state.clear()
        self._h1270_screen_sync_reconcile_locks.clear()
        self._h1270_master_power_in_progress.clear()
        self._h1270_normal_visual_in_progress.clear()
        self._h1270_power_on_grace_until.clear()
        self._discovery_callbacks.clear()
        return [controller.cleanup() for controller in self._controllers]

    @property
    def devices(self) -> list[GoveeDevice]:
        devices: list[GoveeDevice] = []
        seen: set[str] = set()
        for controller in self._controllers:
            for device in controller.devices:
                key = self._fingerprint(device)
                if key not in seen:
                    seen.add(key)
                    devices.append(device)
        return devices

    def _controller_for(
        self, device: GoveeDevice
    ) -> H1270AwareGoveeController | None:
        for controller in self._controllers:
            local = controller.get_device_by_fingerprint(device.fingerprint)
            if local is not None:
                return controller
        return None

    def _request_device_status(self, device: GoveeDevice) -> None:
        controller = self._controller_for(device)
        if controller is not None:
            controller._send_update_message(device)  # noqa: SLF001

    async def async_sync_initial_states(self) -> None:
        """Start LAN presence and authenticated physical-state reads in parallel."""
        h1270_devices = [
            device for device in self.devices if device.sku.upper() == H1270_SKU
        ]
        if not h1270_devices:
            return

        lan_tasks: list[asyncio.Task[bool]] = []
        physical_tasks: list[asyncio.Task[None]] = []
        for device in h1270_devices:
            key = self._fingerprint(device)
            event = self._initial_state_events.setdefault(key, asyncio.Event())
            event.clear()
            lan_tasks.append(
                self._hass.async_create_task(
                    self._async_wait_initial_state(device, event),
                    f"govee_h1270_initial_lan_state_{key}",
                )
            )
            physical = self._schedule_h1270_physical_state_refresh(
                device, reason="startup"
            )
            if physical is not None and physical not in physical_tasks:
                physical_tasks.append(physical)

        # LAN waits terminate themselves after INITIAL_STATE_TIMEOUT. Give the
        # physical BLE query a small parallel window too, but never block setup
        # on a missing adapter/proxy for the full BLE transport timeout. Pending
        # physical reads continue and will publish when they finish.
        if lan_tasks or physical_tasks:
            await asyncio.wait(
                [*lan_tasks, *physical_tasks],
                timeout=max(INITIAL_STATE_TIMEOUT + 2.0, 6.0),
            )

        for device, task in zip(h1270_devices, lan_tasks, strict=True):
            if not task.done() or task.cancelled():
                _LOGGER.warning(
                    "H1270 %s did not return a LAN state before entity setup",
                    device.fingerprint,
                )
                continue
            try:
                result = task.result()
            except Exception as err:
                _LOGGER.warning(
                    "H1270 %s initial LAN state failed: %s",
                    device.fingerprint,
                    err,
                )
                continue
            if result is not True:
                _LOGGER.warning(
                    "H1270 %s did not return a LAN state before entity setup",
                    device.fingerprint,
                )

        # Crucially: no bool(device.on), OpenAPI, or RestoreEntity fallback here.
        # If AC03 is still unavailable, Main/Halo remain unavailable rather than
        # displaying a guessed duplicated state.
        self.async_set_updated_data(self.devices)

    async def _async_wait_initial_state(
        self, device: GoveeDevice, event: asyncio.Event
    ) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + INITIAL_STATE_TIMEOUT
        while loop.time() < deadline:
            self._request_device_status(device)
            remaining = deadline - loop.time()
            try:
                await asyncio.wait_for(event.wait(), timeout=min(0.8, remaining))
                await asyncio.sleep(0)
                return True
            except TimeoutError:
                continue
        return False

    async def _async_delayed_status_refresh(self, device: GoveeDevice) -> None:
        for delay in (0.25, 0.8):
            await asyncio.sleep(delay)
            self._request_device_status(device)

    def _schedule_post_write_refresh(self, device: GoveeDevice) -> None:
        self._hass.async_create_task(
            self._async_delayed_status_refresh(device),
            f"govee_h1270_post_write_{self._fingerprint(device)}",
        )

    async def turn_on(self, device: GoveeDevice) -> None:
        if device.sku.upper() != H1270_SKU:
            await device.turn_on()
            self._schedule_post_write_refresh(device)
            return

        key = self._fingerprint(device)
        initial_pending = {
            zone: self._set_zone_pending_state(
                device,
                zone,
                True,
                "merged_turn_on_requested",
            )
            for zone in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND)
        }
        self.async_set_updated_data(self.devices)
        self._h1270_master_forced_off.discard(key)
        self._h1270_global_level_normalized.discard(key)
        # Power-only transaction: never replay retained RGB, CCT, brightness,
        # section colours, or render-mode commands when waking the lamp.
        # Keep Screen Sync out until Main/Background power is established.
        self._h1270_master_power_in_progress.add(key)
        self._h1270_power_on_grace_until[key] = self._hass.loop.time() + 2.5
        screen = self._h1270_screen_sync_state.get(key)
        if screen is not None and not self.h1270_screen_sync_video_active(device):
            # A manual wake without video must not trigger a delayed video-loss
            # restoration (or an old Screen Sync automatic-OFF lifecycle).
            screen["status"] = "waiting_for_video"
            screen["auto_powered_by_screen_sync"] = False
            screen["power_before_video"] = None
        transports: dict[str, str] = {}
        errors: list[str] = []
        try:
            master_power = await self._async_h1270_master_power_verified(device, True)
            if not master_power.get("success"):
                errors.append("master_power_unverified")
                self._h1270_power_on_grace_until.pop(key, None)
                for zone, generation in initial_pending.items():
                    self._clear_zone_pending_state(
                        device, zone, expected_generation=generation
                    )
                self._h1270_production_results[f"{key}:master_power_on"] = {
                    "success": False,
                    "time": datetime.now(timezone.utc).isoformat(),
                    "master_power": master_power,
                    "errors": list(errors),
                    "power_acknowledgement": "verified_by_lan_status",
                }
                self.async_set_updated_data(self.devices)
                _LOGGER.warning(
                    "H1270 merged ON aborted: physical master never reported ON"
                )
                with suppress(Exception):
                    await self.async_refresh_h1270_physical_state(
                        device, reason="merged_turn_on_master_failed"
                    )
                return
            await asyncio.sleep(H1270_MASTER_POWER_SETTLE_SECONDS)

            try:
                paired = await self._async_set_h1270_both_zones(
                    device,
                    True,
                    reason="master_initial_on",
                    schedule_physical_refresh=False,
                )
                transports["initial_main"] = paired["main"]
                transports["initial_background"] = paired["background"]
            except Exception as err:
                errors.append(f"initial_both:{type(err).__name__}:{err}")
                _LOGGER.warning("H1270 merged ON paired assertion failed: %s", err)

            await asyncio.sleep(H1270_MASTER_FINAL_ZONE_SETTLE_SECONDS)
            self._h1270_production_results[f"{key}:master_power_on"] = {
                "success": not errors,
                "time": datetime.now(timezone.utc).isoformat(),
                "transports": dict(transports),
                "master_power": master_power,
                "zone_power_tx_repeats": H1270_ZONE_POWER_LAN_REPEATS,
                "visual_state_policy": "power_only_no_restore",
                "errors": list(errors),
                "main_commanded_on": self.h1270_zone_desired_state(
                    device, H1270_ZONE_MAIN
                ),
                "background_commanded_on": self.h1270_zone_desired_state(
                    device, H1270_ZONE_BACKGROUND
                ),
                "power_acknowledgement": "none_lan_udp",
            }
            self.async_set_updated_data(self.devices)
        finally:
            self._h1270_master_power_in_progress.discard(key)

        # Screen Sync may take visual ownership only after the physical zone
        # convergence transaction above has finished.
        if (
            key in self._h1270_screen_sync_protocols
            and self.h1270_screen_sync_video_active(device)
        ):
            await self._async_reconcile_h1270_screen_sync(device, lamp_on=True)
        self._schedule_post_write_refresh(device)
        try:
            pass  # merged power completion is authoritative; skip optimistic/physical reconciliation
        except Exception as err:
            _LOGGER.debug("H1270 merged ON final AC03 read unavailable: %s", err)

    async def turn_off(self, device: GoveeDevice) -> None:
        if device.sku.upper() != H1270_SKU:
            await device.turn_off()
            self._schedule_post_write_refresh(device)
            return

        key = self._fingerprint(device)
        for zone in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND):
            self._set_zone_pending_state(
                device,
                zone,
                False,
                "merged_turn_off_requested",
            )
        self.async_set_updated_data(self.devices)
        self._h1270_power_on_grace_until.pop(key, None)
        self._h1270_master_power_in_progress.discard(key)
        # Screen Sync remains armed across lamp OFF. Only Razer output is
        # suspended; the UDP listener must keep receiving independently.
        if self.h1270_razer_state(device).get("enabled"):
            with suppress(Exception):
                await self.async_h1270_set_razer_mode(
                    device, False, source="master_off"
                )

        # Evidence-backed merged OFF: explicitly address BOTH independently
        # controllable zones. The old fixture-wide device.turn_off() path was
        # observed to extinguish Main while leaving Halo visibly ON.
        transports: dict[str, str] = {}
        errors: list[str] = []
        try:
            transports.update(
                await self._async_set_h1270_both_zones(
                    device,
                    False,
                    reason="master_off",
                    schedule_physical_refresh=False,
                )
            )
        except Exception as err:
            errors.append(f"both:{type(err).__name__}:{err}")
            _LOGGER.warning("H1270 merged OFF paired assertion failed: %s", err)

        # Keep the fixture-wide power command as the final hardware master-off
        # request, but never use it as evidence that either independent zone
        # actually changed. Command intent remains separate until AC03/EE30
        # physical readback confirms the zones.
        try:
            await device.turn_off()
        except Exception as err:
            errors.append(f"fixture:{type(err).__name__}:{err}")
            _LOGGER.warning("H1270 merged OFF fixture command failed: %s", err)

        if not errors:
            self._h1270_master_forced_off.add(key)
        self._h1270_global_level_normalized.discard(key)

        state = self._h1270_razer_state.setdefault(key, {})
        state["enabled"] = False
        state["source"] = "master_off"
        state["owner"] = None
        screen = self._h1270_screen_sync_state.get(key)
        protocol = self._h1270_screen_sync_protocols.get(key)
        if screen is not None and protocol is not None:
            screen["video_active"] = protocol.video_active()
            screen["status"] = (
                "starting" if screen["video_active"] else "waiting_for_video"
            )
        self._h1270_production_results[f"{key}:master_power_off"] = {
            "success": not errors,
            "time": datetime.now(timezone.utc).isoformat(),
            "transports": transports,
            "errors": errors,
            "zone_power_source": "explicit_independent_33_30",
            "fixture_master_command": True,
        }
        self.async_set_updated_data(self.devices)
        self._schedule_post_write_refresh(device)
        try:
            pass  # merged power completion is authoritative; skip optimistic/physical reconciliation
        except Exception as err:
            _LOGGER.debug("H1270 merged OFF final AC03 read unavailable: %s", err)

    def _record_h1270_suppressed_visual_write(
        self, device: GoveeDevice, command: str, value: Any
    ) -> None:
        key = self._fingerprint(device)
        screen = self._h1270_screen_sync_state.setdefault(key, {})
        screen["suppressed_visual_writes"] = int(
            screen.get("suppressed_visual_writes", 0)
        ) + 1
        screen["last_suppressed_visual_write"] = {
            "command": command,
            "value": value,
            "time": datetime.now(timezone.utc).isoformat(),
        }
        _LOGGER.debug(
            "Ignoring H1270 %s=%s while Screen Sync owns live video output",
            command,
            value,
        )

    async def _async_set_h1270_master_visual(
        self, device: GoveeDevice, command: str, value: Any
    ) -> None:
        """Serialize whole-fixture visuals while keeping shared brightness at 100%."""
        if command not in {"brightness", "rgb", "color_temp"}:
            raise ValueError(f"Unsupported H1270 master visual command: {command}")
        async with self._async_h1270_normal_visual_transaction(device):
            if self.h1270_screen_sync_blocks_visual_writes(device):
                self._record_h1270_suppressed_visual_write(device, command, value)
                return
            await self._async_h1270_ensure_full_native_level_locked(device)

            if command == "brightness":
                level = max(1, min(100, int(value)))
                sent = await self._async_h1270_send_frames_lan_first(
                    device,
                    frames=(
                        h1270_segment_brightness_frame(
                            level, H1270_MAIN_SEGMENT_MASK
                        ),
                        h1270_segment_brightness_frame(
                            level, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                        ),
                    ),
                    expected_prefix=b"\x33\x05",
                    label="h1270_master_segment_brightness",
                )
                if not sent.get("success"):
                    raise GoveeOpenApiError(
                        f"H1270 merged brightness failed: {sent.get('error', sent)}"
                    )
                fields: dict[str, Any] = {"brightness": level}
            elif command == "rgb":
                color = tuple(int(component) for component in value)
                sent = await self._async_h1270_send_frames_lan_first(
                    device,
                    frames=(
                        h1270_segment_color_frame(
                            *color, H1270_MAIN_SEGMENT_MASK
                        ),
                        h1270_segment_color_frame(
                            *color, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                        ),
                    ),
                    expected_prefix=b"\x33\x05",
                    label="h1270_master_segment_rgb",
                )
                if not sent.get("success"):
                    raise GoveeOpenApiError(
                        f"H1270 merged RGB failed: {sent.get('error', sent)}"
                    )
                fields = {"rgb": color}
            else:
                kelvin = h1270_normalize_color_temperature_kelvin(int(value))
                sent = await self._async_h1270_send_frames_lan_first(
                    device,
                    frames=(
                        h1270_segment_color_temperature_frame(
                            kelvin, H1270_MAIN_SEGMENT_MASK
                        ),
                        h1270_segment_color_temperature_frame(
                            kelvin, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                        ),
                    ),
                    expected_prefix=b"\x33\x05",
                    label="h1270_master_segment_cct",
                )
                if not sent.get("success"):
                    raise GoveeOpenApiError(
                        f"H1270 merged CCT failed: {sent.get('error', sent)}"
                    )
                fields = {
                    "color_temp_kelvin": kelvin,
                    "color_temp_rendering": "native_15_01_kelvin",
                }

            for zone in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND):
                self._update_h1270_zone_visual_state(
                    device, zone, **fields, source=f"master_{command}"
                )
            self.async_set_updated_data(self.devices)
            self._schedule_post_write_refresh(device)

    async def set_brightness(self, device: GoveeDevice, brightness: int) -> None:
        if device.sku.upper() == H1270_SKU:
            await self._async_set_h1270_master_visual(
                device, "brightness", int(brightness)
            )
            return
        await device.set_brightness(brightness)
        self._schedule_post_write_refresh(device)

    async def set_rgb_color(
        self, device: GoveeDevice, red: int, green: int, blue: int
    ) -> None:
        if device.sku.upper() == H1270_SKU:
            await self._async_set_h1270_master_visual(
                device, "rgb", (int(red), int(green), int(blue))
            )
            return
        await device.set_rgb_color(red, green, blue)
        self._schedule_post_write_refresh(device)

    async def set_temperature(self, device: GoveeDevice, temperature: int) -> None:
        if device.sku.upper() == H1270_SKU:
            await self._async_set_h1270_master_visual(
                device, "color_temp", int(temperature)
            )
            return
        await device.set_temperature(temperature)
        self._schedule_post_write_refresh(device)

    async def set_scene(self, device: GoveeDevice, scene: str) -> None:
        if self.h1270_screen_sync_blocks_visual_writes(device):
            self._record_h1270_suppressed_visual_write(device, "scene", scene)
            return
        await device.set_scene(scene)
        self._schedule_post_write_refresh(device)

    @property
    def configured_api_key(self) -> str:
        """Return the API key used by the currently loaded coordinator."""
        return self._api_key

    def h1270_draw_mode_config(self, device: GoveeDevice) -> dict[str, Any]:
        """Return persisted Draw Mode options for one H1270.

        Draw Mode itself is runtime renderer ownership established only by a
        verified A4 upload. The persisted option merely controls whether HA
        light entities are marked unavailable while that ownership is active.
        """
        key = self._fingerprint(device)
        raw_all = self._config_entry.options.get(CONF_H1270_DRAW_MODE, {})
        raw = raw_all.get(key, {}) if isinstance(raw_all, dict) else {}
        if not isinstance(raw, dict):
            raw = {}
        return {
            "lights_unavailable": bool(
                raw.get(CONF_DRAW_MODE_LIGHTS_UNAVAILABLE, False)
            ),
        }

    async def async_set_h1270_draw_mode_config(
        self,
        device: GoveeDevice,
        *,
        lights_unavailable: bool | None = None,
    ) -> dict[str, Any]:
        """Persist entity-driven Draw Mode options without reloading HA."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("Draw Mode is H1270-only")
        current = self.h1270_draw_mode_config(device)
        new_lights_unavailable = (
            current["lights_unavailable"]
            if lights_unavailable is None
            else bool(lights_unavailable)
        )
        key = self._fingerprint(device)
        raw_all = self._config_entry.options.get(CONF_H1270_DRAW_MODE, {})
        all_settings = dict(raw_all) if isinstance(raw_all, dict) else {}
        all_settings[key] = {
            CONF_DRAW_MODE_LIGHTS_UNAVAILABLE: new_lights_unavailable,
        }
        options = dict(self._config_entry.options)
        options[CONF_H1270_DRAW_MODE] = all_settings
        self._hass.config_entries.async_update_entry(
            self._config_entry, options=options
        )
        state = self._h1270_draw_mode_state.setdefault(key, {})
        state["lights_unavailable"] = new_lights_unavailable
        self.async_set_updated_data(self.devices)
        return {"lights_unavailable": new_lights_unavailable}

    def h1270_draw_mode_state(self, device: GoveeDevice) -> dict[str, Any]:
        """Return tracked A4 renderer ownership for one H1270."""
        key = self._fingerprint(device)
        state = self._h1270_draw_mode_state.setdefault(
            key,
            {
                "active": False,
                "source": "idle",
                "target_zone": None,
                "activated_at": None,
                "last_operation_id": None,
                "last_exit": None,
            },
        )
        state["lights_unavailable"] = self.h1270_draw_mode_config(device)[
            "lights_unavailable"
        ]
        return dict(state)

    def h1270_draw_mode_marks_lights_unavailable(
        self, device: GoveeDevice
    ) -> bool:
        """Return whether tracked Draw Mode should hide H1270 light entities."""
        if device.sku.upper() != H1270_SKU:
            return False
        state = self._h1270_draw_mode_state.get(self._fingerprint(device), {})
        return bool(
            state.get("active")
            and self.h1270_draw_mode_config(device)["lights_unavailable"]
        )

    async def async_enter_h1270_draw_mode(
        self,
        device: GoveeDevice,
        *,
        source: str,
        target_zone: str,
        result: dict[str, Any],
        operation_id: str | None = None,
    ) -> dict[str, Any]:
        """Track Draw Mode only after authenticated A4 and activation ACKs.

        This is deliberately not described as physical readback. It records
        that this integration successfully handed renderer ownership to the
        proven A4 path.
        """
        if device.sku.upper() != H1270_SKU:
            return {"active": False, "reason": "not_h1270"}
        verified = bool(
            result.get("success")
            and result.get("a4_ack_authenticated") is True
            and result.get("activation_ack_authenticated") is True
        )
        if not verified:
            return {
                "active": False,
                "reason": "a4_activation_not_verified",
                "a4_ack_authenticated": bool(result.get("a4_ack_authenticated")),
                "activation_ack_authenticated": bool(
                    result.get("activation_ack_authenticated")
                ),
            }
        key = self._fingerprint(device)
        state = self._h1270_draw_mode_state.setdefault(key, {})
        state.update(
            {
                "active": True,
                "source": str(source),
                "target_zone": str(target_zone),
                "activated_at": datetime.now(timezone.utc).isoformat(),
                "last_operation_id": operation_id,
                "a4_ack_authenticated": True,
                "activation_ack_authenticated": True,
                "last_exit": None,
                "lights_unavailable": self.h1270_draw_mode_config(device)[
                    "lights_unavailable"
                ],
            }
        )
        self.async_set_updated_data(self.devices)
        return dict(state)

    async def async_exit_h1270_draw_mode(
        self,
        device: GoveeDevice,
        *,
        reason: str = "draw_mode_switch_off",
    ) -> dict[str, Any]:
        """Restore retained normal rendering and release Draw Mode ownership."""
        if device.sku.upper() != H1270_SKU:
            return {"success": False, "reason": "not_h1270"}
        key = self._fingerprint(device)
        state = self._h1270_draw_mode_state.setdefault(key, {"active": False})
        if not state.get("active"):
            result = {"success": True, "reason": "already_inactive"}
            state["last_exit"] = dict(result)
            return result
        restore = await self.async_restore_h1270_normal_visual_state(
            device, reason=reason
        )
        state["last_exit"] = dict(restore)
        state["last_exit_at"] = datetime.now(timezone.utc).isoformat()
        if restore.get("success"):
            state["active"] = False
            state["source"] = "normal_renderer"
            state["target_zone"] = None
        self.async_set_updated_data(self.devices)
        return {
            "success": bool(restore.get("success")),
            "draw_mode_active": bool(state.get("active")),
            "restore": restore,
        }

    def h1270_screen_sync_video_active(self, device: GoveeDevice) -> bool:
        """Return whether an armed Screen Sync receiver has fresh valid video."""
        if device.sku.upper() != H1270_SKU:
            return False
        protocol = self._h1270_screen_sync_protocols.get(
            self._fingerprint(device)
        )
        return bool(
            protocol is not None
            and protocol.video_active(H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS)
        )

    def h1270_screen_sync_blocks_visual_writes(
        self, device: GoveeDevice
    ) -> bool:
        """Protect live Screen Sync from normal HA color/brightness writers.

        Power remains controllable.  Visual writes are suppressed only while
        fresh video is actually arriving, so Adaptive Lighting and ordinary
        light controls work normally again while Screen Sync waits for video.
        """
        return self.h1270_screen_sync_video_active(device)

    def h1270_screen_sync_marks_lights_unavailable(
        self, device: GoveeDevice
    ) -> bool:
        """Return whether actively rendered Screen Sync should hide H1270 lights.

        During auto-power/startup the entities stay available; only actively
        rendered video may mark them unavailable.
        """
        state = self._h1270_screen_sync_state.get(
            self._fingerprint(device), {}
        )
        return bool(
            self.h1270_screen_sync_config(device)["lights_unavailable"]
            and state.get("status") == "receiving_video"
            and self.h1270_screen_sync_video_active(device)
        )

    def h1270_screen_sync_keeps_lights_available(
        self, device: GoveeDevice
    ) -> bool:
        """Keep H1270 light entities available during live sync when requested."""
        return bool(
            self.h1270_screen_sync_video_active(device)
            and not self.h1270_screen_sync_config(device)["lights_unavailable"]
        )

    def h1270_merged_brightness(self, device: GoveeDevice) -> int:
        """Return physical-LED-weighted whole-lamp brightness."""
        if device.sku.upper() != H1270_SKU:
            return max(0, min(100, int(device.brightness or 0)))
        state = self.h1270_merged_visual_state(device)
        return max(0, min(100, int(state["brightness"])))

    def h1270_merged_power_state(self, device: GoveeDevice) -> bool:
        """Return whether any physically represented child is visibly emitting."""
        if device.sku.upper() != H1270_SKU:
            return bool(device.on)
        if not self.h1270_fixture_effective_on(device):
            return False
        key = self._fingerprint(device)
        if not self._h1270_zone_state_known.get(key):
            return bool(device.on)
        return bool(
            self.h1270_main_effective_on(device)
            or self.h1270_background_effective_on(device)
        )

    def h1270_merged_display_power_state(self, device: GoveeDevice) -> bool:
        """Return HA-facing merged power, honoring any pending zone commands."""
        if device.sku.upper() != H1270_SKU:
            return bool(device.on)
        key = self._fingerprint(device)
        if self._h1270_zone_pending_state.get(key):
            return bool(
                self.h1270_main_display_on(device)
                or self.h1270_background_display_on(device)
            )
        return self.h1270_merged_power_state(device)

    def h1270_screen_sync_effective_lamp_on(
        self, device: GoveeDevice, reported: bool | None = None
    ) -> bool:
        """Return stable fixture power using real LAN status plus ON grace."""
        if device.sku.upper() != H1270_SKU:
            return bool(device.on) if reported is None else bool(reported)
        if self._h1270_power_grace_active(device):
            return True
        if reported is not None:
            return bool(reported)
        return self.h1270_fixture_reported_on(device)

    def h1270_screen_sync_config(self, device: GoveeDevice) -> dict[str, Any]:
        """Return persisted per-H1270 Screen Sync options with safe defaults."""
        key = self._fingerprint(device)
        raw_all = self._config_entry.options.get(CONF_H1270_SCREEN_SYNC, {})
        raw = raw_all.get(key, {}) if isinstance(raw_all, dict) else {}
        if not isinstance(raw, dict):
            raw = {}
        try:
            port = int(raw.get(CONF_SCREEN_SYNC_PORT, H1270_SCREEN_SYNC_DEFAULT_PORT))
        except (TypeError, ValueError):
            port = H1270_SCREEN_SYNC_DEFAULT_PORT
        if not 1024 <= port <= 65535:
            port = H1270_SCREEN_SYNC_DEFAULT_PORT
        try:
            fps = int(raw.get(CONF_SCREEN_SYNC_FPS, H1270_SCREEN_SYNC_DEFAULT_FPS))
        except (TypeError, ValueError):
            fps = H1270_SCREEN_SYNC_DEFAULT_FPS
        if not H1270_SCREEN_SYNC_MIN_FPS <= fps <= H1270_SCREEN_SYNC_MAX_FPS:
            fps = H1270_SCREEN_SYNC_DEFAULT_FPS
        return {
            "auto_start": bool(raw.get(CONF_SCREEN_SYNC_AUTO_START, False)),
            "port": port,
            "fps": fps,
            "lights_unavailable": bool(
                raw.get(CONF_SCREEN_SYNC_LIGHTS_UNAVAILABLE, False)
            ),
        }

    async def async_set_h1270_screen_sync_config(
        self,
        device: GoveeDevice,
        *,
        auto_start: bool | None = None,
        port: int | None = None,
        fps: int | None = None,
        lights_unavailable: bool | None = None,
    ) -> dict[str, Any]:
        """Persist entity-driven Screen Sync settings for one H1270.

        These values live in the config entry only as private persistence for
        the entities; they are deliberately not exposed through config flow.
        Changing the UDP port while Screen Sync is armed rebinds the listener
        immediately. If the new bind fails, the previous listener is restored
        and the persisted value is left unchanged.
        """
        if device.sku.upper() != H1270_SKU:
            raise ValueError("Screen Sync is H1270-only")

        current = self.h1270_screen_sync_config(device)
        new_auto = current["auto_start"] if auto_start is None else bool(auto_start)
        new_port = current["port"] if port is None else int(port)
        new_fps = current["fps"] if fps is None else int(fps)
        new_lights_unavailable = (
            current["lights_unavailable"]
            if lights_unavailable is None
            else bool(lights_unavailable)
        )
        if not 1024 <= new_port <= 65535:
            raise ValueError("Screen Sync UDP port must be 1024..65535")
        if not H1270_SCREEN_SYNC_MIN_FPS <= new_fps <= H1270_SCREEN_SYNC_MAX_FPS:
            raise ValueError(
                "Screen Sync FPS must be "
                f"{H1270_SCREEN_SYNC_MIN_FPS}..{H1270_SCREEN_SYNC_MAX_FPS}"
            )

        key = self._fingerprint(device)
        armed = key in self._h1270_screen_sync_protocols
        runtime_port = self._h1270_screen_sync_ports.get(key, current["port"])
        if port is not None and new_port != runtime_port and armed:
            try:
                await self.async_start_h1270_screen_sync(device, port=new_port)
            except Exception:
                # Best effort rollback: an unsuccessful rebind must not leave
                # an already-running Screen Sync disabled.
                with suppress(Exception):
                    await self.async_start_h1270_screen_sync(
                        device, port=int(runtime_port)
                    )
                raise

        protocol = self._h1270_screen_sync_protocols.get(key)
        if protocol is not None and fps is not None:
            protocol.set_target_fps(new_fps)

        raw_all = self._config_entry.options.get(CONF_H1270_SCREEN_SYNC, {})
        all_settings = dict(raw_all) if isinstance(raw_all, dict) else {}
        all_settings[key] = {
            CONF_SCREEN_SYNC_AUTO_START: new_auto,
            CONF_SCREEN_SYNC_PORT: new_port,
            CONF_SCREEN_SYNC_FPS: new_fps,
            CONF_SCREEN_SYNC_LIGHTS_UNAVAILABLE: new_lights_unavailable,
        }
        options = dict(self._config_entry.options)
        options[CONF_H1270_SCREEN_SYNC] = all_settings
        self._hass.config_entries.async_update_entry(
            self._config_entry, options=options
        )

        state = self._h1270_screen_sync_state.setdefault(key, {})
        state["auto_start"] = new_auto
        state["configured_port"] = new_port
        state["configured_fps"] = new_fps
        state["target_fps"] = new_fps
        state["lights_unavailable"] = new_lights_unavailable
        self.async_set_updated_data(self.devices)
        return {
            "auto_start": new_auto,
            "port": new_port,
            "fps": new_fps,
            "lights_unavailable": new_lights_unavailable,
        }

    def h1270_razer_state(self, device: GoveeDevice) -> dict[str, Any]:
        """Return direct Razer plus generic Screen Sync runtime state."""
        key = self._fingerprint(device)
        state = self._h1270_razer_state.setdefault(
            key,
            {
                "enabled": False,
                "commanded_enabled": None,
                "source": "idle",
                "owner": None,
                "last_frame_color_count": 0,
                "mapping": "h1270_razer_background11_slots11_12_unverified",
            },
        )
        task = self._h1270_razer_stream_tasks.get(key)
        state["streaming"] = bool(task is not None and not task.done())

        config = self.h1270_screen_sync_config(device)
        screen = self._h1270_screen_sync_state.setdefault(
            key,
            {
                "armed": False,
                "status": "stopped",
                "video_active": False,
            },
        )
        protocol = self._h1270_screen_sync_protocols.get(key)
        screen_view = dict(screen)
        screen_view.update(
            {
                "auto_start": config["auto_start"],
                "configured_port": config["port"],
                "configured_fps": config["fps"],
                "lights_unavailable": config["lights_unavailable"],
            }
        )
        if protocol is not None:
            diagnostics = protocol.diagnostics()
            screen_view.update(
                {
                    "armed": True,
                    "port": self._h1270_screen_sync_ports.get(key),
                    **diagnostics,
                }
            )
        else:
            screen_view["armed"] = False

        # Always surface the lamp-reported B2 state directly in diagnostics.
        # This also makes an absent B2 explicit instead of silently omitting
        # the 14.16 Razer guard fields from the service response.
        screen_view.setdefault(
            "razer_guard_commanded_off", bool(screen_view.get("armed"))
        )
        screen_view.setdefault(
            "razer_guard_reported_status", state.get("reported_status", "unknown")
        )
        screen_view.setdefault(
            "razer_guard_reported_enabled", state.get("reported_enabled")
        )
        screen_view.setdefault(
            "razer_guard_verified_off", state.get("reported_enabled") is False
        )
        screen_view.setdefault(
            "razer_guard_reported_at", state.get("reported_at")
        )
        screen_view["razer_device_reported_status"] = state.get(
            "reported_status", "unknown"
        )
        screen_view["razer_device_reported_enabled"] = state.get(
            "reported_enabled"
        )
        screen_view["razer_device_reported_at"] = state.get("reported_at")
        screen_view["merged_effective_on"] = self.h1270_merged_power_state(device)
        screen_view["fixture_reported_on"] = self.h1270_fixture_reported_on(device)
        screen_view["fixture_reported_at"] = self._h1270_fixture_reported_at.get(key)
        screen_view["fixture_power_source"] = "local_lan_status_onOff"
        screen_view["fixture_power_grace_active"] = self._h1270_power_grace_active(device)
        screen_view["main_zone_on"] = self.zone_state(device, H1270_ZONE_MAIN)
        screen_view["background_zone_on"] = self.zone_state(
            device, H1270_ZONE_BACKGROUND
        )
        screen_view["main_zone_desired_on"] = self.h1270_zone_desired_state(
            device, H1270_ZONE_MAIN
        )
        screen_view["background_zone_desired_on"] = self.h1270_zone_desired_state(
            device, H1270_ZONE_BACKGROUND
        )
        screen_view["main_zone_state_source"] = self.zone_source(
            device, H1270_ZONE_MAIN
        )
        screen_view["background_zone_state_source"] = self.zone_source(
            device, H1270_ZONE_BACKGROUND
        )
        screen_view["last_master_power_on"] = self._h1270_production_results.get(
            f"{key}:master_power_on"
        )
        screen_view["last_static_mode_acquire"] = self._h1270_production_results.get(
            f"{key}:static_mode_acquire"
        )

        state["screen_sync"] = screen_view
        # Keep the old nested attribute for automations/cards built against
        # 14.2, while all new UI and services use Screen Sync terminology.
        state["hyperhdr"] = {
            "active": bool(screen_view.get("armed")),
            "port": screen_view.get("port"),
            "received_frames": screen_view.get("received_frames", 0),
            "dropped_invalid": screen_view.get("dropped_invalid", 0),
            "last_source": screen_view.get("last_source"),
            "last_error": screen_view.get("last_error"),
        }
        return dict(state)

    def _stop_h1270_razer_stream_task(self, key: str) -> None:
        """Stop the 25 fps latest-frame sender for one H1270."""
        task = self._h1270_razer_stream_tasks.pop(key, None)
        if task is not None and not task.done():
            task.cancel()
        self._h1270_razer_packets.pop(key, None)

    def _ensure_h1270_razer_stream_task(self, device: GoveeDevice) -> None:
        """Continuously stream the newest calibrated B0 frame at 25 fps."""
        key = self._fingerprint(device)
        current = self._h1270_razer_stream_tasks.get(key)
        if current is not None and not current.done():
            return

        async def _stream() -> None:
            interval = 1.0 / float(H1270_RAZER_STREAM_FPS)
            try:
                while self._h1270_razer_state.get(key, {}).get("enabled"):
                    packet = self._h1270_razer_packets.get(key)
                    controller = self._controller_for(device)
                    if packet is not None and controller is not None:
                        try:
                            controller.send_h1270_razer_packet(device, packet)
                        except Exception as err:
                            state = self._h1270_razer_state.setdefault(key, {})
                            state["stream_error"] = f"{type(err).__name__}: {err}"
                            break
                    await asyncio.sleep(interval)
            except asyncio.CancelledError:
                raise
            finally:
                task = asyncio.current_task()
                if self._h1270_razer_stream_tasks.get(key) is task:
                    self._h1270_razer_stream_tasks.pop(key, None)

        # This stream is intentionally long-lived while Razer/Screen Sync is
        # active. Register it as a config-entry background task so Home
        # Assistant does not wait for it during bootstrap/async_block_till_done.
        self._h1270_razer_stream_tasks[key] = (
            self._config_entry.async_create_background_task(
                self._hass,
                _stream(),
                name=f"govee H1270 Razer stream {key}",
            )
        )

    async def async_h1270_command_razer_mode_verified(
        self,
        device: GoveeDevice,
        enabled: bool,
        *,
        timeout: float = 0.60,
    ) -> dict[str, Any]:
        """Send B1 and verify it against the next physical B2 reply when available."""
        controller = self._controller_for(device)
        if controller is None:
            return {
                "success": False,
                "transport": "none",
                "reported": False,
                "reported_status": "unknown",
                "verified": False,
                "error": "Razer mode verification requires the H1270 LAN path",
            }
        key = self._fingerprint(device)
        event = asyncio.Event()
        self._h1270_razer_status_events[key] = event
        packet = build_razer_mode_packet(bool(enabled))
        command_state = self._h1270_razer_state.setdefault(key, {})
        command_state["commanded_enabled"] = bool(enabled)
        command_state["last_commanded_at"] = datetime.now(timezone.utc).isoformat()
        command_state["last_mode_packet_hex"] = packet.hex()
        try:
            controller.send_h1270_razer_packet(device, packet)
            try:
                await asyncio.wait_for(event.wait(), timeout=timeout)
            except TimeoutError:
                state = self._h1270_razer_state.setdefault(key, {})
                return {
                    "success": True,
                    "transport": "lan",
                    "commanded_enabled": bool(enabled),
                    "reported": False,
                    "reported_enabled": None,
                    "reported_status": "unknown",
                    "verified": False,
                    "packet_hex": packet.hex(),
                    "last_known_reported_status": state.get("reported_status"),
                    "last_known_reported_at": state.get("reported_at"),
                }
            state = self._h1270_razer_state.setdefault(key, {})
            reported_enabled = state.get("reported_enabled")
            return {
                "success": True,
                "transport": "lan",
                "commanded_enabled": bool(enabled),
                "reported": reported_enabled is not None,
                "reported_enabled": reported_enabled,
                "reported_status": state.get("reported_status", "unknown"),
                "reported_at": state.get("reported_at"),
                "status_source": state.get("status_source"),
                "verified": (
                    reported_enabled is not None
                    and bool(reported_enabled) == bool(enabled)
                ),
                "packet_hex": packet.hex(),
            }
        finally:
            if self._h1270_razer_status_events.get(key) is event:
                self._h1270_razer_status_events.pop(key, None)

    async def _async_h1270_screen_sync_razer_guard_awake(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Force B1 OFF after the lamp is awake and retry B2 verification.

        Arming Screen Sync can happen while the fixture is physically off. In
        that state the H1270 often cannot return B2, so an early OFF command is
        not sufficient evidence that the later powered fixture is out of B1.
        Every *visible* Screen Sync session therefore reasserts B1 OFF only
        after power is established, before static-mode/native 33/05 takeover.
        """
        key = self._fingerprint(device)
        attempts: list[dict[str, Any]] = []
        final: dict[str, Any] | None = None
        for attempt in range(1, H1270_SCREEN_SYNC_RAZER_GUARD_ATTEMPTS + 1):
            result = await self.async_h1270_command_razer_mode_verified(
                device, False, timeout=H1270_SCREEN_SYNC_RAZER_GUARD_TIMEOUT
            )
            entry = {"attempt": attempt, **result}
            attempts.append(entry)
            final = result
            # A physical B2=0 is authoritative. If B2 still says enabled, retry;
            # if there is no B2 at all, retry to make the unacknowledged OFF
            # command itself robust before proceeding as unverified.
            if result.get("reported_enabled") is False:
                break
            if attempt < H1270_SCREEN_SYNC_RAZER_GUARD_ATTEMPTS:
                await asyncio.sleep(H1270_SCREEN_SYNC_RAZER_GUARD_RETRY_DELAY)

        final = final or {}
        razer = self._h1270_razer_state.setdefault(key, {})
        razer["commanded_enabled"] = False
        razer["screen_sync_guard_attempts"] = len(attempts)
        razer["screen_sync_guard_last_at"] = datetime.now(timezone.utc).isoformat()
        reported = final.get("reported_enabled")
        if reported is False:
            razer["enabled"] = False
            razer["owner"] = None
            self._stop_h1270_razer_stream_task(key)

        return {
            "success": final.get("success", False),
            "commanded_off": True,
            "attempt_count": len(attempts),
            "attempts": attempts,
            "reported": final.get("reported", False),
            "reported_enabled": reported,
            "reported_status": final.get("reported_status", "unknown"),
            "reported_at": final.get("reported_at"),
            "verified_off": reported is False,
            "still_reported_enabled": reported is True,
        }

    async def async_h1270_set_razer_mode(
        self,
        device: GoveeDevice,
        enabled: bool,
        *,
        source: str = "direct_razer",
        allow_power_on: bool = True,
        preblank: bool | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Enable/disable the calibrated H1270 Razer mode over LAN.

        Direct Razer mode keeps the historical behaviour and may power the
        fixture when explicitly requested. Native Screen Sync does not use this
        B1 path; its own fresh-video auto-power lifecycle is handled separately.
        """
        if device.sku.upper() != H1270_SKU:
            raise ValueError("Razer mode is H1270-only")
        controller = self._controller_for(device)
        if controller is None:
            return {
                "success": False,
                "transport": "none",
                "error": "Razer live mode requires the H1270 LAN path",
            }
        key = self._fingerprint(device)
        lock = self._h1270_live_locks.setdefault(key, asyncio.Lock())
        async with lock:
            current_enabled = bool(
                self._h1270_razer_state.get(key, {}).get("enabled")
            )
            if enabled and current_enabled and not force:
                return {
                    "success": True,
                    "enabled": True,
                    "transport": "lan",
                    "already_enabled": True,
                    "mapping": "h1270_razer_background11_slots11_12_unverified",
                }

            if (
                enabled
                and not allow_power_on
                and not self.h1270_screen_sync_effective_lamp_on(device)
            ):
                return {
                    "success": False,
                    "enabled": False,
                    "transport": "none",
                    "reason": "lamp_off",
                    "error": "H1270 lamp is off; Screen Sync remains armed",
                }

            powered_on_first = False
            preblank_result: dict[str, Any] | None = None
            if enabled:
                is_screen_sync = source.startswith("screen_sync")
                # Direct service calls historically staged black first.  For
                # protocol diagnostics (and Screen Sync) this can be disabled
                # explicitly so B1 can be tested without a normal-light write
                # changing the physical mode immediately beforehand.
                should_preblank = (not is_screen_sync) if preblank is None else bool(preblank)
                if should_preblank:
                    preblank_result = await self._async_h1270_stage_effect_blank(
                        device, "both", label=f"h1270_razer_start_{source}"
                    )
                    if not preblank_result.get("success"):
                        return {
                            "success": False,
                            "transport": preblank_result.get("transport", "none"),
                            "stage": "preblank",
                            "preblank": preblank_result,
                            "error": preblank_result.get("error")
                            or "H1270 Razer preblank failed",
                        }
                    await asyncio.sleep(0.03)
                if not self.h1270_screen_sync_effective_lamp_on(device):
                    if not allow_power_on:
                        return {
                            "success": False,
                            "enabled": False,
                            "transport": "none",
                            "reason": "lamp_off",
                            "preblank": preblank_result,
                            "error": "H1270 lamp turned off; Screen Sync remains armed",
                        }
                    await self.turn_on(device)
                    powered_on_first = True
                    await asyncio.sleep(0.50)
            else:
                self._stop_h1270_razer_stream_task(key)

            verify_result = await self.async_h1270_command_razer_mode_verified(
                device, bool(enabled)
            )
            packet = build_razer_mode_packet(bool(enabled))

            if enabled:
                await asyncio.sleep(H1270_RAZER_WARMUP_SECONDS)

            state = self._h1270_razer_state.setdefault(key, {})
            owner = (
                "screen_sync"
                if enabled and source.startswith("screen_sync")
                else ("direct_razer" if enabled else None)
            )
            reported_enabled = verify_result.get("reported_enabled")
            effective_enabled = (
                bool(reported_enabled)
                if reported_enabled is not None
                else bool(enabled)
            )
            state.update(
                {
                    "enabled": effective_enabled,
                    "commanded_enabled": bool(enabled),
                    "source": source if enabled else source,
                    "owner": owner,
                    "transport": "lan",
                    "powered_on_first": powered_on_first,
                    "preblank": preblank_result,
                    "last_mode_packet_hex": packet.hex(),
                    "mapping": "h1270_razer_background11_slots11_12_unverified",
                    "warmup_seconds": H1270_RAZER_WARMUP_SECONDS,
                    "forced": bool(force),
                    "preblank_requested": preblank,
                }
            )
            if not enabled:
                state["last_frame_color_count"] = 0
            self._append_history(
                device,
                {
                    "command": "h1270_razer_mode",
                    "enabled": bool(enabled),
                    "source": source,
                    "transport": "lan",
                    "powered_on_first": powered_on_first,
                    "preblank": preblank_result,
                    "mapping": "h1270_razer_background11_slots11_12_unverified",
                },
            )
            self.async_set_updated_data(self.devices)
            return {
                "success": True,
                "enabled": bool(enabled),
                "transport": "lan",
                "powered_on_first": powered_on_first,
                "preblank": preblank_result,
                "packet_hex": packet.hex(),
                "mapping": "h1270_razer_background11_slots11_12_unverified",
                "warmup_seconds": H1270_RAZER_WARMUP_SECONDS if enabled else 0,
                "reported": verify_result.get("reported", False),
                "reported_enabled": verify_result.get("reported_enabled"),
                "reported_status": verify_result.get("reported_status", "unknown"),
                "reported_at": verify_result.get("reported_at"),
                "verified": verify_result.get("verified", False),
                "forced": bool(force),
                "preblank_requested": preblank,
            }

    async def async_h1270_send_razer_colors(
        self,
        device: GoveeDevice,
        colors: tuple[tuple[int, int, int], ...],
        *,
        source: str = "live_canvas",
        allow_power_on: bool = True,
    ) -> dict[str, Any]:
        """Publish one calibrated 13-slot H1270 frame to the 25 fps sender."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("Razer live frames are H1270-only")
        normalized = resample_colors(colors, H1270_STUDIO_LIVE_COLORS)
        if not self.h1270_razer_state(device).get("enabled"):
            mode = await self.async_h1270_set_razer_mode(
                device,
                True,
                source=source,
                allow_power_on=allow_power_on,
            )
            if not mode.get("success"):
                return mode
        controller = self._controller_for(device)
        if controller is None:
            return {
                "success": False,
                "transport": "none",
                "error": "Razer live frame requires the H1270 LAN path",
            }
        if (
            not allow_power_on
            and not self.h1270_screen_sync_effective_lamp_on(device)
        ):
            return {
                "success": False,
                "transport": "none",
                "reason": "lamp_off",
                "error": "H1270 lamp is off; Screen Sync remains armed",
            }
        packet = build_razer_frame_packet(normalized)
        key = self._fingerprint(device)
        self._h1270_razer_packets[key] = packet
        controller.send_h1270_razer_packet(device, packet)
        self._ensure_h1270_razer_stream_task(device)
        state = self._h1270_razer_state.setdefault(key, {})
        owner = "screen_sync" if source.startswith("screen_sync") else "direct_razer"
        state.update(
            {
                "enabled": True,
                "source": source,
                "owner": owner,
                "transport": "lan",
                "last_frame_color_count": len(normalized),
                "last_frame_at": datetime.now(timezone.utc).isoformat(),
                "mapping": "h1270_razer_background11_slots11_12_unverified",
                "stream_fps": H1270_RAZER_STREAM_FPS,
            }
        )
        return {
            "success": True,
            "transport": "lan",
            "color_count": len(normalized),
            "mapping": "h1270_razer_background11_slots11_12_unverified",
            "stream_fps": H1270_RAZER_STREAM_FPS,
        }

    async def async_h1270_send_native_live_regions(
        self,
        device: GoveeDevice,
        colors: tuple[tuple[int, int, int], ...],
        *,
        source: str = "screen_sync_udpraw",
        region_indexes: tuple[int, ...] | None = None,
    ) -> dict[str, Any]:
        """Send native Main + Background Screen Sync regions LAN-first.

        ``region_indexes`` allows Screen Sync to send only changed native
        regions. Index 0 is Main mask 0x1000; indexes 1..12 are Background
        masks bit0..11. A full frame remains the default for compatibility.
        """
        if device.sku.upper() != H1270_SKU:
            raise ValueError("native live regions are H1270-only")
        if len(colors) != H1270_NATIVE_LIVE_REGIONS:
            raise ValueError("native live frame requires Main + 12 Background colors")

        if region_indexes is None:
            indexes = tuple(range(H1270_NATIVE_LIVE_REGIONS))
        else:
            indexes = tuple(dict.fromkeys(int(index) for index in region_indexes))
            if any(not 0 <= index < H1270_NATIVE_LIVE_REGIONS for index in indexes):
                raise ValueError("native live region index is outside 0..12")

        # Keep the Main write last whenever a batch also contains Background
        # regions.  The H1270 LAN transport is UDP/unacknowledged and the
        # physical panel is the critical full-fixture anchor; ending the native
        # batch with mask 0x1000 prevents the following halo section writes from
        # being the final renderer command seen by the lamp.
        send_indexes = tuple(index for index in indexes if index != 0)
        if 0 in indexes:
            send_indexes += (0,)

        frames: list[bytes] = []
        for index in send_indexes:
            if index == 0:
                mask = H1270_MAIN_SEGMENT_MASK
            else:
                mask = 1 << (index - 1)
            frames.append(h1270_segment_color_frame(*colors[index], mask))

        if not frames:
            return {
                "success": True,
                "transport": "none",
                "delivery": "not_needed",
                "frame_count": 0,
                "color_count": len(colors),
                "region_indexes": [],
                "send_order": [],
                "main_sent_last": False,
                "mapping": "native_main_mask_plus_12_background",
            }

        result = await self._async_h1270_send_frames_lan_first(
            device,
            frames=tuple(frames),
            expected_prefix=b"\x33\x05",
            label=f"h1270_native_live_{source}",
            schedule_refresh=False,
        )
        if result.get("success"):
            key = self._fingerprint(device)
            state = self._h1270_razer_state.setdefault(key, {})
            state.update(
                {
                    "enabled": False,
                    "source": source,
                    "owner": None,
                    "transport": result.get("transport"),
                    "last_frame_color_count": len(colors),
                    "last_native_region_count": len(indexes),
                    "last_frame_at": datetime.now(timezone.utc).isoformat(),
                    "mapping": "legacy_native_main_mask_plus_12_background",
                }
            )
        return {
            **result,
            "color_count": len(colors),
            "region_indexes": list(indexes),
            "send_order": list(send_indexes),
            "main_sent_last": bool(send_indexes and send_indexes[-1] == 0),
            "mapping": "native_main_mask_plus_12_background",
        }

    async def _async_power_on_h1270_for_screen_sync(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Power a fully-off H1270 for fresh Screen Sync video.

        This path intentionally bypasses ``turn_on()`` because Screen Sync
        reconciliation already owns the per-device transition lock and the
        ordinary merged-light method would recursively reconcile.  Fresh video
        is the power-on trigger: establish master + both physical zones first,
        then let the native 33/05 renderer take visual ownership.
        """
        if device.sku.upper() != H1270_SKU:
            return {"success": False, "reason": "not_h1270"}
        key = self._fingerprint(device)
        if self.h1270_screen_sync_effective_lamp_on(device):
            return {"success": True, "already_on": True}

        state = self._h1270_screen_sync_state.setdefault(key, {})
        state["power_before_video"] = False
        state["auto_power_requested_at"] = datetime.now(timezone.utc).isoformat()
        self._h1270_master_power_in_progress.add(key)
        self._h1270_power_on_grace_until[key] = self._hass.loop.time() + 2.5
        transports: dict[str, str] = {}
        try:
            master_power = await self._async_h1270_master_power_verified(device, True)
            state["auto_power_master_verification"] = master_power
            if not master_power.get("success"):
                self._h1270_power_on_grace_until.pop(key, None)
                raise GoveeOpenApiError(
                    "Screen Sync could not verify physical H1270 master ON"
                )
            await asyncio.sleep(H1270_MASTER_POWER_SETTLE_SECONDS)
            transports["main"] = await self.async_set_h1270_zone(
                device, H1270_ZONE_MAIN, True
            )
            await asyncio.sleep(0.04)
            transports["background"] = await self.async_set_h1270_zone(
                device, H1270_ZONE_BACKGROUND, True
            )
            await asyncio.sleep(0.06)
            self._set_zone_desired_state(
                device, H1270_ZONE_MAIN, True, "screen_sync_auto_power"
            )
            self._set_zone_desired_state(
                device, H1270_ZONE_BACKGROUND, True, "screen_sync_auto_power"
            )
            state["auto_powered_by_screen_sync"] = True
            state["auto_powered_on_at"] = datetime.now(timezone.utc).isoformat()
            state["auto_power_transports"] = dict(transports)
            return {
                "success": True,
                "auto_powered": True,
                "master_power": master_power,
                "main": True,
                "background": True,
                "transports": transports,
            }
        except Exception as err:
            state["auto_powered_by_screen_sync"] = False
            state["auto_power_error"] = f"{type(err).__name__}: {err}"
            return {
                "success": False,
                "reason": "auto_power_failed",
                "error": state["auto_power_error"],
                "transports": transports,
            }
        finally:
            self._h1270_master_power_in_progress.discard(key)

    async def _async_release_h1270_screen_sync_auto_power(
        self, device: GoveeDevice, *, reason: str
    ) -> dict[str, Any]:
        """Return a lamp that Screen Sync itself powered on back to OFF."""
        key = self._fingerprint(device)
        state = self._h1270_screen_sync_state.setdefault(key, {})
        if not state.get("auto_powered_by_screen_sync"):
            return {"success": True, "skipped": True, "reason": "not_auto_powered"}
        try:
            await device.turn_off()
            self._set_zone_desired_state(
                device, H1270_ZONE_MAIN, False, "screen_sync_auto_power_release"
            )
            self._set_zone_desired_state(
                device, H1270_ZONE_BACKGROUND, False, "screen_sync_auto_power_release"
            )
            state["auto_powered_by_screen_sync"] = False
            state["auto_powered_off_at"] = datetime.now(timezone.utc).isoformat()
            state["auto_power_release_reason"] = reason
            self._h1270_power_on_grace_until.pop(key, None)
            self._schedule_post_write_refresh(device)
            return {"success": True, "powered_off": True, "reason": reason}
        except Exception as err:
            state["auto_power_release_error"] = f"{type(err).__name__}: {err}"
            return {
                "success": False,
                "reason": reason,
                "error": state["auto_power_release_error"],
            }

    async def _async_prepare_h1270_screen_sync_zones(
        self, device: GoveeDevice
    ) -> dict[str, Any]:
        """Reassert both physical H1270 zones before native Screen Sync output.

        Fixture-wide LAN status cannot authoritatively distinguish Main from
        Background. In particular after restart it can seed both HA zone
        entities from ``device.on`` even when only one physical zone is on.

        This helper is called only after the fixture is already powered, either
        because it was on before video arrived or because fresh Screen Sync
        video auto-powered it. It sends the
        two verified 33/30 zone-ON writes before the first/resumed native 33/05
        frame. The cached zone state may only be a startup assumption rather
        than an EE30-authoritative read.
        """
        key = self._fingerprint(device)
        if not self.h1270_screen_sync_effective_lamp_on(device):
            return {
                "success": False,
                "reason": "lamp_off",
                "error": "H1270 lamp is off; Screen Sync remains armed",
            }

        # A fresh valid-video session owns the complete H1270 visual surface.
        # Do not inherit stale/partial cached zone state from normal operation:
        # that could start Screen Sync with Main logically OFF and filter region
        # 0 out forever while only the halo follows video.  Session acquisition
        # therefore converges both physical zones ON.  An explicit user zone-OFF
        # command *after* status reaches receiving_video is still respected for
        # the rest of the current session; the next new video session starts
        # full-fixture again.
        main_enabled = True
        background_enabled = True
        transports: dict[str, str] = {}
        try:
            transports["main"] = await self.async_set_h1270_zone(
                device, H1270_ZONE_MAIN, main_enabled
            )
            await asyncio.sleep(0.04)
            transports["background"] = await self.async_set_h1270_zone(
                device, H1270_ZONE_BACKGROUND, background_enabled
            )
            await asyncio.sleep(0.06)
        except Exception as err:
            return {
                "success": False,
                "reason": "zone_prepare_failed",
                "error": f"{type(err).__name__}: {err}",
                "transports": transports,
            }

        state = self._h1270_screen_sync_state.setdefault(key, {})
        state["zones_asserted_at"] = datetime.now(timezone.utc).isoformat()
        state["zones_asserted"] = {
            "main": main_enabled,
            "background": background_enabled,
        }
        state["zone_prepare_policy"] = "new_video_session_force_main_and_background_on"
        state["session_forced_full_zones"] = True
        state["zone_prepare_transports"] = dict(transports)
        return {
            "success": True,
            "main": main_enabled,
            "background": background_enabled,
            "policy": "new_video_session_force_main_and_background_on",
            "transports": transports,
        }

    async def _async_reconcile_h1270_screen_sync(
        self,
        device: GoveeDevice,
        *,
        lamp_on: bool | None = None,
    ) -> dict[str, Any]:
        """Serialize Screen Sync ownership transitions for one H1270."""
        key = self._fingerprint(device)
        lock = self._h1270_screen_sync_reconcile_locks.setdefault(
            key, asyncio.Lock()
        )
        async with lock:
            return await self._async_reconcile_h1270_screen_sync_locked(
                device, lamp_on=lamp_on
            )

    async def _async_reconcile_h1270_screen_sync_locked(
        self,
        device: GoveeDevice,
        *,
        lamp_on: bool | None = None,
    ) -> dict[str, Any]:
        """Apply Screen Sync through proven native Main + 12 Background frames.

        Production Screen Sync deliberately does not enter B1/Razer mode.
        Physical H1270 isolation testing proved that B1 blanks Main and that B0
        visibly drives only the Background halo. The native 33/05 segment path
        can address Main mask 0x1000 and all twelve Background masks together.
        """
        key = self._fingerprint(device)
        protocol = self._h1270_screen_sync_protocols.get(key)
        state = self._h1270_screen_sync_state.setdefault(
            key, {"armed": False, "status": "stopped", "video_active": False}
        )
        if key in self._h1270_master_power_in_progress:
            return dict(state)
        if key in self._h1270_normal_visual_in_progress:
            # A normal CCT/brightness write may have temporarily isolated one
            # zone. Wait for its finally block before acquiring or releasing
            # video ownership; the latest-frame buffer remains bounded.
            return dict(state)
        # Screen Sync is a high-frequency video path. Never fan every rendered
        # frame out through DataUpdateCoordinator: that causes all H1270
        # CoordinatorEntity instances (and therefore HA state/Recorder) to be
        # reconsidered at the lamp FPS. Only publish when externally meaningful
        # state changes. The internal runtime dictionaries still update for every
        # frame and remain available to services/diagnostics.
        published_snapshot = (
            state.get("status"),
            bool(state.get("video_active")),
            state.get("lamp_on"),
            state.get("last_error"),
        )

        def _publish_if_meaningful_change(*, force: bool = False) -> None:
            nonlocal published_snapshot
            current_snapshot = (
                state.get("status"),
                bool(state.get("video_active")),
                state.get("lamp_on"),
                state.get("last_error"),
            )
            if force or current_snapshot != published_snapshot:
                self.async_set_updated_data(self.devices)
                published_snapshot = current_snapshot

        if protocol is None:
            state.update({"armed": False, "status": "stopped", "video_active": False})
            return dict(state)

        state["armed"] = True
        video_active = protocol.video_active()
        state["video_active"] = video_active
        diagnostics = protocol.diagnostics()
        state["last_frame_age_seconds"] = diagnostics.get("last_frame_age_seconds")
        state["last_source"] = diagnostics.get("last_source")
        if diagnostics.get("last_error"):
            state["last_error"] = diagnostics["last_error"]

        # A stale/direct Razer session is incompatible with native Main output.
        # Release it once before native Screen Sync owns visual output.
        razer = self._h1270_razer_state.setdefault(key, {})
        if razer.get("reported_enabled") is True or razer.get("enabled"):
            with suppress(Exception):
                guard = await self.async_h1270_command_razer_mode_verified(
                    device, False
                )
                state["razer_guard_reported_status"] = guard.get(
                    "reported_status", "unknown"
                )
                state["razer_guard_reported_enabled"] = guard.get(
                    "reported_enabled"
                )
                state["razer_guard_verified_off"] = bool(
                    guard.get("reported_enabled") is False
                )
                state["razer_guard_reported_at"] = guard.get("reported_at")
                if guard.get("reported_enabled") is False:
                    razer["enabled"] = False
                    razer["owner"] = None
                    self._stop_h1270_razer_stream_task(key)

        if not video_active:
            previous_status = state.get("status")
            state["status"] = "waiting_for_video"
            render = self._h1270_screen_sync_render_state.setdefault(key, {})
            render["last_sent_colors"] = None
            render["last_keyframe_monotonic"] = None
            state["zones_prepared_for_session"] = False
            if previous_status in {"receiving_video", "starting"}:
                if state.get("auto_powered_by_screen_sync"):
                    release = await self._async_release_h1270_screen_sync_auto_power(
                        device, reason="screen_sync_video_lost"
                    )
                    state["auto_power_release_after_video"] = release
                    state["lamp_on"] = False if release.get("success") else (
                        self.h1270_screen_sync_effective_lamp_on(device, lamp_on)
                    )
                elif self.h1270_screen_sync_effective_lamp_on(device, lamp_on):
                    restore = await self.async_restore_h1270_normal_visual_state(
                        device, reason="screen_sync_video_lost"
                    )
                    state["normal_restore_after_video"] = restore
            _publish_if_meaningful_change()
            return dict(state)

        effective_lamp_on = self.h1270_screen_sync_effective_lamp_on(
            device, lamp_on
        )
        state["lamp_on"] = effective_lamp_on
        if key in self._h1270_master_power_in_progress:
            state["status"] = "starting"
            _publish_if_meaningful_change()
            return dict(state)
        if not effective_lamp_on:
            # Fresh valid video is an explicit power request. Screen Sync owns
            # this automatic ON lifecycle until video disappears or Screen Sync
            # is disarmed, at which point a lamp that started OFF is returned OFF.
            state["status"] = "starting"
            state["power_before_video"] = False
            _publish_if_meaningful_change()
            powered = await self._async_power_on_h1270_for_screen_sync(device)
            state["auto_power"] = powered
            if not powered.get("success"):
                state["status"] = "error"
                state["last_error"] = powered.get("error") or "Screen Sync auto-power failed"
                _publish_if_meaningful_change()
                return {**dict(state), "auto_power": powered}
            effective_lamp_on = True
            state["lamp_on"] = True
            # Auto-power already asserted Main + Background, so don't duplicate
            # those 33/30 writes before the first native video frame.
            state["zones_prepared_for_session"] = True
            state["zone_prepare"] = {
                **powered,
                "reused_auto_power": True,
            }
            render = self._h1270_screen_sync_render_state.setdefault(key, {})
            render["last_sent_colors"] = None
            render["last_keyframe_monotonic"] = None
        elif state.get("power_before_video") is None:
            # Record that this visible session inherited an already-powered lamp
            # so video loss restores normal appearance instead of powering off.
            state["power_before_video"] = True
            state["auto_powered_by_screen_sync"] = False

        colors = self._h1270_screen_sync_latest_colors.get(key)
        if colors is None:
            state["status"] = "waiting_for_video"
            _publish_if_meaningful_change()
            return dict(state)

        # Reassert the two physical zone latches only when beginning/resuming a
        # visible Screen Sync session, not for every incoming frame.
        beginning_session = state.get("status") != "receiving_video"
        if beginning_session:
            state["status"] = "starting"
            _publish_if_meaningful_change()

            # The listener may have been armed while the lamp was OFF. In that
            # case the earlier B1-OFF command could not be physically verified,
            # and trusting the cached False value can leave the awakened H1270
            # in exclusive Razer mode (Main black, halo still responsive).
            # Reassert B1 OFF *now*, while the lamp is known awake, and retry B2
            # verification before any native Main/halo rendering.
            awake_razer_guard = await self._async_h1270_screen_sync_razer_guard_awake(
                device
            )
            state["razer_guard_phase"] = "video_session_lamp_awake"
            state["razer_guard_awake"] = awake_razer_guard
            state["razer_guard_commanded_off"] = True
            state["razer_guard_attempt_count"] = awake_razer_guard.get(
                "attempt_count", 0
            )
            state["razer_guard_reported_status"] = awake_razer_guard.get(
                "reported_status", "unknown"
            )
            state["razer_guard_reported_enabled"] = awake_razer_guard.get(
                "reported_enabled"
            )
            state["razer_guard_verified_off"] = bool(
                awake_razer_guard.get("verified_off")
            )
            state["razer_guard_reported_at"] = awake_razer_guard.get(
                "reported_at"
            )
            if awake_razer_guard.get("still_reported_enabled"):
                state["status"] = "error"
                state["last_error"] = (
                    "H1270 still physically reports Razer/B1 enabled after "
                    f"{awake_razer_guard.get('attempt_count', 0)} OFF attempts"
                )
                _publish_if_meaningful_change()
                return {**dict(state), "razer_guard": awake_razer_guard}

            # Native 33/05 Screen Sync must not inherit a scene/DIY/A4 renderer
            # from before the power cycle.  After the awake Razer guard, force
            # the physical lamp into the normal static-colour family, reassert
            # both zones, and only then send the first native keyframe.
            static_mode = await self._async_h1270_acquire_static_render_mode(
                device, reason="screen_sync_begin"
            )
            state["screen_sync_static_mode_acquire"] = static_mode
            if not static_mode.get("success"):
                state["status"] = "error"
                state["last_error"] = (
                    static_mode.get("error")
                    or "Screen Sync could not acquire static render mode"
                )
                _publish_if_meaningful_change()
                return {**dict(state), "native": static_mode}

            # Always converge the two physical zone latches after the mode
            # switch.  This is intentionally repeated even after auto-power:
            # mode acquisition is a global visual command and zone intent must
            # remain authoritative, including partial-zone operation.
            prepared = await self._async_prepare_h1270_screen_sync_zones(device)
            state["zone_prepare"] = prepared
            if not prepared.get("success"):
                state["status"] = "error"
                state["last_error"] = (
                    prepared.get("error") or "Screen Sync zone preparation failed"
                )
                _publish_if_meaningful_change()
                return {**dict(state), "native": prepared}
            state["zones_prepared_for_session"] = True

        # Reduce the native 33/05 command load while preserving newest-frame
        # latency. Compare against what was actually sent, not the previous TV
        # frame, so deferred/small changes accumulate until they matter. Main
        # has a tighter threshold; Background updates are bounded and rotate
        # around the ring to prevent starvation. A periodic full keyframe
        # repairs UDP loss and any deferred drift.
        render = self._h1270_screen_sync_render_state.setdefault(
            key,
            {
                "last_sent_colors": None,
                "last_keyframe_monotonic": None,
                "ring_cursor": 0,
                "native_batches_sent": 0,
                "native_frames_sent": 0,
                "native_keyframes_sent": 0,
                "native_delta_batches_sent": 0,
                "native_no_change_skips": 0,
                "native_regions_deferred": 0,
            },
        )
        now_monotonic = self._hass.loop.time()
        last_keyframe = render.get("last_keyframe_monotonic")
        force_keyframe = bool(
            beginning_session
            or render.get("last_sent_colors") is None
            or last_keyframe is None
            or now_monotonic - float(last_keyframe)
            >= H1270_SCREEN_SYNC_KEYFRAME_SECONDS
        )
        selected, next_cursor, deferred = select_native_screen_sync_delta(
            colors,
            render.get("last_sent_colors"),
            force_keyframe=force_keyframe,
            ring_cursor=int(render.get("ring_cursor", 0)),
            max_regions=H1270_SCREEN_SYNC_MAX_DELTA_REGIONS,
        )
        main_enabled = self.zone_state(device, H1270_ZONE_MAIN)
        background_enabled = self.zone_state(device, H1270_ZONE_BACKGROUND)
        selected = tuple(
            index
            for index in selected
            if (index == 0 and main_enabled)
            or (index > 0 and background_enabled)
        )
        state["main_zone_on"] = main_enabled
        state["background_zone_on"] = background_enabled
        state["partial_zone_mode"] = bool(main_enabled) != bool(background_enabled)
        render["ring_cursor"] = next_cursor
        render["native_regions_deferred"] = int(
            render.get("native_regions_deferred", 0)
        ) + deferred

        if not selected:
            render["native_no_change_skips"] = int(
                render.get("native_no_change_skips", 0)
            ) + 1
            state["status"] = "receiving_video"
            state["last_native_batch_kind"] = "unchanged_skip"
            state["last_native_batch_frame_count"] = 0
            state["native_batches_sent"] = int(render.get("native_batches_sent", 0))
            state["native_frames_sent"] = int(render.get("native_frames_sent", 0))
            state["native_keyframes_sent"] = int(render.get("native_keyframes_sent", 0))
            state["native_delta_batches_sent"] = int(
                render.get("native_delta_batches_sent", 0)
            )
            state["native_no_change_skips"] = int(
                render.get("native_no_change_skips", 0)
            )
            state["native_regions_deferred"] = int(
                render.get("native_regions_deferred", 0)
            )
            _publish_if_meaningful_change()
            return {**dict(state), "native": {"success": True, "skipped": True}}

        result = await self.async_h1270_send_native_live_regions(
            device,
            colors,
            source="screen_sync_udpraw",
            region_indexes=selected,
        )
        if not result.get("success"):
            state["status"] = "error"
            state["last_error"] = result.get("error") or str(result)
            _publish_if_meaningful_change()
            return {**dict(state), "native": result}

        previous = render.get("last_sent_colors")
        if previous is None or force_keyframe:
            sent_colors = list(colors)
        else:
            sent_colors = list(previous)
            for index in selected:
                sent_colors[index] = colors[index]
        render["last_sent_colors"] = tuple(sent_colors)
        if force_keyframe:
            render["last_keyframe_monotonic"] = now_monotonic
            render["native_keyframes_sent"] = int(
                render.get("native_keyframes_sent", 0)
            ) + 1
            batch_kind = "keyframe"
        else:
            render["native_delta_batches_sent"] = int(
                render.get("native_delta_batches_sent", 0)
            ) + 1
            batch_kind = "delta"
        render["native_batches_sent"] = int(render.get("native_batches_sent", 0)) + 1
        render["native_frames_sent"] = int(render.get("native_frames_sent", 0)) + len(selected)

        state["status"] = "receiving_video"
        state["last_output_at"] = datetime.now(timezone.utc).isoformat()
        state["output_transport"] = result.get("transport")
        state["output_mapping"] = "native_main_average_plus_12_background_delta"
        state["last_native_batch_kind"] = batch_kind
        state["last_native_batch_regions"] = list(selected)
        state["last_native_send_order"] = list(result.get("send_order") or [])
        state["last_native_main_sent_last"] = bool(result.get("main_sent_last"))
        state["last_native_batch_frame_count"] = len(selected)
        state["native_batches_sent"] = int(render["native_batches_sent"])
        state["native_frames_sent"] = int(render["native_frames_sent"])
        state["native_keyframes_sent"] = int(render["native_keyframes_sent"])
        state["native_delta_batches_sent"] = int(render["native_delta_batches_sent"])
        state["native_no_change_skips"] = int(render["native_no_change_skips"])
        state["native_regions_deferred"] = int(render["native_regions_deferred"])
        state["delta_main_threshold"] = H1270_SCREEN_SYNC_MAIN_DELTA_THRESHOLD
        state["delta_ring_threshold"] = H1270_SCREEN_SYNC_RING_DELTA_THRESHOLD
        state["delta_max_regions_per_batch"] = H1270_SCREEN_SYNC_MAX_DELTA_REGIONS
        state["keyframe_interval_seconds"] = H1270_SCREEN_SYNC_KEYFRAME_SECONDS
        _publish_if_meaningful_change()
        return {**dict(state), "native": result}

    def _ensure_h1270_screen_sync_watchdog(self, device: GoveeDevice) -> None:
        """Track source timeout and lamp transitions for native Screen Sync."""
        key = self._fingerprint(device)
        current = self._h1270_screen_sync_watchdogs.get(key)
        if current is not None and not current.done():
            return

        async def _watch() -> None:
            try:
                while key in self._h1270_screen_sync_protocols:
                    await asyncio.sleep(0.25)
                    protocol = self._h1270_screen_sync_protocols.get(key)
                    if protocol is None:
                        break
                    state = self._h1270_screen_sync_state.setdefault(key, {})
                    was_active = bool(state.get("video_active"))
                    is_active = protocol.video_active(
                        H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS
                    )
                    effective_lamp_on = self.h1270_screen_sync_effective_lamp_on(
                        device
                    )
                    previous_lamp_on = state.get("lamp_on")
                    needs_reconcile = (
                        was_active != is_active
                        or previous_lamp_on is None
                        or bool(previous_lamp_on) != bool(effective_lamp_on)
                    )
                    if (
                        is_active
                        and state.get("status") != "receiving_video"
                        and key not in self._h1270_master_power_in_progress
                    ):
                        needs_reconcile = True
                    if (
                        is_active
                        and not effective_lamp_on
                        and key not in self._h1270_master_power_in_progress
                    ):
                        needs_reconcile = True
                    if needs_reconcile:
                        await self._async_reconcile_h1270_screen_sync(device)
            except asyncio.CancelledError:
                raise
            finally:
                task = asyncio.current_task()
                if self._h1270_screen_sync_watchdogs.get(key) is task:
                    self._h1270_screen_sync_watchdogs.pop(key, None)

        self._h1270_screen_sync_watchdogs[key] = (
            self._config_entry.async_create_background_task(
                self._hass,
                _watch(),
                name=f"govee H1270 Screen Sync watchdog {key}",
            )
        )

    async def async_start_h1270_screen_sync(
        self,
        device: GoveeDevice,
        *,
        port: int = H1270_SCREEN_SYNC_DEFAULT_PORT,
    ) -> dict[str, Any]:
        """Arm udpraw Screen Sync; fresh valid video auto-powers H1270."""
        if device.sku.upper() != H1270_SKU:
            raise ValueError("Screen Sync is H1270-only")
        if not 1024 <= int(port) <= 65535:
            raise ValueError("Screen Sync UDP port must be 1024..65535")
        key = self._fingerprint(device)
        await self.async_stop_h1270_screen_sync(device, disable_razer=True)
        # Native Screen Sync and Razer/B1 are mutually exclusive. Do not trust
        # only the cached Razer flag: explicitly command B1 OFF and use the
        # physical B2 reply as verification when the lamp reports one. This is
        # idempotent; the B1 guard itself never powers the fixture on.
        razer_guard = await self.async_h1270_command_razer_mode_verified(
            device, False
        )
        razer = self._h1270_razer_state.setdefault(key, {})
        if razer_guard.get("reported_enabled") is False:
            razer["enabled"] = False
            razer["owner"] = None
            self._stop_h1270_razer_stream_task(key)

        async def on_frame(
            colors: tuple[tuple[int, int, int], ...], addr: tuple[str, int]
        ) -> None:
            self._h1270_screen_sync_latest_colors[key] = colors
            state = self._h1270_screen_sync_state.setdefault(key, {})
            state.update(
                {
                    "armed": True,
                    "video_active": True,
                    "last_video_at": datetime.now(timezone.utc).isoformat(),
                    "last_source": list(addr),
                    # Native mapping is [Main average, Background bit0..11].
                    "last_main_rgb": list(colors[0]),
                    "last_ring_nonblack_regions": sum(
                        1 for rgb in colors[1:] if any(rgb)
                    ),
                }
            )
            await self._async_reconcile_h1270_screen_sync(device)

        config = self.h1270_screen_sync_config(device)
        protocol = H1270ScreenSyncUdpProtocol(
            on_frame,
            mapping="native",
            target_fps=int(config["fps"]),
        )
        try:
            transport, _ = await self._hass.loop.create_datagram_endpoint(
                lambda: protocol,
                local_addr=("0.0.0.0", int(port)),
            )
        except Exception:
            protocol.close()
            raise

        self._h1270_screen_sync_protocols[key] = protocol
        self._h1270_screen_sync_transports[key] = transport
        self._h1270_screen_sync_ports[key] = int(port)
        state = self._h1270_screen_sync_state.setdefault(key, {})
        state.update(
            {
                "armed": True,
                "status": "waiting_for_video",
                "video_active": False,
                "port": int(port),
                "started_at": datetime.now(timezone.utc).isoformat(),
                "source_compatibility": ["HyperHDR", "Hyperion", "udpraw"],
                "source_timeout_seconds": H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS,
                "target_fps": int(config["fps"]),
                "configured_fps": int(config["fps"]),
                "lights_unavailable": bool(config["lights_unavailable"]),
                "auto_powered_by_screen_sync": False,
                "power_before_video": None,
                "razer_guard_commanded_off": True,
                "razer_guard_phase": "listener_armed_may_be_lamp_off",
                "razer_guard_reported_status": razer_guard.get(
                    "reported_status", "unknown"
                ),
                "razer_guard_reported_enabled": razer_guard.get(
                    "reported_enabled"
                ),
                "razer_guard_verified_off": bool(
                    razer_guard.get("reported_enabled") is False
                ),
                "razer_guard_reported_at": razer_guard.get("reported_at"),
            }
        )
        self._h1270_screen_sync_render_state[key] = {
            "last_sent_colors": None,
            "last_keyframe_monotonic": None,
            "ring_cursor": 0,
            "native_batches_sent": 0,
            "native_frames_sent": 0,
            "native_keyframes_sent": 0,
            "native_delta_batches_sent": 0,
            "native_no_change_skips": 0,
            "native_regions_deferred": 0,
        }
        state.update(
            {
                "delta_main_threshold": H1270_SCREEN_SYNC_MAIN_DELTA_THRESHOLD,
                "delta_ring_threshold": H1270_SCREEN_SYNC_RING_DELTA_THRESHOLD,
                "delta_max_regions_per_batch": H1270_SCREEN_SYNC_MAX_DELTA_REGIONS,
                "keyframe_interval_seconds": H1270_SCREEN_SYNC_KEYFRAME_SECONDS,
            }
        )
        state.pop("last_error", None)
        self._ensure_h1270_screen_sync_watchdog(device)
        self.async_set_updated_data(self.devices)
        return {
            "success": True,
            "armed": True,
            "status": "waiting_for_video",
            "listen_address": "0.0.0.0",
            "port": int(port),
            "transport": "udpraw_to_native_ptreal_lan",
            "lamp_power_control": True,
            "auto_power_on_video": True,
            "auto_power_off_if_started_off": True,
            "compatible_sources": ["HyperHDR", "Hyperion"],
            "mapping": (
                "33/05 Main mask 0x1000=whole-frame average; "
                "Background masks bit0..11=12 ordered perimeter buckets; "
                "delta batches + periodic full keyframes"
            ),
            "razer_b0_used": False,
            "razer_guard": razer_guard,
            "razer_verified_off": bool(
                razer_guard.get("reported_enabled") is False
            ),
            "native_frame_count": H1270_NATIVE_LIVE_REGIONS,
            "delta_max_regions_per_batch": H1270_SCREEN_SYNC_MAX_DELTA_REGIONS,
            "delta_main_threshold": H1270_SCREEN_SYNC_MAIN_DELTA_THRESHOLD,
            "delta_ring_threshold": H1270_SCREEN_SYNC_RING_DELTA_THRESHOLD,
            "keyframe_interval_seconds": H1270_SCREEN_SYNC_KEYFRAME_SECONDS,
            "target_fps": int(config["fps"]),
            "source_timeout_seconds": H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS,
        }

    async def async_stop_h1270_screen_sync(
        self,
        device: GoveeDevice,
        *,
        disable_razer: bool = True,
    ) -> dict[str, Any]:
        """Disarm Screen Sync and optionally release its Razer live session."""
        key = self._fingerprint(device)
        prior_state = dict(self._h1270_screen_sync_state.get(key, {}))
        protocol = self._h1270_screen_sync_protocols.pop(key, None)
        transport = self._h1270_screen_sync_transports.pop(key, None)
        port = self._h1270_screen_sync_ports.pop(key, None)
        watchdog = self._h1270_screen_sync_watchdogs.pop(key, None)
        if watchdog is not None and not watchdog.done():
            watchdog.cancel()
        if protocol is not None:
            protocol.close()
        elif transport is not None:
            transport.close()
        self._h1270_screen_sync_latest_colors.pop(key, None)
        self._h1270_screen_sync_render_state.pop(key, None)

        normal_restore: dict[str, Any] | None = None
        auto_power_release: dict[str, Any] | None = None
        if prior_state.get("auto_powered_by_screen_sync"):
            # The receiver is already disarmed, so release the power ownership
            # acquired when video arrived while the lamp was initially OFF.
            state_for_release = self._h1270_screen_sync_state.setdefault(key, {})
            state_for_release.update(prior_state)
            auto_power_release = await self._async_release_h1270_screen_sync_auto_power(
                device, reason="screen_sync_stopped"
            )
        elif (
            prior_state.get("status") in {"receiving_video", "starting"}
            and self.h1270_screen_sync_effective_lamp_on(device)
        ):
            normal_restore = await self.async_restore_h1270_normal_visual_state(
                device, reason="screen_sync_stopped"
            )

        razer_result: dict[str, Any] | None = None
        razer = self._h1270_razer_state.setdefault(key, {})
        if disable_razer and razer.get("enabled") and razer.get("owner") == "screen_sync":
            razer_result = await self.async_h1270_set_razer_mode(
                device, False, source="screen_sync_stop"
            )

        state = self._h1270_screen_sync_state.setdefault(key, {})
        state.update(
            {
                "armed": False,
                "status": "stopped",
                "video_active": False,
                "port": port,
                "stopped_at": datetime.now(timezone.utc).isoformat(),
            }
        )
        self.async_set_updated_data(self.devices)
        return {
            "success": True,
            "stopped": protocol is not None or transport is not None,
            "armed": False,
            "port": port,
            "razer": razer_result,
            "normal_restore": normal_restore,
            "auto_power_release": auto_power_release,
        }

    async def async_restore_h1270_screen_sync(self) -> None:
        """Restore per-device Screen Sync listeners configured for auto-start."""
        for device in self.devices:
            if device.sku.upper() != H1270_SKU:
                continue
            config = self.h1270_screen_sync_config(device)
            key = self._fingerprint(device)
            state = self._h1270_screen_sync_state.setdefault(key, {})
            state["auto_start"] = config["auto_start"]
            state["configured_port"] = config["port"]
            state["configured_fps"] = config["fps"]
            state["target_fps"] = config["fps"]
            state["lights_unavailable"] = config["lights_unavailable"]
            if not config["auto_start"]:
                continue
            try:
                result = await self.async_start_h1270_screen_sync(
                    device, port=int(config["port"])
                )
                _LOGGER.info(
                    "Restored H1270 Screen Sync for %s on UDP %s: %s",
                    key,
                    config["port"],
                    result.get("status"),
                )
            except Exception as err:
                state.update(
                    {
                        "armed": False,
                        "status": "error",
                        "last_error": f"{type(err).__name__}: {err}",
                    }
                )
                _LOGGER.error(
                    "Could not auto-start H1270 Screen Sync for %s on UDP %s: %s",
                    key,
                    config["port"],
                    err,
                )
        self.async_set_updated_data(self.devices)

    # Backward-compatible method aliases for pre-14.3 callers. New UI and
    # services call Screen Sync directly.
    async def async_start_h1270_hyperhdr(
        self,
        device: GoveeDevice,
        *,
        port: int = H1270_SCREEN_SYNC_DEFAULT_PORT,
    ) -> dict[str, Any]:
        return await self.async_start_h1270_screen_sync(device, port=port)

    async def async_stop_h1270_hyperhdr(
        self,
        device: GoveeDevice,
        *,
        disable_razer: bool = True,
    ) -> dict[str, Any]:
        return await self.async_stop_h1270_screen_sync(
            device, disable_razer=disable_razer
        )

    def advanced(self, local_device: GoveeDevice) -> OpenApiDevice | None:
        return self._advanced_by_fingerprint.get(self._fingerprint(local_device))

    def advanced_effects(self, local_device: GoveeDevice) -> dict[str, AdvancedEffect]:
        advanced = self.advanced(local_device)
        return advanced.effects if advanced else {}

    def zone_state(self, device: GoveeDevice, zone: int) -> bool:
        """Return only authenticated/physical current-runtime zone state."""
        key = self._fingerprint(device)
        if zone not in self._h1270_zone_state_known.get(key, set()):
            return False
        return bool(self._zone_state.get(key, {}).get(zone, False))

    def zone_source(self, device: GoveeDevice, zone: int) -> str:
        """Return the physical source or explicitly report unknown."""
        key = self._fingerprint(device)
        if zone not in self._h1270_zone_state_known.get(key, set()):
            return "physical_state_unavailable"
        return self._zone_source.get(key, {}).get(zone, "physical_state_unavailable")

    async def _async_set_h1270_both_zones(
        self,
        device: GoveeDevice,
        enabled: bool,
        *,
        reason: str,
        schedule_physical_refresh: bool = True,
    ) -> dict[str, str]:
        """Drive Main and Background as one paired power transaction.

        This uses only the captured 33/30 per-zone frames. On LAN each repeat
        sends Main and Background back-to-back before the retry delay, instead
        of completing every Main retry before starting Background. No combined
        or inferred H1270 power frame is introduced.
        """
        zones = (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND)
        key = self._fingerprint(device)
        controller = self._controller_for(device)
        fallback_reason: str | None = None
        transport = "lan"
        pending_generations = {
            zone: self._set_zone_pending_state(
                device,
                zone,
                enabled,
                f"paired_zone_command:{reason}",
                reuse_same=True,
            )
            for zone in zones
        }
        # Publish the requested HA state before transport/retry delays. AC03
        # later reconciles it to physical truth.
        self.async_set_updated_data(self.devices)

        def _rollback_pending() -> None:
            changed = False
            for zone, generation in pending_generations.items():
                changed |= self._clear_zone_pending_state(
                    device, zone, expected_generation=generation
                )
            if changed:
                self.async_set_updated_data(self.devices)

        if controller is not None:
            try:
                for attempt in range(H1270_ZONE_POWER_LAN_REPEATS):
                    controller.send_h1270_zone_frame(
                        device, H1270_ZONE_MAIN, enabled
                    )
                    controller.send_h1270_zone_frame(
                        device, H1270_ZONE_BACKGROUND, enabled
                    )
                    if attempt + 1 < H1270_ZONE_POWER_LAN_REPEATS:
                        await asyncio.sleep(H1270_ZONE_POWER_LAN_REPEAT_DELAY)
            except Exception as err:
                fallback_reason = f"{type(err).__name__}: {err}"
                _LOGGER.warning(
                    "H1270 paired zone LAN write failed; using BLE fallback: %s",
                    err,
                )
                controller = None

        if controller is None:
            address = self.h1270_ble_address(device)
            if address is None:
                _rollback_pending()
                raise GoveeOpenApiError(
                    "H1270 LAN unavailable and BLE address is unavailable"
                )
            result = await self._h1270_ble_probe.async_send_authenticated_frames(
                address,
                frames=(
                    (h1270_zone_frame(H1270_ZONE_MAIN, enabled), b"\x33\x30"),
                    (
                        h1270_zone_frame(H1270_ZONE_BACKGROUND, enabled),
                        b"\x33\x30",
                    ),
                ),
                label=f"both zones {'on' if enabled else 'off'} ({reason})",
            )
            if not result.get("success"):
                _rollback_pending()
                raise GoveeOpenApiError(
                    "H1270 paired LAN unavailable and BLE fallback failed: "
                    f"{result.get('error', result)}"
                )
            transport = "ble"

        desired_source = f"{transport}_paired_zone_command:{reason}"
        for zone, generation in pending_generations.items():
            self._commit_zone_pending_command(
                device,
                zone,
                generation,
                enabled,
                desired_source,
            )
        if enabled:
            self._h1270_master_forced_off.discard(key)

        render = self._h1270_screen_sync_render_state.get(key)
        if render is not None:
            render["last_keyframe_monotonic"] = None
        screen = self._h1270_screen_sync_state.get(key)
        if screen is not None:
            screen["zone_power_changed_at"] = datetime.now(timezone.utc).isoformat()
            screen["zone_power_changed"] = {
                "zones": [H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND],
                "enabled": bool(enabled),
                "transport": transport,
                "paired": True,
                "reason": reason,
            }

        history: dict[str, Any] = {
            "command": "h1270_zone_pair_tx",
            "zones": [H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND],
            "enabled": enabled,
            "transport": transport,
            "reason": reason,
        }
        if transport == "lan":
            history["tx_repeats"] = H1270_ZONE_POWER_LAN_REPEATS
        if fallback_reason is not None:
            history["fallback_reason"] = fallback_reason
        self._append_history(device, history)
        self._schedule_post_write_refresh(device)
        if schedule_physical_refresh:
            self._schedule_h1270_physical_state_refresh(
                device,
                reason=f"post_paired_zone_power_write:{reason}",
                delay=0.25,
            )
        self.async_set_updated_data(self.devices)
        return {"main": transport, "background": transport}

    async def async_set_h1270_zone(
        self, device: GoveeDevice, zone: int, enabled: bool
    ) -> str:
        """Set independent zone power LAN-first, authenticated BLE as fallback."""
        if zone not in (H1270_ZONE_MAIN, H1270_ZONE_BACKGROUND):
            raise ValueError("invalid H1270 zone")
        pending_generation = self._set_zone_pending_state(
            device,
            zone,
            enabled,
            "zone_command_requested",
        )
        # HA follows the requested power state immediately. This is explicitly
        # optimistic UI state; AC03 remains the physical authority.
        self.async_set_updated_data(self.devices)

        def _rollback_pending() -> None:
            if self._clear_zone_pending_state(
                device,
                zone,
                expected_generation=pending_generation,
            ):
                self.async_set_updated_data(self.devices)

        controller = self._controller_for(device)
        fallback_reason: str | None = None
        if controller is not None:
            try:
                for attempt in range(H1270_ZONE_POWER_LAN_REPEATS):
                    controller.send_h1270_zone_frame(device, zone, enabled)
                    if attempt + 1 < H1270_ZONE_POWER_LAN_REPEATS:
                        await asyncio.sleep(H1270_ZONE_POWER_LAN_REPEAT_DELAY)
                self._commit_zone_pending_command(
                    device,
                    zone,
                    pending_generation,
                    enabled,
                    "lan_zone_command_redundant",
                )
                if enabled:
                    self._h1270_master_forced_off.discard(self._fingerprint(device))
                render = self._h1270_screen_sync_render_state.get(
                    self._fingerprint(device)
                )
                if render is not None:
                    render["last_keyframe_monotonic"] = None
                screen = self._h1270_screen_sync_state.get(
                    self._fingerprint(device)
                )
                if screen is not None:
                    screen["zone_power_changed_at"] = (
                        datetime.now(timezone.utc).isoformat()
                    )
                    screen["zone_power_changed"] = {
                        "zone": zone, "enabled": bool(enabled), "transport": "lan"
                    }
                self._append_history(
                    device,
                    {
                        "command": "h1270_zone_tx",
                        "zone": zone,
                        "enabled": enabled,
                        "transport": "lan",
                        "tx_repeats": H1270_ZONE_POWER_LAN_REPEATS,
                    },
                )
                self._schedule_post_write_refresh(device)
                self._schedule_h1270_physical_state_refresh(
                    device, reason="post_zone_power_write", delay=0.25
                )
                self.async_set_updated_data(self.devices)
                return "lan"
            except Exception as err:
                fallback_reason = f"{type(err).__name__}: {err}"
                _LOGGER.warning(
                    "H1270 zone LAN write failed; using BLE fallback: %s", err
                )
        else:
            fallback_reason = "no LAN controller currently owns the H1270"

        address = self.h1270_ble_address(device)
        if address is None:
            _rollback_pending()
            raise GoveeOpenApiError(
                "H1270 LAN unavailable and BLE address is unavailable"
            )
        result = await self._h1270_ble_probe.async_send_authenticated_frames(
            address,
            frames=((h1270_zone_frame(zone, enabled), b"\x33\x30"),),
            label=f"zone {zone} {'on' if enabled else 'off'}",
        )
        if not result.get("success"):
            _rollback_pending()
            raise GoveeOpenApiError(
                f"H1270 LAN unavailable and BLE fallback failed: "
                f"{result.get('error', result)}"
            )
        self._commit_zone_pending_command(
            device,
            zone,
            pending_generation,
            enabled,
            "ble_zone_fallback",
        )
        if enabled:
            self._h1270_master_forced_off.discard(self._fingerprint(device))
        render = self._h1270_screen_sync_render_state.get(self._fingerprint(device))
        if render is not None:
            render["last_keyframe_monotonic"] = None
        screen = self._h1270_screen_sync_state.get(self._fingerprint(device))
        if screen is not None:
            screen["zone_power_changed_at"] = datetime.now(timezone.utc).isoformat()
            screen["zone_power_changed"] = {
                "zone": zone, "enabled": bool(enabled), "transport": "ble"
            }
        self._append_history(
            device,
            {
                "command": "h1270_zone_tx",
                "zone": zone,
                "enabled": enabled,
                "transport": "ble",
                "fallback_reason": fallback_reason,
            },
        )
        self._schedule_h1270_physical_state_refresh(
            device, reason="post_zone_power_write", delay=0.25
        )
        self.async_set_updated_data(self.devices)
        return "ble"

    def _sync_zone_state_from_openapi(
        self, local: GoveeDevice, advanced: OpenApiDevice
    ) -> None:
        """Do not use cloud/OpenAPI state as H1270 physical zone readback."""
        return

    async def async_setup_openapi(self) -> None:
        """Optional later enrichment; not required for local operation."""
        if not self._openapi:
            return

        try:
            raw_devices = await self._openapi.async_devices()
        except GoveeOpenApiError as err:
            _LOGGER.warning(
                "Govee advanced capabilities unavailable; LAN control remains active: %s",
                err,
            )
            return

        candidates: list[OpenApiDevice] = []
        for raw in raw_devices:
            if not isinstance(raw, dict) or not raw.get("device") or not raw.get("sku"):
                continue
            candidates.append(
                OpenApiDevice(
                    sku=str(raw["sku"]),
                    device_id=str(raw["device"]),
                    name=str(raw.get("deviceName") or raw["sku"]),
                    capabilities=list(raw.get("capabilities") or []),
                )
            )

        for local in self.devices:
            local_id = self._fingerprint(local)
            exact = next(
                (
                    candidate
                    for candidate in candidates
                    if normalize_device_id(candidate.device_id) == local_id
                ),
                None,
            )
            if exact is None:
                same_sku = [
                    candidate
                    for candidate in candidates
                    if candidate.sku.upper() == local.sku.upper()
                ]
                if len(same_sku) == 1:
                    exact = same_sku[0]

            if exact is None:
                continue

            self._advanced_by_fingerprint[local_id] = exact
            await self._async_load_effects(exact)

        await self._async_refresh_openapi(force=True)

    async def _async_load_effects(self, device: OpenApiDevice) -> None:
        for capability in device.capabilities:
            if capability.get("type") != "devices.capabilities.dynamic_scene":
                continue
            instance = str(capability.get("instance") or "scene")
            prefix = {
                "lightScene": "Scene",
                "diyScene": "DIY",
                "snapshot": "Snapshot",
            }.get(instance, instance)
            for name, value in enum_options(capability):
                label = f"{prefix}: {name}"
                device.effects[label] = AdvancedEffect(
                    label=label,
                    capability_type=str(capability.get("type")),
                    instance=instance,
                    value=value,
                )

        if not self._openapi:
            return
        for diy, prefix in ((False, "Scene"), (True, "DIY")):
            try:
                body = await self._openapi.async_scenes(device, diy=diy)
            except GoveeOpenApiError as err:
                _LOGGER.debug(
                    "Unable to load %s catalog for %s: %s",
                    prefix,
                    device.sku,
                    err,
                )
                continue
            device.effects.update(parse_effect_response(body, prefix))

    async def _async_refresh_openapi(self, *, force: bool = False) -> None:
        if not self._openapi or not self._advanced_by_fingerprint:
            return

        now = datetime.now(timezone.utc)
        if (
            not force
            and self._last_openapi_refresh is not None
            and now - self._last_openapi_refresh < OPENAPI_REFRESH
        ):
            return

        self._last_openapi_refresh = now
        for advanced in self._advanced_by_fingerprint.values():
            try:
                body = await self._openapi.async_state(advanced)
            except GoveeOpenApiError as err:
                _LOGGER.debug(
                    "OpenAPI state refresh failed for %s: %s", advanced.sku, err
                )
                continue
            advanced.state = parse_state(body)

            local = next(
                (
                    candidate
                    for candidate in self.devices
                    if self.advanced(candidate) is advanced
                ),
                None,
            )
            if local is not None and local.sku.upper() == H1270_SKU:
                self._sync_zone_state_from_openapi(local, advanced)

        self.async_set_updated_data(self.devices)

    async def async_control_advanced(
        self,
        local_device: GoveeDevice,
        capability_type: str,
        instance: str,
        value: Any,
    ) -> None:
        if not self._openapi:
            raise GoveeOpenApiError("Advanced API key is not configured")
        advanced = self.advanced(local_device)
        if not advanced:
            raise GoveeOpenApiError("No OpenAPI device matches this LAN device")
        await self._openapi.async_control(
            advanced, capability_type, instance, value
        )
        await self._async_refresh_openapi(force=True)

    @override
    async def _async_update_data(self) -> list[GoveeDevice]:
        for controller in self._controllers:
            controller.send_update_message()
        await self._async_refresh_openapi()
        return self.devices
