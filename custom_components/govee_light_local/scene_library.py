"""Govee model scene-library support for local ptReal effects."""

from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
from typing import Any

from aiohttp import ClientError

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store

from .const import DOMAIN, SCENE_LIBRARY_HEADERS, SCENE_LIBRARY_URL

_LOGGER = logging.getLogger(__name__)
_STORE_VERSION = 1


@dataclass(slots=True)
class LocalSceneEffect:
    """One Govee app scene translated to ready-to-send ptReal frames."""

    label: str
    category: str
    scene_name: str
    scene_code: int
    frames: list[bytes]


def _display_name(value: Any, fallback: str) -> str:
    """Normalize strings/localized-name dictionaries."""
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        for key in ("en", "key"):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate:
                return candidate
        for candidate in value.values():
            if isinstance(candidate, str) and candidate:
                return candidate
    return fallback


def _xor_packet(payload: bytes) -> bytes:
    """Pad a payload to 19 bytes and append Govee XOR checksum."""
    padded = payload[:19] + bytes(max(0, 19 - len(payload)))
    checksum = 0
    for byte in padded:
        checksum ^= byte
    return padded + bytes([checksum])


def build_scene_frames(scene_code: int, scene_param_b64: str) -> list[bytes]:
    """Build the extended A3 packets plus final scene-selection packet.

    This mirrors the packet family used by current Govee clients for scene
    parameters. Frames returned here already include their XOR checksum.
    """
    try:
        payload = base64.b64decode(scene_param_b64, validate=True)
    except (ValueError, TypeError):
        return []

    # Extended scene data. A single frame is marked 0xFF; multi-frame payloads
    # receive A3 continuation headers at each 19-byte boundary.
    raw = bytearray([0xA3, 0x00, 0x01, 0x00, 0x02])
    num_extra_lines = 0
    last_line_marker = 1

    for byte in payload:
        if len(raw) % 19 == 0:
            num_extra_lines += 1
            raw.append(0xA3)
            last_line_marker = len(raw)
            raw.append(num_extra_lines)
        raw.append(byte)

    if len(raw) > 1:
        raw[last_line_marker] = 0xFF
    raw[3] = num_extra_lines + 1

    frames: list[bytes] = []
    for offset in range(0, len(raw), 19):
        frames.append(_xor_packet(bytes(raw[offset : offset + 19])))

    # Govee scene code is little endian in the 33 05 04 command.
    lo = scene_code & 0xFF
    hi = (scene_code >> 8) & 0xFF
    frames.append(_xor_packet(bytes([0x33, 0x05, 0x04, lo, hi]) + bytes(14)))
    return frames


def parse_scene_library(sku: str, body: dict[str, Any]) -> dict[str, LocalSceneEffect]:
    """Parse the raw Govee app scene-catalogue response."""
    result: dict[str, LocalSceneEffect] = {}
    data = body.get("data")
    if not isinstance(data, dict):
        return result

    categories = data.get("categories")
    if not isinstance(categories, list):
        return result

    for cat_index, category in enumerate(categories):
        if not isinstance(category, dict):
            continue
        category_name = _display_name(
            category.get("categoryName"), f"Category {cat_index + 1}"
        )
        scenes = category.get("scenes")
        if not isinstance(scenes, list):
            continue

        for scene_index, scene in enumerate(scenes):
            if not isinstance(scene, dict):
                continue
            scene_name = _display_name(
                scene.get("sceneName"), f"Scene {scene_index + 1}"
            )
            effects = scene.get("lightEffects")
            if not isinstance(effects, list):
                continue

            # Prefer the first usable effect. A model-specific specialEffect
            # overrides the generic scene parameter when present.
            chosen: LocalSceneEffect | None = None
            for effect in effects:
                if not isinstance(effect, dict):
                    continue

                raw_code = effect.get("sceneCode")
                try:
                    scene_code = int(raw_code)
                except (TypeError, ValueError):
                    continue

                scene_param = effect.get("scenceParam")
                specials = effect.get("specialEffect")
                if isinstance(specials, list):
                    for special in specials:
                        if not isinstance(special, dict):
                            continue
                        supported = special.get("supportSku")
                        if (
                            isinstance(supported, list)
                            and sku in supported
                            and isinstance(special.get("scenceParam"), str)
                        ):
                            scene_param = special["scenceParam"]
                            break

                if not isinstance(scene_param, str) or not scene_param:
                    continue

                frames = build_scene_frames(scene_code, scene_param)
                if not frames:
                    continue

                base_label = f"{category_name} - {scene_name}"
                label = base_label
                counter = 2
                while label in result:
                    label = f"{base_label} ({counter})"
                    counter += 1

                chosen = LocalSceneEffect(
                    label=label,
                    category=category_name,
                    scene_name=scene_name,
                    scene_code=scene_code,
                    frames=frames,
                )
                break

            if chosen is not None:
                result[chosen.label] = chosen

    return result


async def async_load_scene_library(
    hass: HomeAssistant, sku: str
) -> dict[str, LocalSceneEffect]:
    """Fetch the latest scene metadata, falling back to HA's local cache."""
    store: Store[dict[str, Any]] = Store(
        hass,
        _STORE_VERSION,
        f"{DOMAIN}.scene_library.{sku.lower()}",
    )
    cached = await store.async_load()

    body: dict[str, Any] | None = None
    session = async_get_clientsession(hass)
    try:
        async with session.get(
            SCENE_LIBRARY_URL,
            params={"sku": sku},
            headers=SCENE_LIBRARY_HEADERS,
            timeout=12,
        ) as response:
            response.raise_for_status()
            candidate = await response.json(content_type=None)
            if isinstance(candidate, dict):
                body = candidate
                await store.async_save(
                    {
                        "fetched_at": datetime.now(timezone.utc).isoformat(),
                        "body": candidate,
                    }
                )
    except (ClientError, TimeoutError, ValueError) as err:
        _LOGGER.debug("Unable to refresh Govee scene library for %s: %s", sku, err)

    if body is None and isinstance(cached, dict):
        cached_body = cached.get("body")
        if isinstance(cached_body, dict):
            body = cached_body

    if body is None:
        return {}

    scenes = parse_scene_library(sku, body)
    _LOGGER.info("Loaded %d local scene effects for Govee %s", len(scenes), sku)
    return scenes
