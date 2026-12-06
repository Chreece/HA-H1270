"""Pure H1270 hierarchical state aggregation helpers.

These helpers are presentation/state math only. They never build or transmit a
Govee command. The weights model the physical LED counts approved for H1270:
616 Main LEDs and 36 Halo LEDs split evenly across 12 independently addressed
Halo sections (3 LEDs per section).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

H1270_MAIN_LED_WEIGHT = 616
H1270_BACKGROUND_LED_WEIGHT = 36
H1270_BACKGROUND_SECTION_COUNT = 12
H1270_BACKGROUND_SECTION_LED_WEIGHT = 3
H1270_TOTAL_LED_WEIGHT = H1270_MAIN_LED_WEIGHT + H1270_BACKGROUND_LED_WEIGHT

assert (
    H1270_BACKGROUND_SECTION_COUNT * H1270_BACKGROUND_SECTION_LED_WEIGHT
    == H1270_BACKGROUND_LED_WEIGHT
)


def _clamp_level(value: Any) -> float:
    try:
        level = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(100.0, level))


def _rgb(value: Any) -> tuple[int, int, int]:
    try:
        items = tuple(int(component) for component in value)
    except (TypeError, ValueError):
        return (0, 0, 0)
    if len(items) != 3:
        return (0, 0, 0)
    return tuple(max(0, min(255, component)) for component in items)


def _level(state: dict[str, Any]) -> float:
    """Return exact aggregate level when available, otherwise normal brightness."""
    return _clamp_level(state.get("aggregation_brightness_exact", state.get("brightness", 0)))


def aggregate_visual_states(
    states: Sequence[dict[str, Any]],
    weights: Sequence[int],
    *,
    active: Sequence[bool] | None = None,
    fallback: dict[str, Any] | None = None,
    source: str = "weighted_physical_led_count",
) -> dict[str, Any]:
    """Return one weighted visual representation for a physical parent.

    Brightness is the weighted fraction of the parent's physical LED population
    that is emitting at the retained level. RGB and Kelvin are weighted by
    emitted contribution (LED weight * brightness), so a dim/off child cannot
    dominate the parent's colour. A mixed RGB/CCT population is represented as
    RGB because Home Assistant can expose only one colour mode at a time.
    """
    if len(states) != len(weights):
        raise ValueError("states and weights must have the same length")
    if not states:
        raise ValueError("at least one state is required")
    if any(int(weight) <= 0 for weight in weights):
        raise ValueError("all weights must be positive")
    if active is None:
        active = (True,) * len(states)
    if len(active) != len(states):
        raise ValueError("active and states must have the same length")

    total_weight = float(sum(int(weight) for weight in weights))
    level_numerator = 0.0
    emission_weights: list[float] = []
    visible: list[bool] = []

    for state, raw_weight, enabled in zip(states, weights, active, strict=True):
        color = _rgb(state.get("rgb", (0, 0, 0)))
        level = _level(state)
        is_visible = bool(enabled and level > 0.0 and any(color))
        visible.append(is_visible)
        if is_visible:
            weighted_level = float(raw_weight) * level
            level_numerator += weighted_level
            emission_weights.append(weighted_level)
        else:
            emission_weights.append(0.0)

    brightness_exact = level_numerator / total_weight
    result: dict[str, Any] = dict(fallback or {})
    result["brightness"] = max(0, min(100, round(brightness_exact)))
    result["aggregation_brightness_exact"] = brightness_exact
    result["aggregation_weight_total"] = int(total_weight)
    result["aggregation_emission_weight"] = level_numerator / 100.0
    result["aggregation_source"] = source

    total_emission = sum(emission_weights)
    if total_emission <= 0.0:
        result.setdefault("rgb", _rgb((fallback or {}).get("rgb", (0, 0, 0))))
        result.setdefault("color_mode", str((fallback or {}).get("color_mode", "rgb")))
        if result.get("color_temp_kelvin") is not None:
            result["color_temp_kelvin"] = max(
                2700, min(6500, int(result["color_temp_kelvin"]))
            )
        result["aggregation_visible_children"] = 0
        return result

    rgb_channels = []
    for channel in range(3):
        channel_value = sum(
            emission * _rgb(state.get("rgb", (0, 0, 0)))[channel]
            for state, emission in zip(states, emission_weights, strict=True)
        ) / total_emission
        rgb_channels.append(max(0, min(255, round(channel_value))))
    result["rgb"] = tuple(rgb_channels)
    result["last_nonblack_rgb"] = result["rgb"]
    result["aggregation_visible_children"] = sum(visible)

    visible_modes = [
        str(state.get("color_mode", "rgb"))
        for state, is_visible in zip(states, visible, strict=True)
        if is_visible
    ]
    if visible_modes and all(mode == "color_temp" for mode in visible_modes):
        kelvin_numerator = 0.0
        for state, emission, is_visible in zip(
            states, emission_weights, visible, strict=True
        ):
            if not is_visible:
                continue
            kelvin = max(2700, min(6500, int(state.get("color_temp_kelvin") or 4000)))
            kelvin_numerator += emission * kelvin
        result["color_mode"] = "color_temp"
        result["color_temp_kelvin"] = max(
            2700, min(6500, round(kelvin_numerator / total_emission))
        )
        result["color_temp_rendering"] = "weighted_hierarchical_kelvin_state"
    else:
        result["color_mode"] = "rgb"
        result.pop("color_temp_rendering", None)

    return result


def aggregate_background_sections(
    section_states: Sequence[dict[str, Any]],
    *,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate the twelve equal 3-LED Halo sections into Background state."""
    if len(section_states) != H1270_BACKGROUND_SECTION_COUNT:
        raise ValueError("H1270 Background requires exactly 12 section states")
    return aggregate_visual_states(
        section_states,
        (H1270_BACKGROUND_SECTION_LED_WEIGHT,) * H1270_BACKGROUND_SECTION_COUNT,
        fallback=fallback,
        source="background_12x3_physical_led_weighted",
    )


def aggregate_merged_state(
    main_state: dict[str, Any],
    background_state: dict[str, Any],
    *,
    main_active: bool,
    background_active: bool,
    fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Aggregate Main + already-aggregated Background without double counting Halo."""
    return aggregate_visual_states(
        (main_state, background_state),
        (H1270_MAIN_LED_WEIGHT, H1270_BACKGROUND_LED_WEIGHT),
        active=(main_active, background_active),
        fallback=fallback,
        source="merged_616_plus_36_physical_led_weighted",
    )
