"""Local H1270 Razer/DreamView live-stream and Screen Sync helpers.

The B1 enable/disable packet and B0 frame envelope are based on community
reverse engineering of Govee's LAN ``razer`` channel plus physical H1270
testing. Current isolation tests prove that B1 is an exclusive renderer which
blanks the normal Main output, while B0 visibly drives only eleven Background
regions. Slots 11 and 12 have no verified visible Main effect and must not be
used by production Screen Sync.

Screen Sync is the generic backend udpraw receiver. HyperHDR and Hyperion are
compatible udpraw producers, but production H1270 Screen Sync uses the proven
native 33/05 segment path: whole-frame average -> Main mask 0x1000 and source
perimeter -> twelve Background masks. It never enters B1/Razer mode.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from time import monotonic
from typing import Any

H1270_RAZER_MAX_COLORS = 14  # Physical H1270 accepts <=14; 16+ were ignored.
H1270_STUDIO_LIVE_COLORS = 13
H1270_NATIVE_LIVE_REGIONS = 13  # Main + 12 proven native Background masks.
H1270_NATIVE_BACKGROUND_REGIONS = 12
H1270_RAZER_RING_REGIONS = 11
H1270_RAZER_MAIN_INDEX = 11  # Legacy/unverified slot; no visible Main effect.
H1270_RAZER_RESERVED_INDEX = 12
H1270_RAZER_WARMUP_SECONDS = 1.25
H1270_RAZER_STREAM_FPS = 25

H1270_SCREEN_SYNC_DEFAULT_PORT = 19447
H1270_SCREEN_SYNC_DEFAULT_FPS = 8
H1270_SCREEN_SYNC_MIN_FPS = 1
H1270_SCREEN_SYNC_MAX_FPS = 15
H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS = 2.0
# Native 33/05 Screen Sync traffic shaping. Main is visually important and
# uses a lower threshold. Background changes are bounded per render tick so a
# fast scene cannot flood the H1270 with all 13 region commands continuously.
# A full keyframe periodically repairs any UDP loss or deferred region drift.
H1270_SCREEN_SYNC_MAIN_DELTA_THRESHOLD = 4
H1270_SCREEN_SYNC_RING_DELTA_THRESHOLD = 10
H1270_SCREEN_SYNC_MAX_DELTA_REGIONS = 8
H1270_SCREEN_SYNC_KEYFRAME_SECONDS = 2.0
H1270_SCREEN_SYNC_MAX_SOURCE_COLORS = 2048
H1270_SCREEN_SYNC_MAX_DATAGRAM = H1270_SCREEN_SYNC_MAX_SOURCE_COLORS * 3

# Backward-compatible internal names for code/tests written before 14.3.
H1270_HYPERHDR_DEFAULT_PORT = H1270_SCREEN_SYNC_DEFAULT_PORT
H1270_HYPERHDR_MAX_SOURCE_COLORS = H1270_SCREEN_SYNC_MAX_SOURCE_COLORS
H1270_HYPERHDR_MAX_DATAGRAM = H1270_SCREEN_SYNC_MAX_DATAGRAM


def _xor(data: bytes) -> int:
    value = 0
    for byte in data:
        value ^= byte
    return value


def build_razer_mode_packet(enabled: bool) -> bytes:
    """Build captured/verified B1 Razer mode on/off packet."""
    body = bytes((0xBB, 0x00, 0x01, 0xB1, 0x01 if enabled else 0x00))
    return body + bytes((_xor(body),))


def parse_razer_status_packet(packet: bytes) -> bool:
    """Parse the physically decoded B2 Razer mode status response."""
    raw = bytes(packet)
    if len(raw) != 6 or raw[:4] != bytes((0xBB, 0x00, 0x01, 0xB2)):
        raise ValueError("not an H1270 B2 Razer status packet")
    if _xor(raw[:-1]) != raw[-1]:
        raise ValueError("invalid H1270 B2 Razer status checksum")
    if raw[4] not in (0, 1):
        raise ValueError("invalid H1270 B2 Razer status value")
    return bool(raw[4])


def build_razer_frame_packet(
    colors: tuple[tuple[int, int, int], ...],
) -> bytes:
    """Build the V2 B0 live-color envelope."""
    if not 1 <= len(colors) <= H1270_RAZER_MAX_COLORS:
        raise ValueError(
            f"Razer frame requires 1..{H1270_RAZER_MAX_COLORS} colors"
        )
    flat = bytearray()
    for rgb in colors:
        if len(rgb) != 3 or any(not 0 <= int(value) <= 255 for value in rgb):
            raise ValueError("Razer colors must be RGB values in range 0..255")
        flat.extend(int(value) for value in rgb)
    data = bytes((0x00, len(colors))) + bytes(flat)
    body = bytes((0xBB, (len(data) >> 8) & 0xFF, len(data) & 0xFF, 0xB0)) + data
    return body + bytes((_xor(body),))


def normalize_screen_sync_colors(data: bytes) -> tuple[tuple[int, int, int], ...]:
    """Decode generic udpraw RGB triplets with strict bounds."""
    if not data or len(data) % 3:
        raise ValueError("Screen Sync udpraw payload must contain RGB triplets")
    if len(data) > H1270_SCREEN_SYNC_MAX_DATAGRAM:
        raise ValueError(
            "Screen Sync udpraw payload exceeds "
            f"{H1270_SCREEN_SYNC_MAX_SOURCE_COLORS} colors"
        )
    return tuple(
        (data[index], data[index + 1], data[index + 2])
        for index in range(0, len(data), 3)
    )


def resample_colors(
    colors: tuple[tuple[int, int, int], ...],
    target_count: int = H1270_STUDIO_LIVE_COLORS,
) -> tuple[tuple[int, int, int], ...]:
    """Average an arbitrary ordered LED list into bounded regions."""
    if not colors:
        raise ValueError("At least one source color is required")
    if not 1 <= target_count <= H1270_RAZER_MAX_COLORS:
        raise ValueError("Invalid target color count")
    if len(colors) == target_count:
        return colors

    output: list[tuple[int, int, int]] = []
    source_count = len(colors)
    for target in range(target_count):
        start = (target * source_count) // target_count
        end = ((target + 1) * source_count) // target_count
        if end <= start:
            end = min(source_count, start + 1)
        bucket = colors[start:end] or (colors[min(start, source_count - 1)],)
        output.append(
            tuple(
                round(sum(rgb[channel] for rgb in bucket) / len(bucket))
                for channel in range(3)
            )
        )
    return tuple(output)


def average_color(colors: tuple[tuple[int, int, int], ...]) -> tuple[int, int, int]:
    """Return the RGB average of one non-empty color sequence."""
    if not colors:
        raise ValueError("At least one source color is required")
    return tuple(
        round(sum(rgb[channel] for rgb in colors) / len(colors))
        for channel in range(3)
    )


def map_screen_sync_razer_slots(
    colors: tuple[tuple[int, int, int], ...],
) -> tuple[tuple[int, int, int], ...]:
    """Legacy diagnostic B0 mapping; do not use for production Screen Sync.

    Physical isolation testing proves only slots 0..10 as visible Background
    regions. Slots 11 and 12 currently have no verified visible effect.
    """
    if not colors:
        raise ValueError("At least one source color is required")
    ring = resample_colors(colors, H1270_RAZER_RING_REGIONS)
    return (*ring, (0, 0, 0), (0, 0, 0))


def map_screen_sync_native_regions(
    colors: tuple[tuple[int, int, int], ...],
) -> tuple[tuple[int, int, int], ...]:
    """Map udpraw colors to proven native Main + 12 Background segments.

    Region 0 is the whole-frame average for Main mask 0x1000. Regions 1..12
    are ordered perimeter buckets for Background masks bit 0..11.
    """
    if not colors:
        raise ValueError("At least one source color is required")
    ring = resample_colors(colors, H1270_NATIVE_BACKGROUND_REGIONS)
    return (average_color(colors), *ring)


def _rgb_max_delta(
    first: tuple[int, int, int], second: tuple[int, int, int]
) -> int:
    """Return the largest per-channel difference between two RGB colors."""
    return max(abs(int(a) - int(b)) for a, b in zip(first, second, strict=True))


def select_native_screen_sync_delta(
    colors: tuple[tuple[int, int, int], ...],
    last_sent: tuple[tuple[int, int, int], ...] | None,
    *,
    force_keyframe: bool = False,
    ring_cursor: int = 0,
    max_regions: int = H1270_SCREEN_SYNC_MAX_DELTA_REGIONS,
) -> tuple[tuple[int, ...], int, int]:
    """Select bounded native regions for one Screen Sync transport batch.

    Main is index 0 and Background regions are indexes 1..12. Changes are
    compared with the last *physically sent* color, so deferred/small changes
    accumulate instead of being lost. Background selection rotates around the
    ring to prevent starvation during continuously changing video.

    Returns ``(selected_indexes, next_ring_cursor, deferred_count)``.
    """
    if len(colors) != H1270_NATIVE_LIVE_REGIONS:
        raise ValueError("native Screen Sync frame requires Main + 12 Background colors")
    if last_sent is not None and len(last_sent) != H1270_NATIVE_LIVE_REGIONS:
        raise ValueError("last native Screen Sync frame has invalid region count")
    max_regions = max(1, min(H1270_NATIVE_LIVE_REGIONS, int(max_regions)))
    cursor = int(ring_cursor) % H1270_NATIVE_BACKGROUND_REGIONS

    if force_keyframe or last_sent is None:
        return tuple(range(H1270_NATIVE_LIVE_REGIONS)), cursor, 0

    selected: list[int] = []
    if (
        _rgb_max_delta(colors[0], last_sent[0])
        >= H1270_SCREEN_SYNC_MAIN_DELTA_THRESHOLD
    ):
        selected.append(0)

    changed_ring = {
        index
        for index in range(1, H1270_NATIVE_LIVE_REGIONS)
        if _rgb_max_delta(colors[index], last_sent[index])
        >= H1270_SCREEN_SYNC_RING_DELTA_THRESHOLD
    }
    slots = max(0, max_regions - len(selected))
    chosen_ring: list[int] = []
    if slots and changed_ring:
        ordered = [
            1 + ((cursor + offset) % H1270_NATIVE_BACKGROUND_REGIONS)
            for offset in range(H1270_NATIVE_BACKGROUND_REGIONS)
        ]
        chosen_ring = [index for index in ordered if index in changed_ring][:slots]
        selected.extend(chosen_ring)

    next_cursor = cursor
    if chosen_ring:
        next_cursor = chosen_ring[-1] % H1270_NATIVE_BACKGROUND_REGIONS
    deferred = max(0, len(changed_ring) - len(chosen_ring))
    return tuple(selected), next_cursor, deferred


class H1270ScreenSyncUdpProtocol(asyncio.DatagramProtocol):
    """Coalescing udpraw receiver: process newest valid frame, drop stale work."""

    def __init__(
        self,
        on_frame: Callable[
            [tuple[tuple[int, int, int], ...], tuple[str, int]], Awaitable[None]
        ],
        *,
        calibrated_razer: bool | None = None,
        mapping: str | None = None,
        target_fps: int = H1270_SCREEN_SYNC_DEFAULT_FPS,
    ) -> None:
        self._on_frame = on_frame
        # Keep the pre-14.11 boolean API for tests/importers, but default new
        # callers to the native production mapping.
        if mapping is None:
            if calibrated_razer is True:
                mapping = "razer_diagnostic"
            elif calibrated_razer is False:
                mapping = "resample"
            else:
                mapping = "native"
        self._mapping = str(mapping)
        self.set_target_fps(target_fps)
        # Coalesce *raw* udpraw datagrams first. HyperHDR commonly sends ~50
        # FPS while the H1270 only needs 1..15 FPS. Pre-14.17 decoded and
        # resampled every incoming frame before dropping stale work, wasting
        # event-loop time on frames that could never reach the lamp.
        self._latest_raw: tuple[bytes, tuple[str, int]] | None = None
        self._next_emit_monotonic: float | None = None
        self._first_emit_started_monotonic: float | None = None
        self._last_emit_started_monotonic: float | None = None
        self._last_callback_duration_ms: float | None = None
        self._callback_duration_total_ms = 0.0
        self._callback_duration_max_ms = 0.0
        self._callback_attempts = 0
        self._decode_map_total_ms = 0.0
        self._decode_map_max_ms = 0.0
        self._decode_map_attempts = 0
        self._last_decode_map_ms: float | None = None
        self._scheduler_lateness_total_ms = 0.0
        self._scheduler_lateness_max_ms = 0.0
        self._scheduler_lateness_samples = 0
        self._first_received_monotonic: float | None = None
        self._last_received_monotonic: float | None = None
        self._last_source_color_count: int | None = None
        self._drain_task: asyncio.Task[None] | None = None
        self._closed = False
        self.transport: asyncio.DatagramTransport | None = None
        self.received = 0
        self.emitted = 0
        self.coalesced = 0
        self.dropped_invalid = 0
        self.last_source: tuple[str, int] | None = None
        self.last_error: str | None = None
        self.last_frame_monotonic: float | None = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        # Validate framing cheaply on ingress, but postpone RGB tuple creation,
        # averaging and resampling until the lamp-rate drain consumes the
        # newest frame. This is the key 14.17 CPU/event-loop optimization.
        if self._closed:
            return
        if not data or len(data) % 3:
            self.dropped_invalid += 1
            self.last_error = "Screen Sync udpraw payload must contain RGB triplets"
            return
        if len(data) > H1270_SCREEN_SYNC_MAX_DATAGRAM:
            self.dropped_invalid += 1
            self.last_error = (
                "Screen Sync udpraw payload exceeds "
                f"{H1270_SCREEN_SYNC_MAX_SOURCE_COLORS} colors"
            )
            return

        now = monotonic()
        self.received += 1
        if self._first_received_monotonic is None:
            self._first_received_monotonic = now
        self._last_received_monotonic = now
        self.last_source = addr
        self.last_frame_monotonic = now
        self._last_source_color_count = len(data) // 3
        if self._latest_raw is not None:
            self.coalesced += 1
        self._latest_raw = (bytes(data), addr)
        if self._drain_task is None or self._drain_task.done():
            self._drain_task = asyncio.create_task(self._drain_latest())

    def set_target_fps(self, target_fps: int | float) -> None:
        """Set the lamp-side output cap without changing UDP ingest rate."""
        fps = int(round(float(target_fps)))
        if not H1270_SCREEN_SYNC_MIN_FPS <= fps <= H1270_SCREEN_SYNC_MAX_FPS:
            raise ValueError(
                "Screen Sync FPS must be "
                f"{H1270_SCREEN_SYNC_MIN_FPS}..{H1270_SCREEN_SYNC_MAX_FPS}"
            )
        self._target_fps = fps
        # A live FPS change should take effect on the next newest frame rather
        # than inheriting a deadline calculated for the old rate.
        if hasattr(self, "_next_emit_monotonic"):
            self._next_emit_monotonic = None

    @property
    def target_fps(self) -> int:
        return self._target_fps

    async def _drain_latest(self) -> None:
        """Decode only newest frames and emit at a true start-to-start rate."""
        current_task = asyncio.current_task()
        try:
            while self._latest_raw is not None and not self._closed:
                deadline = self._next_emit_monotonic
                if deadline is not None:
                    delay = deadline - monotonic()
                    if delay > 0:
                        await asyncio.sleep(delay)

                if self._latest_raw is None or self._closed:
                    continue
                raw, addr = self._latest_raw
                self._latest_raw = None
                started = monotonic()
                if deadline is not None:
                    lateness_ms = max(0.0, (started - deadline) * 1000.0)
                    self._scheduler_lateness_total_ms += lateness_ms
                    self._scheduler_lateness_max_ms = max(
                        self._scheduler_lateness_max_ms, lateness_ms
                    )
                    self._scheduler_lateness_samples += 1
                if self._first_emit_started_monotonic is None:
                    self._first_emit_started_monotonic = started
                self._last_emit_started_monotonic = started
                interval = 1.0 / float(self._target_fps)

                decode_started = monotonic()
                try:
                    source = normalize_screen_sync_colors(raw)
                    if self._mapping == "native":
                        colors = map_screen_sync_native_regions(source)
                    elif self._mapping == "razer_diagnostic":
                        colors = map_screen_sync_razer_slots(source)
                    elif self._mapping == "resample":
                        colors = resample_colors(source, H1270_STUDIO_LIVE_COLORS)
                    else:
                        raise ValueError(f"Unknown Screen Sync mapping: {self._mapping}")
                except ValueError as err:
                    self.dropped_invalid += 1
                    self.last_error = str(err)
                    completed = monotonic()
                    self._next_emit_monotonic = max(started + interval, completed)
                    continue
                finally:
                    decoded = monotonic()
                    decode_ms = max(0.0, (decoded - decode_started) * 1000.0)
                    self._last_decode_map_ms = decode_ms
                    self._decode_map_attempts += 1
                    self._decode_map_total_ms += decode_ms
                    self._decode_map_max_ms = max(self._decode_map_max_ms, decode_ms)

                callback_started = monotonic()
                try:
                    await self._on_frame(colors, addr)
                    self.emitted += 1
                except asyncio.CancelledError:
                    raise
                except Exception as err:  # receiver must stay alive after one bad frame
                    self.last_error = str(err) or repr(err)
                finally:
                    completed = monotonic()
                    duration_ms = max(0.0, (completed - callback_started) * 1000.0)
                    self._last_callback_duration_ms = duration_ms
                    self._callback_attempts += 1
                    self._callback_duration_total_ms += duration_ms
                    self._callback_duration_max_ms = max(
                        self._callback_duration_max_ms, duration_ms
                    )
                    # Keep target cadence relative to frame processing start.
                    # If work overruns, skip sleeping rather than creating a
                    # stale-frame catch-up burst.
                    self._next_emit_monotonic = max(started + interval, completed)
        finally:
            # Close a small race where a datagram can arrive as the drain loop
            # is exiting: make the task slot empty atomically, then reschedule
            # if a newest frame appeared before completion.
            if self._drain_task is current_task:
                self._drain_task = None
            if self._latest_raw is not None and not self._closed:
                self._drain_task = asyncio.create_task(self._drain_latest())

    def error_received(self, exc: Exception) -> None:
        self.last_error = str(exc) or repr(exc)

    def close(self) -> None:
        self._closed = True
        self._latest_raw = None
        if self._drain_task and not self._drain_task.done():
            self._drain_task.cancel()
        if self.transport is not None:
            self.transport.close()
            self.transport = None

    def frame_age_seconds(self) -> float | None:
        if self.last_frame_monotonic is None:
            return None
        return max(0.0, monotonic() - self.last_frame_monotonic)

    def video_active(
        self, timeout: float = H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS
    ) -> bool:
        age = self.frame_age_seconds()
        return age is not None and age <= float(timeout)

    def diagnostics(self) -> dict[str, Any]:
        age = self.frame_age_seconds()
        effective_fps = None
        if (
            self.emitted > 1
            and self._first_emit_started_monotonic is not None
            and self._last_emit_started_monotonic is not None
            and self._last_emit_started_monotonic > self._first_emit_started_monotonic
        ):
            effective_fps = (self.emitted - 1) / (
                self._last_emit_started_monotonic - self._first_emit_started_monotonic
            )
        callback_avg_ms = (
            self._callback_duration_total_ms / self._callback_attempts
            if self._callback_attempts
            else None
        )
        decode_avg_ms = (
            self._decode_map_total_ms / self._decode_map_attempts
            if self._decode_map_attempts
            else None
        )
        lateness_avg_ms = (
            self._scheduler_lateness_total_ms / self._scheduler_lateness_samples
            if self._scheduler_lateness_samples
            else None
        )
        input_fps = None
        if (
            self.received > 1
            and self._first_received_monotonic is not None
            and self._last_received_monotonic is not None
            and self._last_received_monotonic > self._first_received_monotonic
        ):
            input_fps = (self.received - 1) / (
                self._last_received_monotonic - self._first_received_monotonic
            )
        return {
            "received_frames": self.received,
            "effective_input_fps": round(input_fps, 2) if input_fps else None,
            "last_source_color_count": self._last_source_color_count,
            "output_frames": self.emitted,
            "coalesced_frames": self.coalesced,
            "target_fps": self._target_fps,
            "effective_output_fps": round(effective_fps, 2) if effective_fps else None,
            "last_callback_ms": round(self._last_callback_duration_ms, 2)
            if self._last_callback_duration_ms is not None
            else None,
            "average_callback_ms": round(callback_avg_ms, 2)
            if callback_avg_ms is not None
            else None,
            "max_callback_ms": round(self._callback_duration_max_ms, 2),
            "last_decode_map_ms": round(self._last_decode_map_ms, 3)
            if self._last_decode_map_ms is not None
            else None,
            "average_decode_map_ms": round(decode_avg_ms, 3)
            if decode_avg_ms is not None
            else None,
            "max_decode_map_ms": round(self._decode_map_max_ms, 3),
            "average_scheduler_lateness_ms": round(lateness_avg_ms, 3)
            if lateness_avg_ms is not None
            else None,
            "max_scheduler_lateness_ms": round(
                self._scheduler_lateness_max_ms, 3
            ),
            "dropped_invalid": self.dropped_invalid,
            "last_source": list(self.last_source) if self.last_source else None,
            "last_error": self.last_error,
            "last_frame_age_seconds": round(age, 3) if age is not None else None,
            "video_active": self.video_active(),
            "source_timeout_seconds": H1270_SCREEN_SYNC_SOURCE_TIMEOUT_SECONDS,
            "target_color_count": H1270_NATIVE_LIVE_REGIONS
            if self._mapping == "native"
            else H1270_STUDIO_LIVE_COLORS,
            "mapping": {
                "native": "native_main_average_plus_12_background",
                "razer_diagnostic": "razer_background11_slots11_12_unverified",
                "resample": "experimental_resample",
            }.get(self._mapping, self._mapping),
        }


# Compatibility aliases for pre-14.3 imports. They are intentionally not the
# user-facing terminology anymore.
normalize_hyperhdr_colors = normalize_screen_sync_colors
map_hyperhdr_razer_slots = map_screen_sync_razer_slots
H1270HyperHdrUdpProtocol = H1270ScreenSyncUdpProtocol
