"""Diagnostics for the safe H1270 local-first integration."""

from typing import Any

from homeassistant.core import HomeAssistant

from .const import H1270_ZONE_BACKGROUND, H1270_ZONE_MAIN
from .coordinator import GoveeLocalConfigEntry
from .openapi import segment_indexes


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: GoveeLocalConfigEntry
) -> dict[str, Any]:
    coordinator = entry.runtime_data
    devices: list[dict[str, Any]] = []

    for local in coordinator.devices:
        advanced = coordinator.advanced(local)
        transitions = coordinator.passive_pt_transitions(local)

        item: dict[str, Any] = {
            "sku": local.sku,
            "ip": local.ip,
            "fingerprint": local.fingerprint,
            "current_lan_state": {
                "on": local.on,
                "brightness": local.brightness,
                "rgb": local.rgb_color,
                "color_temperature": local.temperature_color,
            },
            "local_capability_audit": {
                "master_power": "verified_local",
                "master_brightness": "verified_local",
                "master_rgb": "verified_local",
                "master_color_temperature": "verified_local",
                "main_zone_power": "verified_local_33_30",
                "background_zone_power": "verified_local_33_30",
                "zone_state_readback": "authenticated AC03/034130A5 physical Main/Halo state; EE30 also accepted",
                "independent_main_brightness_rgb_cct": "zone-scoped 33/05 mask 0x1000; native 15/02 brightness + native 15/01 Kelvin; no peer power toggle",
                "independent_background_brightness_rgb_cct": "zone-scoped 33/05 mask 0x0fff; native 15/02 brightness + native 15/01 Kelvin; no peer power toggle",
                "light_scenes": (
                    "reported_local_by_other_h1270_users_but_not_verified_here"
                ),
                "diy_scenes": "not_yet_verified_local",
                "music_modes": "not_yet_verified_local",
                "616_pixel_matrix_upload": "verified authenticated BLE-v2 A4 only; ordinary LAN A4 is not treated as success",
            },
            "last_local_status": coordinator.local_status(local),
            "passive_status_history": coordinator.status_history(local),
            "passive_pt_capture": {
                "capture_version": coordinator.passive_capture_version,
                "transition_count": len(transitions),
                "transitions": transitions,
            },
            "zones": {
                "main": {
                    "state": coordinator.zone_state(local, H1270_ZONE_MAIN),
                    "source": coordinator.zone_source(local, H1270_ZONE_MAIN),
                    "display_state": coordinator.h1270_zone_display_state(
                        local, H1270_ZONE_MAIN
                    ),
                    "display_source": coordinator.h1270_zone_display_source(
                        local, H1270_ZONE_MAIN
                    ),
                    "pending": coordinator.h1270_zone_pending_state(
                        local, H1270_ZONE_MAIN
                    ),
                    "pending_source": coordinator.h1270_zone_pending_source(
                        local, H1270_ZONE_MAIN
                    ),
                    "desired": coordinator.h1270_zone_desired_state(
                        local, H1270_ZONE_MAIN
                    ),
                    "desired_source": coordinator.h1270_zone_desired_source(
                        local, H1270_ZONE_MAIN
                    ),
                },
                "background": {
                    "state": coordinator.zone_state(
                        local, H1270_ZONE_BACKGROUND
                    ),
                    "source": coordinator.zone_source(
                        local, H1270_ZONE_BACKGROUND
                    ),
                    "display_state": coordinator.h1270_zone_display_state(
                        local, H1270_ZONE_BACKGROUND
                    ),
                    "display_source": coordinator.h1270_zone_display_source(
                        local, H1270_ZONE_BACKGROUND
                    ),
                    "pending": coordinator.h1270_zone_pending_state(
                        local, H1270_ZONE_BACKGROUND
                    ),
                    "pending_source": coordinator.h1270_zone_pending_source(
                        local, H1270_ZONE_BACKGROUND
                    ),
                    "desired": coordinator.h1270_zone_desired_state(
                        local, H1270_ZONE_BACKGROUND
                    ),
                    "desired_source": coordinator.h1270_zone_desired_source(
                        local, H1270_ZONE_BACKGROUND
                    ),
                },
            },
            "lan_capabilities": {
                "features": int(local.capabilities.features)
                if local.capabilities
                else None,
                "scenes": list(local.capabilities.scenes)
                if local.capabilities and local.capabilities.scenes
                else [],
            },
        }

        if local.sku.upper() == "H1270":
            fp = coordinator._fingerprint(local)
            section_states = [
                coordinator.h1270_background_section_visual_state(local, index)
                for index in range(12)
            ]
            background_aggregate = coordinator.h1270_background_aggregate_state(local)
            merged_aggregate = coordinator.h1270_merged_visual_state(local)
            item["h1270_ble_v2"] = {
                "hierarchical_state": {
                    "weights": {
                        "main": 616,
                        "background": 36,
                        "section_each": 3,
                        "total": 652,
                    },
                    "zone_power_known": sorted(
                        coordinator._h1270_zone_state_known.get(fp, set())
                    ),
                    "zone_power_desired": {
                        "main": coordinator.h1270_zone_desired_state(
                            local, H1270_ZONE_MAIN
                        ),
                        "background": coordinator.h1270_zone_desired_state(
                            local, H1270_ZONE_BACKGROUND
                        ),
                    },
                    "zone_power_pending": {
                        "main": coordinator.h1270_zone_pending_state(
                            local, H1270_ZONE_MAIN
                        ),
                        "background": coordinator.h1270_zone_pending_state(
                            local, H1270_ZONE_BACKGROUND
                        ),
                    },
                    "section_visual_known": fp in coordinator._h1270_physical_visual_known,
                    "main": coordinator.h1270_zone_visual_state(
                        local, H1270_ZONE_MAIN
                    ),
                    "sections": [
                        {"index": index, **state}
                        for index, state in enumerate(section_states)
                    ],
                    "background_aggregate": background_aggregate,
                    "merged_aggregate": merged_aggregate,
                    "physical_state_last_result": coordinator._h1270_physical_state_results.get(fp),
                },
                "ble_address": coordinator.h1270_ble_address(local),
                "probe_is_read_only": False,
                "captured_safe_read_queries": [
                    "aa00", "aa23ff", "aa11", "aa12", "aa0501"
                ],
                "advanced_ble_writes_enabled": True,
                "transport_policy": {
                    "standard_light_controls": "native Govee LAN",
                    "zone_power": "LAN 33/30 -> BLE-v2 fallback",
                    "segmented_rgb": "LAN ptReal -> BLE-v2 fallback",
                    "a4_matrix": "authenticated BLE-v2 only; LAN A4 physically observed silently ignored",
                    "razer_live": "LAN only; B1/B0 diagnostic, 11 Background slots verified, B2 enable status decoded",
                    "screen_sync": "udpraw -> native 33/05 Main average + 12 Background segments",
                },
                "razer_live": coordinator.h1270_razer_state(local),
                "render_mode": coordinator.h1270_render_mode_info(local),
                "render_mode_mapping": {
                    "15/01": "static_color_observed",
                    "04": "scene_family_matrix_scene_observed",
                    "0a": "diy_observed",
                    "other": "unknown_not_guessed",
                },
                "last_probe": coordinator.h1270_ble_probe_result(local),
                "captured_matrix_replay": coordinator._h1270_matrix_replay_results.get(
                    coordinator._fingerprint(local)
                ),
                "matrix_geometry": {
                    "logical_width": 28,
                    "logical_height": 28,
                    "main_pixels": 616,
                    "masked_coordinates": 168,
                    "halo_source_pixels": 76,
                    "halo_mapping": "outermost active A4 perimeter 1:1",
                    "both_zone_routing": "outer 76 drive Main edge plus matching halo",
                    "compositor": "AUX non-black replaces PRIMARY; black AUX passes PRIMARY through",
                    "primary_metadata": {
                        "brightness": "byte2 confirmed 0..100",
                        "other_bytes": "preserved unresolved",
                    },
                    "aux_metadata": {
                        "effect": "byte0 decoded 0..13",
                        "speed": "byte1: 0 static, 1..99 increasing, 100 special no-visible",
                        "brightness": "byte2 confirmed 0..100",
                        "cycle_ms": "bytes4..7 little-endian; 250..10000 exposed",
                        "byte3": "unresolved/conditional",
                        "byte8": "unresolved/conditional",
                    },
                },
                "physical_segment_model": {
                    "background_sections": 12,
                    "background_bit_order": "bit11 top; bit0 upper-right; then clockwise",
                    "background_mask_hex": "0fff",
                    "main_mask_hex": "1000",
                    "whole_fixture_mask_hex": "1fff",
                    "a4_render_resource_scope": "shared_across_enabled_zones",
                    "basis": "physical H1270 tests v8.5-v9.0",
                },
                "production_results": {
                    key: value
                    for key, value in coordinator._h1270_production_results.items()
                    if key.startswith(coordinator._fingerprint(local) + ":")
                },
                "solar_effect": coordinator.h1270_solar_state(local),
                "effect_catalog": {
                    "count": len(coordinator.h1270_effect_list()),
                    "categories": list(
                        coordinator.h1270_effect_categories()
                    ),
                    "active_main": (
                        coordinator.h1270_active_effect(
                            local, "main"
                        )
                    ),
                    "active_background": (
                        coordinator.h1270_active_effect(
                            local, "background"
                        )
                    ),
                },
                "background_segment_map": coordinator._h1270_background_map_results.get(
                    coordinator._fingerprint(local)
                ),
                "generated_matrix_tests": {
                    key: value
                    for key, value in coordinator._h1270_generated_matrix_results.items()
                    if key.startswith(coordinator._fingerprint(local) + ":")
                },
                "segment_tests": {
                    key: value
                    for key, value in coordinator._h1270_segment_test_results.items()
                    if key.startswith(coordinator._fingerprint(local) + ":")
                },
                "segment_chases": {
                    key: value
                    for key, value in coordinator._h1270_chase_results.items()
                    if key.startswith(coordinator._fingerprint(local) + ":")
                },
            }

        if advanced:
            item["openapi"] = {
                "device_id": advanced.device_id,
                "name": advanced.name,
                "capability_instances": [
                    {
                        "type": cap.get("type"),
                        "instance": cap.get("instance"),
                        "parameters": cap.get("parameters"),
                    }
                    for cap in advanced.capabilities
                ],
                "state": advanced.state,
                "effects": list(advanced.effects),
                "segments": segment_indexes(advanced),
            }

        devices.append(item)

    return {
        "advanced_api_configured": coordinator.advanced_enabled,
        "safe_local_first_build": True,
        "experimental_device_writes_enabled": True,
        "ble_v2_effect_writes_enabled": True,
        "passive_capture_version": coordinator.passive_capture_version,
        "devices": devices,
    }
