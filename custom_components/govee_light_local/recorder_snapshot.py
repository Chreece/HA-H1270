"""Bound high-frequency telemetry publication without delaying control state.

The coordinator and diagnostics services retain their full live data. The HA
entity snapshot samples only known observational fields; all other fields
(including unknown future fields) are compared immediately.
"""
from copy import deepcopy
from time import monotonic

TELEMETRY_FIELDS = frozenset({
    "reported_at", "fixture_reported_at", "razer_device_reported_at",
    "razer_guard_reported_at", "screen_sync_guard_last_at",
    "last_commanded_at", "last_known_reported_at", "last_b2_packet_hex",
    "screen_sync_guard_attempts", "last_frame_at", "last_frame_color_count",
    "last_video_at", "last_output_at", "last_frame_age_seconds",
    "received_frames", "output_frames", "coalesced_frames", "dropped_invalid",
    "effective_input_fps", "effective_output_fps", "last_source_color_count",
    "last_callback_ms", "average_callback_ms", "max_callback_ms",
    "last_decode_map_ms", "average_decode_map_ms", "max_decode_map_ms",
    "average_scheduler_lateness_ms", "max_scheduler_lateness_ms",
    "last_main_rgb", "last_ring_nonblack_regions", "last_native_batch_kind",
    "last_native_batch_regions", "last_native_send_order",
    "last_native_main_sent_last", "last_native_batch_frame_count",
    "native_batches_sent", "native_frames_sent", "native_keyframes_sent",
    "native_delta_batches_sent", "native_no_change_skips", "native_regions_deferred",
})


def _meaningful(value):
    if isinstance(value, dict):
        return {key: _meaningful(item) for key, item in value.items()
                if key not in TELEMETRY_FIELDS}
    if isinstance(value, (tuple, list)):
        return [_meaningful(item) for item in value]
    return value


class RecorderSnapshot:
    """Publish semantic transitions immediately; sample diagnostics at most once/minute.

    Sampling is opportunistic on existing coordinator updates, not a new polling
    task. Capture nested mutable data independently of the live coordinator.
    """

    def __init__(self, interval=60.0, clock=monotonic):
        self._interval = interval
        self._clock = clock
        self._last = None
        self._semantic = None
        self._published_at = 0.0

    def view(self, data):
        now = self._clock()
        semantic = _meaningful(data)
        if (self._last is None or semantic != self._semantic
                or now - self._published_at >= self._interval):
            self._last = deepcopy(data)
            self._semantic = deepcopy(semantic)
            self._published_at = now
        return self._last
