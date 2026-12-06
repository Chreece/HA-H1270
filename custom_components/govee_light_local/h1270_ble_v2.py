"""Authenticated BLE-v2 support for the Govee H1270.

The transport is recovered from real H1270 captures and physical tests.  It now
backs verified production A4 matrix uploads in addition to the retained protocol
diagnostics.  Session IVs, counters and device keys are always derived at runtime;
no captured session material is hard-coded.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime, timezone
import logging
import os
from typing import Any

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak_retry_connector import establish_connection
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from homeassistant.components import bluetooth
from homeassistant.core import HomeAssistant

from .h1270_matrix_capture import (
    CAPTURED_MATRIX_A4_FRAMES,
    CAPTURED_MATRIX_ACTIVATE,
    CAPTURED_MATRIX_SCENE_NAME,
)

from .h1270_matrix_builder import (
    CAPTURED_ANIMATION_ACTIVATE,
    CAPTURED_STATIC_ACTIVATE,
    GENERATED_ANIMATION_A4_FRAMES,
    GENERATED_STATIC_ORIENTATION_A4_FRAMES,
    GENERATED_PRIMARY_ONLY_ORIENTATION_A4_FRAMES,
    GENERATED_AUX_ONLY_ORIENTATION_A4_FRAMES,
    GENERATED_MASKED_CORNERS_RED_A4_FRAMES,
    GENERATED_EDGE_WHEEL_A4_FRAMES,
    GENERATED_BLACK_PNG,
    V88_PRIMARY_RED_AUX_BLACK_A4_FRAMES,
    V88_PRIMARY_BLACK_AUX_GREEN_A4_FRAMES,
    V89_PRIMARY_RED_AUX_GREEN_MARKERS_A4_FRAMES,
    build_a4_frames,
    build_animation_payload,
    build_static_payload,
)

from .const import (
    H1270_BLE_NOTIFY_UUID,
    H1270_BLE_PROBE_TIMEOUT,
    H1270_BLE_WRITE_UUID,
    H1270_SKU,
)

_LOGGER = logging.getLogger(__name__)

_KEY_HANDSHAKE = bytes.fromhex("fc03783c7c42cb83e202a1643648aff6")
_KEY_DEVICE = bytes.fromhex("ae028b630bae6ecc4bff1b249e22f955")
_TAG_LEN = 12

# H1270 capture facts:
# - 33 05 15 01 uses RGB at bytes 4..6.
# - bytes 12..13 are a little-endian segment mask.
# - the real H1270 app emitted mask 0x0020, 0x1021 and 0x1FFF.
#   0x1FFF means bits 0..12 are all valid => exactly 13 addressable sections.
# Physical segmented-RGB model established by the H1270 tests:
#   bits 0..11 -> twelve independently addressable Background-strip sections
#   bit 12     -> the complete Main panel
#
# Evidence:
# - with Main OFF, Background bits 0 and 1 were visible while bit 12 was not;
# - with Background OFF, testing bits 0/5/12 produced the visible whole-Main
#   response only when bit 12 was reached;
# - this also explains captured masks 0x0020, 0x1021 and 0x1FFF.
H1270_BACKGROUND_SEGMENT_COUNT = 12
H1270_BACKGROUND_ALL_SEGMENTS_MASK = 0x0FFF
H1270_MAIN_SEGMENT_MASK = 0x1000
H1270_ALL_SEGMENTS_MASK = 0x1FFF

H1270_BACKGROUND_SEGMENT_MAP_COLORS: tuple[tuple[str, tuple[int, int, int]], ...] = (
    ("red", (255, 0, 0)),
    ("orange", (255, 96, 0)),
    ("yellow", (255, 220, 0)),
    ("lime", (160, 255, 0)),
    ("green", (0, 255, 0)),
    ("teal", (0, 255, 128)),
    ("cyan", (0, 255, 255)),
    ("sky", (0, 128, 255)),
    ("blue", (0, 0, 255)),
    ("violet", (112, 0, 255)),
    ("magenta", (255, 0, 255)),
    ("pink", (255, 0, 112)),
)



class H1270BleV2Error(Exception):
    """H1270 BLE-v2 protocol error."""


def _gcm_seal(key: bytes, iv: bytes, aad: bytes, plaintext: bytes) -> bytes:
    encryptor = Cipher(algorithms.AES(key), modes.GCM(iv)).encryptor()
    encryptor.authenticate_additional_data(aad)
    ciphertext = encryptor.update(plaintext) + encryptor.finalize()
    return ciphertext + encryptor.tag[:_TAG_LEN]


def _gcm_open(key: bytes, iv: bytes, aad: bytes, blob: bytes) -> bytes:
    if len(blob) < _TAG_LEN:
        raise H1270BleV2Error("encrypted BLE-v2 blob is shorter than its tag")
    ciphertext, tag = blob[:-_TAG_LEN], blob[-_TAG_LEN:]
    decryptor = Cipher(
        algorithms.AES(key),
        modes.GCM(iv, tag, min_tag_length=_TAG_LEN),
    ).decryptor()
    decryptor.authenticate_additional_data(aad)
    return decryptor.update(ciphertext) + decryptor.finalize()


def _derive_device_key(dev_info: bytes) -> bytes:
    if len(dev_info) != 11:
        raise H1270BleV2Error(
            f"expected 11-byte H1270 device info, got {len(dev_info)}"
        )
    block = dev_info + bytes(5)
    encryptor = Cipher(algorithms.AES(_KEY_DEVICE), modes.ECB()).encryptor()
    return encryptor.update(block) + encryptor.finalize()


def build_handshake(
    *, tx_iv_key: bytes | None = None, iv: bytes | None = None
) -> tuple[bytes, bytes]:
    """Build the 36-byte E7/11/01 handshake frame."""
    tx_iv_key = tx_iv_key or os.urandom(8)
    iv = iv or os.urandom(12)
    if len(tx_iv_key) != 8 or len(iv) != 12:
        raise ValueError("invalid BLE-v2 IV material")
    header = bytes((0xE7, 0x11, 0x01)) + iv + bytes((_TAG_LEN,))
    return header + _gcm_seal(_KEY_HANDSHAKE, iv, header, tx_iv_key), tx_iv_key


@dataclass(slots=True)
class HandshakeResponse:
    rx_iv_key: bytes
    dev_info: bytes
    sku: str
    mac: str


def parse_handshake_response(frame: bytes) -> HandshakeResponse:
    """Authenticate and decode the H1270 E7/11 handshake response."""
    if len(frame) < 3 or frame[:2] != b"\xe7\x11":
        raise H1270BleV2Error("not an E7/11 handshake response")
    if frame[2] != 0:
        raise H1270BleV2Error(f"handshake rejected with status 0x{frame[2]:02x}")
    if len(frame) != 46:
        raise H1270BleV2Error(
            f"expected 46-byte handshake response, got {len(frame)}"
        )
    header = frame[:15]
    blob = _gcm_open(_KEY_HANDSHAKE, frame[3:15], header, frame[15:])
    if len(blob) != 19:
        raise H1270BleV2Error(
            f"expected 19-byte handshake plaintext, got {len(blob)}"
        )
    rx_iv_key = blob[:8]
    dev_info = blob[8:]
    sku = dev_info[:5].decode("ascii", errors="replace")
    mac = ":".join(f"{byte:02X}" for byte in reversed(dev_info[5:11]))
    return HandshakeResponse(rx_iv_key, dev_info, sku, mac)


@dataclass(slots=True)
class H1270BleV2Session:
    tx_iv_key: bytes
    rx_iv_key: bytes
    device_key: bytes
    tx_counter: int = 1

    @classmethod
    def from_handshake(
        cls, tx_iv_key: bytes, response: HandshakeResponse
    ) -> "H1270BleV2Session":
        return cls(
            tx_iv_key=tx_iv_key,
            rx_iv_key=response.rx_iv_key,
            device_key=_derive_device_key(response.dev_info),
        )

    def seal(self, plaintext: bytes) -> bytes:
        """Encrypt one Govee plaintext frame with the next TX counter."""
        counter = self.tx_counter
        ctr = counter.to_bytes(4, "big")
        out = ctr + _gcm_seal(
            self.device_key,
            self.tx_iv_key + ctr,
            ctr,
            plaintext,
        )
        self.tx_counter += 1
        return out

    def open(self, frame: bytes) -> tuple[int, bytes]:
        """Authenticate one lamp->host frame; RX counter is carried on wire."""
        if len(frame) < 4 + _TAG_LEN:
            raise H1270BleV2Error("encrypted BLE-v2 frame is too short")
        ctr = frame[:4]
        counter = int.from_bytes(ctr, "big")
        plaintext = _gcm_open(
            self.device_key,
            self.rx_iv_key + ctr,
            ctr,
            frame[4:],
        )
        return counter, plaintext


def xor_frame(prefix: bytes, size: int = 20) -> bytes:
    """Pad a Govee command and append the XOR checksum."""
    if len(prefix) >= size:
        raise ValueError("Govee frame prefix is too long")
    body = bytearray(prefix)
    body.extend(bytes(size - 1 - len(body)))
    checksum = 0
    for byte in body:
        checksum ^= byte
    body.append(checksum)
    return bytes(body)


def h1270_zone_frame(zone: int, enabled: bool) -> bytes:
    """Build the H1270 33/30 independent zone-power frame."""
    return xor_frame(bytes((0x33, 0x30, zone & 0xFF, 1 if enabled else 0)))


def h1270_global_brightness_frame(percent: int) -> bytes:
    """Build the captured 33/04 global brightness frame."""
    percent = max(0, min(100, int(percent)))
    return xor_frame(bytes((0x33, 0x04, percent)))


def h1270_segment_brightness_frame(percent: int, segment_mask: int) -> bytes:
    """Build the segmented 33/05/15/02 relative-brightness frame.

    This command family is the brightness companion to the proven 15/01
    segmented colour frame: byte 4 is 0..100 and the little-endian segment
    mask starts at byte 5. It never uses the fixture-wide 33/04 brightness.
    """
    if not 0 <= segment_mask <= H1270_ALL_SEGMENTS_MASK:
        raise ValueError("H1270 segment mask is outside the proven 13-bit range")
    percent = max(0, min(100, int(percent)))
    prefix = bytes((0x33, 0x05, 0x15, 0x02, percent)) + segment_mask.to_bytes(2, "little")
    return xor_frame(prefix)


def h1270_segment_color_frame(
    red: int, green: int, blue: int, segment_mask: int
) -> bytes:
    """Build the captured H1270 33/05/15/01 segmented RGB frame.

    The mask is little-endian at plaintext bytes 12..13.  Only the 13 bits
    proven present by the H1270 capture are accepted.
    """
    if not 0 <= segment_mask <= H1270_ALL_SEGMENTS_MASK:
        raise ValueError("H1270 segment mask is outside the proven 13-bit range")
    for value in (red, green, blue):
        if not 0 <= value <= 255:
            raise ValueError("RGB channel is outside 0..255")
    prefix = (
        bytes((0x33, 0x05, 0x15, 0x01, red, green, blue))
        + bytes(5)
        + segment_mask.to_bytes(2, "little")
    )
    return xor_frame(prefix)


# Native H1270 CCT companion values established by the 2026-09-08 Govee Home
# sweep. Eleven independently captured points across 2800..6500 K, plus the
# earlier 2700 K anchor, match the CIE 1931 2-degree blackbody RGB table
# exactly. Production therefore uses that discrete 100 K table instead of
# interpolating between sparse guessed anchors.
#
# Govee Home's section CCT slider emitted 100 K Kelvin steps in this capture.
# Home Assistant requests are normalized to the nearest 100 K before they are
# sent so both the Kelvin field and companion bytes correspond to a captured-
# matched table point. This is an explicit integration policy, not a claim that
# the firmware cannot accept finer Kelvin values.
_H1270_CCT_RGB_CIE1931_2DEG: dict[int, tuple[int, int, int]] = {
    2700: (255, 174, 84),
    2800: (255, 178, 91),
    2900: (255, 182, 98),
    3000: (255, 185, 105),
    3100: (255, 189, 111),
    3200: (255, 192, 118),
    3300: (255, 195, 124),
    3400: (255, 198, 130),
    3500: (255, 201, 135),
    3600: (255, 203, 141),
    3700: (255, 206, 146),
    3800: (255, 208, 151),
    3900: (255, 211, 156),
    4000: (255, 213, 161),
    4100: (255, 215, 166),
    4200: (255, 217, 171),
    4300: (255, 219, 175),
    4400: (255, 221, 180),
    4500: (255, 223, 184),
    4600: (255, 225, 188),
    4700: (255, 226, 192),
    4800: (255, 228, 196),
    4900: (255, 229, 200),
    5000: (255, 231, 204),
    5100: (255, 232, 208),
    5200: (255, 234, 211),
    5300: (255, 235, 215),
    5400: (255, 237, 218),
    5500: (255, 238, 222),
    5600: (255, 239, 225),
    5700: (255, 240, 228),
    5800: (255, 241, 231),
    5900: (255, 243, 234),
    6000: (255, 244, 237),
    6100: (255, 245, 240),
    6200: (255, 246, 243),
    6300: (255, 247, 245),
    6400: (255, 248, 248),
    6500: (255, 249, 251),
}


def h1270_normalize_color_temperature_kelvin(kelvin: int) -> int:
    """Return the nearest Govee-Home-observed 100 K CCT step."""
    value = max(2700, min(6500, int(kelvin)))
    # Explicit half-up rounding avoids Python banker's rounding at x50.
    normalized = ((value + 50) // 100) * 100
    return max(2700, min(6500, normalized))


def h1270_cct_companion_rgb(kelvin: int) -> tuple[int, int, int]:
    """Return the capture-matched CIE 1931 2-degree companion RGB."""
    return _H1270_CCT_RGB_CIE1931_2DEG[
        h1270_normalize_color_temperature_kelvin(kelvin)
    ]


def h1270_segment_color_temperature_frame(
    kelvin: int, segment_mask: int
) -> bytes:
    """Build the captured native 33/05/15/01 H1270 Kelvin frame.

    Govee Home uses FF FF FF in bytes 4..6, a big-endian Kelvin value in
    bytes 7..8, an RGB companion in bytes 9..11, and the same little-endian
    13-bit target mask used by segmented RGB.
    """
    if not 0 <= segment_mask <= H1270_ALL_SEGMENTS_MASK:
        raise ValueError("H1270 segment mask is outside the proven 13-bit range")
    kelvin = h1270_normalize_color_temperature_kelvin(kelvin)
    companion = h1270_cct_companion_rgb(kelvin)
    prefix = (
        bytes((0x33, 0x05, 0x15, 0x01, 0xFF, 0xFF, 0xFF))
        + kelvin.to_bytes(2, "big")
        + bytes(companion)
        + segment_mask.to_bytes(2, "little")
    )
    return xor_frame(prefix)


# Exact authenticated state query observed from Govee Home. The corresponding
# AC response is a 17-frame sequence: pages 00..0F followed by FF.
H1270_AC03_PHYSICAL_STATE_QUERY = xor_frame(
    bytes((0xAC, 0x03, 0x03, 0x41, 0x30, 0xA5))
)
H1270_AC03_PHYSICAL_STATE_PAGE_COUNT = 17


def _h1270_ac03_a5_banks(payload: bytes) -> tuple[tuple[tuple[int, int, int, int], ...], ...]:
    """Extract complete A5/11 part-1..4 banks as sixteen [level,R,G,B] tuples."""
    records: list[tuple[int, int, tuple[tuple[int, int, int, int], ...]]] = []
    for offset in range(0, max(0, len(payload) - 18)):
        if payload[offset : offset + 2] != b"\xa5\x11":
            continue
        part = payload[offset + 2]
        if part not in (1, 2, 3, 4):
            continue
        block = payload[offset + 3 : offset + 19]
        if len(block) != 16:
            continue
        tuples = tuple(
            tuple(int(value) for value in block[index : index + 4])
            for index in range(0, 16, 4)
        )
        records.append((offset, part, tuples))

    banks: list[tuple[tuple[int, int, int, int], ...]] = []
    for index in range(len(records) - 3):
        group = records[index : index + 4]
        if [row[1] for row in group] != [1, 2, 3, 4]:
            continue
        if any(group[pos + 1][0] - group[pos][0] != 19 for pos in range(3)):
            continue
        banks.append(tuple(item for row in group for item in row[2]))
    return tuple(banks)


def parse_h1270_ac03_physical_state_pages(
    frames: tuple[bytes, ...] | list[bytes],
) -> dict[str, Any]:
    """Validate and decode the captured AC03 physical H1270 state response.

    Power is accepted only when every 20-byte page has a valid XOR checksum,
    page ordering is exactly 00..0F,FF, and all duplicated 30/02 Main/Halo TLVs
    agree.  The two repeated A5/11 banks are also compared before their
    [level,R,G,B] tuples are exposed as physical section appearance.
    """
    pages = tuple(bytes(frame) for frame in frames)
    if len(pages) != H1270_AC03_PHYSICAL_STATE_PAGE_COUNT:
        raise H1270BleV2Error(
            f"expected {H1270_AC03_PHYSICAL_STATE_PAGE_COUNT} AC03 pages, got {len(pages)}"
        )
    expected_order = tuple(range(16)) + (0xFF,)
    actual_order: list[int] = []
    for index, frame in enumerate(pages):
        if len(frame) != 20 or frame[0] != 0xAC:
            raise H1270BleV2Error(f"invalid AC03 frame at index {index}")
        if not xor_checksum_valid(frame):
            raise H1270BleV2Error(f"AC03 checksum failed at page {frame[1]:02x}")
        actual_order.append(frame[1])
    if tuple(actual_order) != expected_order:
        raise H1270BleV2Error(
            "AC03 page order mismatch: " + ",".join(f"{page:02x}" for page in actual_order)
        )
    if pages[0][2] != H1270_AC03_PHYSICAL_STATE_PAGE_COUNT:
        raise H1270BleV2Error(
            f"AC03 advertised {pages[0][2]} pages instead of "
            f"{H1270_AC03_PHYSICAL_STATE_PAGE_COUNT}"
        )

    payload = b"".join(frame[2:-1] for frame in pages)
    power_states: list[tuple[bool, bool]] = []
    for offset in range(0, max(0, len(payload) - 3)):
        if payload[offset : offset + 2] != b"\x30\x02":
            continue
        main_raw, background_raw = payload[offset + 2 : offset + 4]
        if main_raw not in (0, 1) or background_raw not in (0, 1):
            continue
        power_states.append((bool(main_raw), bool(background_raw)))
    if len(power_states) < 2:
        raise H1270BleV2Error("AC03 did not contain duplicated 30/02 zone-state TLVs")
    if len(set(power_states)) != 1:
        raise H1270BleV2Error("AC03 duplicated 30/02 zone-state TLVs disagree")
    main_on, background_on = power_states[0]

    result: dict[str, Any] = {
        "success": True,
        "main_on": main_on,
        "background_on": background_on,
        "power_tlv_count": len(power_states),
        "page_count": len(pages),
        "page_order": actual_order,
        "payload_hex": payload.hex(),
        "section_visuals_available": False,
    }

    banks = _h1270_ac03_a5_banks(payload)
    result["a5_bank_count"] = len(banks)
    if len(banks) < 2:
        return result
    if any(bank != banks[0] for bank in banks[1:]):
        result["a5_bank_agreement"] = False
        return result
    result["a5_bank_agreement"] = True
    bank = banks[0]
    if len(bank) != 16:
        return result
    # Differential captures mapped bits 0..11 to A5 slots 0..11 and Main to
    # duplicated slots 12/13. Reject nonsensical levels instead of seeding HA.
    if any(entry[0] > 100 for entry in bank[:14]):
        return result
    section_visuals = tuple(
        {"brightness": entry[0], "rgb": tuple(entry[1:4])}
        for entry in bank[:H1270_BACKGROUND_SEGMENT_COUNT]
    )
    main_a, main_b = bank[12], bank[13]
    main_visual: dict[str, Any] | None = None
    if main_a == main_b:
        main_visual = {"brightness": main_a[0], "rgb": tuple(main_a[1:4])}
    result.update(
        {
            "section_visuals_available": True,
            "section_visuals": section_visuals,
            "main_visual": main_visual,
            "unused_a5_slots": bank[14:16],
        }
    )
    return result


@dataclass(frozen=True, slots=True)
class H1270ReadQuery:
    """One read-only plaintext query observed in the real H1270 app capture."""

    name: str
    frame: bytes
    response_prefix: bytes


# These exact query families were sent by Govee Home in the user's decrypted
# H1270 capture.  They are intentionally the only active BLE-v2 application
# frames in this module.  No inferred AA30/scene/music/matrix frame is sent.
H1270_CAPTURED_SAFE_READ_QUERIES: tuple[H1270ReadQuery, ...] = (
    H1270ReadQuery("aa00", xor_frame(bytes((0xAA, 0x00))), b"\xaa\x00"),
    H1270ReadQuery(
        "aa23ff", xor_frame(bytes((0xAA, 0x23, 0xFF))), b"\xaa\x23\xff"
    ),
    H1270ReadQuery("aa11", xor_frame(bytes((0xAA, 0x11))), b"\xaa\x11"),
    H1270ReadQuery("aa12", xor_frame(bytes((0xAA, 0x12))), b"\xaa\x12"),
    H1270ReadQuery(
        "aa0501", xor_frame(bytes((0xAA, 0x05, 0x01))), b"\xaa\x05"
    ),
)


def aa00_query() -> bytes:
    """Backward-compatible accessor for the captured-safe AA00 query."""
    return H1270_CAPTURED_SAFE_READ_QUERIES[0].frame


def xor_checksum_valid(frame: bytes) -> bool:
    """Return True when a 20-byte Govee plaintext has a valid XOR checksum."""
    if len(frame) != 20:
        return False
    checksum = 0
    for byte in frame[:-1]:
        checksum ^= byte
    return checksum == frame[-1]


def classify_plaintext(frame: bytes) -> str:
    """Classify only frame families relevant to this read-only probe."""
    if frame.startswith(b"\xee\x30"):
        return "ee30_zone_state"
    if frame.startswith(b"\xaa\x23\xff"):
        return "aa23ff"
    if frame.startswith(b"\xaa\x11"):
        return "aa11"
    if frame.startswith(b"\xaa\x12"):
        return "aa12"
    if frame.startswith(b"\xaa\x05"):
        return "aa05"
    if frame.startswith(b"\xaa\x00"):
        return "aa00"
    return "other"


def parse_ee30_zone_report(frame: bytes) -> dict[str, Any] | None:
    """Decode the EE30 zone report format established by the app capture.

    The user's controlled Main/Background ON/OFF sequence showed byte 4 tracking
    Main and byte 5 tracking Background, while byte 3 tracked whether either
    zone was on.  We only expose the parse when the fixed header/checksum fit.
    """
    if len(frame) != 20 or frame[:2] != b"\xee\x30":
        return None
    if not xor_checksum_valid(frame):
        return None
    return {
        "report_status": frame[2],
        "fixture_on": bool(frame[3]),
        "main_on": bool(frame[4]),
        "background_on": bool(frame[5]),
        "raw_hex": frame.hex(),
    }


def parse_aa05_render_status(frame: bytes) -> dict[str, Any] | None:
    """Parse only H1270 AA05 render states established by controlled testing.

    Observed on this real H1270, in this exact test order:
      * static colour  -> AA 05 15 01 ...
      * matrix scene   -> AA 05 04 FC 53 ...
      * DIY            -> AA 05 0A FE ...

    We intentionally do not invent an untested "normal effect" state.  Mode
    byte 0x04 is exposed as the generic `scene` family, with the tested
    matrix-scene sample retained as metadata. Unknown AA05 modes remain
    `unknown` instead of being guessed.
    """
    if len(frame) != 20 or frame[:2] != b"\xaa\x05":
        return None
    valid = xor_checksum_valid(frame)
    mode = frame[2]
    subtype = frame[3]
    parameter_bytes = frame[3:-1]

    render_mode = "unknown"
    observed_as: str | None = None

    if mode == 0x15 and subtype == 0x01:
        render_mode = "static_color"
        observed_as = "static_colour"
    elif mode == 0x04:
        render_mode = "scene"
        observed_as = "matrix_scene"
    elif mode == 0x0A:
        render_mode = "diy"
        observed_as = "diy"

    return {
        "render_mode": render_mode,
        "mode_code": mode,
        "mode_code_hex": f"{mode:02x}",
        "subtype": subtype,
        "subtype_hex": f"{subtype:02x}",
        "parameter_hex": parameter_bytes.hex(),
        "xor_checksum_valid": valid,
        "observed_as": observed_as,
        "raw_hex": frame.hex(),
        "mapping_basis": "controlled_h1270_user_test",
    }


def ble_address_from_fingerprint(fingerprint: str) -> str | None:
    """Extract the H1270's six-byte BLE MAC from its eight-byte Govee ID."""
    parts = fingerprint.upper().split(":")
    if len(parts) < 6 or any(len(part) != 2 for part in parts):
        return None
    return ":".join(parts[-6:])


class H1270BleV2Probe:
    """One-shot authenticated, read-only H1270 BLE-v2 query suite."""

    def __init__(self, hass: HomeAssistant) -> None:
        self._hass = hass

    async def _try_acquire_mtu(self, client: BleakClient) -> None:
        """Ask BlueZ/Bleak for the negotiated MTU before large A4 writes.

        Bleak may initially expose the default ATT MTU (23) even though BlueZ
        can negotiate 512.  H1270 A4 needs a 509-byte write-without-response.
        The backend hook is private, so failure is intentionally non-fatal; the
        normal characteristic size validation below remains authoritative.
        """
        backend = getattr(client, "_backend", None)
        acquire = getattr(backend, "_acquire_mtu", None)
        if not callable(acquire):
            return
        with suppress(Exception):
            await acquire()

    async def async_probe(self, address: str) -> dict[str, Any]:
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": "authenticated_read_only_captured_query_suite",
            "success": False,
            "handshake_authenticated": False,
            "aa00_roundtrip_authenticated": False,
            "read_suite_complete": False,
            "captured_safe_queries": [
                query.name for query in H1270_CAPTURED_SAFE_READ_QUERIES
            ],
            "read_queries": {},
            "authenticated_rx_frames": [],
            "zone_reports": [],
        }

        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 BLE-v2 probe disconnected from %s", address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        def record_rx(counter: int, plaintext: bytes) -> None:
            kind = classify_plaintext(plaintext)
            row: dict[str, Any] = {
                "counter": counter,
                "kind": kind,
                "plaintext_hex": plaintext.hex(),
                "length": len(plaintext),
                "xor_checksum_valid": xor_checksum_valid(plaintext),
            }
            result["authenticated_rx_frames"].append(row)
            zone_report = parse_ee30_zone_report(plaintext)
            if zone_report is not None:
                zone_report["rx_counter"] = counter
                result["zone_reports"].append(zone_report)
            _LOGGER.info(
                "H1270 BLE-v2 authenticated RX counter=%d kind=%s "
                "xor_valid=%s plaintext=%s",
                counter,
                kind,
                row["xor_checksum_valid"],
                row["plaintext_hex"],
            )

        async def wait_for_response(
            session: H1270BleV2Session, expected_prefix: bytes, timeout: float = 3.0
        ) -> tuple[int, bytes]:
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {expected_prefix.hex()}"
                    )
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                record_rx(counter, plaintext)
                if plaintext.startswith(expected_prefix):
                    return counter, plaintext

        client: BleakClient | None = None
        try:
            # A4 uploads can legitimately include several 509-byte encrypted
            # writes. Give connection retries + upload/ACK enough room.
            async with asyncio.timeout(max(H1270_BLE_PROBE_TIMEOUT, 35.0)):
                result["stage"] = "connect"
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} BLE-v2 read probe",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)

                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )

                max_write = write_characteristic.max_write_without_response_size
                result["max_write_without_response_size"] = max_write
                if max_write < 36:
                    raise H1270BleV2Error(
                        f"negotiated BLE write size {max_write} is below the "
                        "36 bytes required by H1270 BLE-v2"
                    )

                await client.start_notify(notify_characteristic, notification_callback)

                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                result["stage"] = "handshake_wait"
                try:
                    response_raw = await asyncio.wait_for(
                        handshake_future, timeout=5.0
                    )
                except TimeoutError as err:
                    raise TimeoutError(
                        "no authenticated E7/11 handshake response within 5.0s"
                    ) from err
                result["stage"] = "handshake_parse"
                response = parse_handshake_response(response_raw)
                result.update(
                    {
                        "handshake_authenticated": True,
                        "reported_sku": response.sku,
                        "reported_mac": response.mac,
                    }
                )

                if response.sku.upper() != H1270_SKU:
                    raise H1270BleV2Error(
                        f"BLE peer reported SKU {response.sku!r}, expected H1270"
                    )
                if response.mac.upper() != address.upper():
                    raise H1270BleV2Error(
                        "BLE handshake MAC does not match discovered address"
                    )

                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                for query in H1270_CAPTURED_SAFE_READ_QUERIES:
                    q_result: dict[str, Any] = {
                        "query_hex": query.frame.hex(),
                        "expected_response_prefix_hex": query.response_prefix.hex(),
                        "authenticated": False,
                    }
                    result["read_queries"][query.name] = q_result
                    _LOGGER.info(
                        "H1270 BLE-v2 read-only TX query=%s plaintext=%s",
                        query.name,
                        query.frame.hex(),
                    )
                    encrypted = session.seal(query.frame)
                    await client.write_gatt_char(
                        write_characteristic, encrypted, response=False
                    )
                    try:
                        counter, plaintext = await wait_for_response(
                            session, query.response_prefix
                        )
                    except TimeoutError as err:
                        q_result["error"] = str(err)
                        _LOGGER.warning(
                            "H1270 BLE-v2 read query %s timed out: %s",
                            query.name,
                            err,
                        )
                        continue

                    q_result.update(
                        {
                            "authenticated": True,
                            "rx_counter": counter,
                            "reply_hex": plaintext.hex(),
                            "xor_checksum_valid": xor_checksum_valid(plaintext),
                        }
                    )
                    if query.name == "aa00":
                        result["aa00_roundtrip_authenticated"] = True
                        result["rx_counter"] = counter
                        result["aa00_reply_hex"] = plaintext.hex()

                # Briefly drain any authenticated unsolicited report emitted after
                # the captured-safe reads. This sends nothing and is useful if the
                # firmware emits EE30 zone state asynchronously.
                quiet_deadline = asyncio.get_running_loop().time() + 0.75
                while True:
                    remaining = quiet_deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        break
                    try:
                        wire = await asyncio.wait_for(data_queue.get(), remaining)
                    except TimeoutError:
                        break
                    counter, plaintext = session.open(wire)
                    record_rx(counter, plaintext)

                result["read_suite_complete"] = all(
                    query_result.get("authenticated") is True
                    for query_result in result["read_queries"].values()
                )
                # Preserve v8 success semantics: AA00 + authenticated handshake is
                # enough to prove the safe transport even if an extra diagnostic
                # query is unsupported on a later firmware.
                result["success"] = bool(
                    result["handshake_authenticated"]
                    and result["aa00_roundtrip_authenticated"]
                )

        except Exception as err:  # diagnostics should retain exact stage/error
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 BLE-v2 read-only probe failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_read_physical_state(self, address: str) -> dict[str, Any]:
        """Read physical Main/Halo power and retained A5 section appearance.

        This sends only the exact authenticated AC03/034130A5 query captured
        from Govee Home. It never changes lighting state.
        """
        result: dict[str, Any] = {
            "started_at": datetime.now(timezone.utc).isoformat(),
            "ble_address": address,
            "operation": "authenticated_ac03_physical_state",
            "query_hex": H1270_AC03_PHYSICAL_STATE_QUERY.hex(),
            "success": False,
            "handshake_authenticated": False,
            "pages": [],
            "zone_reports": [],
        }
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            result["finished_at"] = datetime.now(timezone.utc).isoformat()
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 AC03 state read disconnected from %s", address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                result["stage"] = "connect"
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} physical state read",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )
                if write_characteristic.max_write_without_response_size < 36:
                    raise H1270BleV2Error(
                        "negotiated BLE write size is below the 36 bytes required "
                        "by H1270 BLE-v2"
                    )
                await client.start_notify(notify_characteristic, notification_callback)

                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                result["stage"] = "handshake_wait"
                try:
                    response_raw = await asyncio.wait_for(
                        handshake_future, timeout=5.0
                    )
                except TimeoutError as err:
                    raise TimeoutError(
                        "no authenticated E7/11 handshake response within 5.0s"
                    ) from err
                response = parse_handshake_response(response_raw)
                result.update(
                    {
                        "handshake_authenticated": True,
                        "reported_sku": response.sku,
                        "reported_mac": response.mac,
                    }
                )
                if response.sku.upper() != H1270_SKU:
                    raise H1270BleV2Error(
                        f"BLE peer reported SKU {response.sku!r}, expected H1270"
                    )
                if response.mac.upper() != address.upper():
                    raise H1270BleV2Error(
                        "BLE handshake MAC does not match discovered address"
                    )
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                result["stage"] = "ac03_query"
                await client.write_gatt_char(
                    write_characteristic,
                    session.seal(H1270_AC03_PHYSICAL_STATE_QUERY),
                    response=False,
                )

                pages: list[bytes] = []
                expected_page = 0
                result["stage"] = "ac03_response"
                deadline = asyncio.get_running_loop().time() + 6.0
                while len(pages) < H1270_AC03_PHYSICAL_STATE_PAGE_COUNT:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        raise TimeoutError(
                            f"AC03 state response stopped after {len(pages)}/"
                            f"{H1270_AC03_PHYSICAL_STATE_PAGE_COUNT} pages"
                        )
                    wire = await asyncio.wait_for(data_queue.get(), remaining)
                    counter, plaintext = session.open(wire)
                    report = parse_ee30_zone_report(plaintext)
                    if report is not None:
                        report["rx_counter"] = counter
                        result["zone_reports"].append(report)
                    if not plaintext or plaintext[0] != 0xAC:
                        continue
                    if len(plaintext) != 20 or not xor_checksum_valid(plaintext):
                        raise H1270BleV2Error(
                            "received malformed/checksum-invalid AC state page"
                        )
                    page = plaintext[1]
                    wanted = expected_page if expected_page < 16 else 0xFF
                    if page != wanted:
                        raise H1270BleV2Error(
                            f"AC03 page order mismatch: wanted {wanted:02x}, got {page:02x}"
                        )
                    if page == 0 and plaintext[2] != H1270_AC03_PHYSICAL_STATE_PAGE_COUNT:
                        raise H1270BleV2Error(
                            f"AC03 advertised {plaintext[2]} pages instead of "
                            f"{H1270_AC03_PHYSICAL_STATE_PAGE_COUNT}"
                        )
                    pages.append(plaintext)
                    result["pages"].append(
                        {
                            "rx_counter": counter,
                            "page": page,
                            "plaintext_hex": plaintext.hex(),
                        }
                    )
                    expected_page += 1

                decoded = parse_h1270_ac03_physical_state_pages(tuple(pages))
                result.update(decoded)
                result["success"] = True
                result["stage"] = "complete"
        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.debug("H1270 AC03 physical state read failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_replay_captured_matrix_scene(
        self, address: str
    ) -> dict[str, Any]:
        """Replay one exact matrix transaction observed from Govee Home.

        This is intentionally NOT a generic image/matrix writer. It sends only
        the four captured A4 plaintext chunks and the exact captured 33/05/04
        activation frame after a verified A4/58 acknowledgement.
        """
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": "replay_exact_captured_matrix_scene",
            "fixture": CAPTURED_MATRIX_SCENE_NAME,
            "success": False,
            "handshake_authenticated": False,
            "a4_ack_authenticated": False,
            "activation_ack_authenticated": False,
            "a4_frames": len(CAPTURED_MATRIX_A4_FRAMES),
        }

        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug(
                "H1270 captured matrix replay disconnected from %s", address
            )

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_prefix(
            session: H1270BleV2Session,
            prefix: bytes,
            timeout: float = 5.0,
        ) -> tuple[int, bytes]:
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {prefix.hex()}"
                    )
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                _LOGGER.info(
                    "H1270 captured matrix authenticated RX counter=%d "
                    "plaintext=%s",
                    counter,
                    plaintext.hex(),
                )
                if plaintext.startswith(prefix):
                    return counter, plaintext

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} captured matrix replay",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)

                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )

                max_write = write_characteristic.max_write_without_response_size
                result["max_write_without_response_size"] = max_write

                # A 493-byte A4 plaintext becomes 509 bytes after BLE-v2
                # counter+GCM tag. Abort without changing the lamp unless this
                # exact transport size is supported.
                required_wire_size = max(
                    len(frame) + 4 + _TAG_LEN
                    for frame in CAPTURED_MATRIX_A4_FRAMES
                )
                result["required_write_without_response_size"] = required_wire_size
                if max_write < required_wire_size:
                    raise H1270BleV2Error(
                        f"Bluetooth path supports {max_write}-byte writes, "
                        f"captured matrix replay requires {required_wire_size}"
                    )

                await client.start_notify(notify_characteristic, notification_callback)

                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                response_raw = await asyncio.wait_for(handshake_future, timeout=5.0)
                response = parse_handshake_response(response_raw)
                result.update(
                    {
                        "handshake_authenticated": True,
                        "reported_sku": response.sku,
                        "reported_mac": response.mac,
                    }
                )
                if response.sku.upper() != H1270_SKU:
                    raise H1270BleV2Error(
                        f"BLE peer reported SKU {response.sku!r}, expected H1270"
                    )
                if response.mac.upper() != address.upper():
                    raise H1270BleV2Error(
                        "BLE handshake MAC does not match discovered address"
                    )

                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                for number, plaintext in enumerate(
                    CAPTURED_MATRIX_A4_FRAMES, start=1
                ):
                    _LOGGER.info(
                        "H1270 captured matrix TX A4 frame=%d/%d seq=%s "
                        "length=%d",
                        number,
                        len(CAPTURED_MATRIX_A4_FRAMES),
                        plaintext[1:3].hex(),
                        len(plaintext),
                    )
                    await client.write_gatt_char(
                        write_characteristic,
                        session.seal(plaintext),
                        response=False,
                    )
                    await asyncio.sleep(0.020)

                result["stage"] = "a4_ack_wait"
                a4_counter, a4_reply = await wait_for_prefix(
                    session, b"\xa4\x58", timeout=7.0
                )
                result["a4_ack_authenticated"] = True
                result["a4_ack_counter"] = a4_counter
                result["a4_ack_hex"] = a4_reply.hex()

                _LOGGER.info(
                    "H1270 captured matrix A4 upload acknowledged; "
                    "sending exact captured activation %s",
                    CAPTURED_MATRIX_ACTIVATE.hex(),
                )
                await client.write_gatt_char(
                    write_characteristic,
                    session.seal(CAPTURED_MATRIX_ACTIVATE),
                    response=False,
                )

                act_counter, act_reply = await wait_for_prefix(
                    session, b"\x33\x05"
                )
                result["activation_ack_authenticated"] = True
                result["activation_ack_counter"] = act_counter
                result["activation_ack_hex"] = act_reply.hex()
                result["success"] = True
                _LOGGER.info(
                    "H1270 captured matrix replay succeeded: A4/58 ack and "
                    "33/05 activation ack authenticated"
                )

        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 captured matrix replay failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_map_background_segments(
        self, address: str
    ) -> dict[str, Any]:
        """Paint the 12 proven Background section bits with distinctive colors.

        This is a deliberate active reverse-engineering test.  It uses only:
        - the H1270-captured 33/30 zone-power family,
        - the H1270-captured 33/04 brightness family, and
        - the H1270-captured 33/05/15/01 segmented-RGB family.

        The test isolates Background, sets brightness to 100%, then assigns a
        unique color to each of the 12 Background mask bits. It does not claim physical
        ordering; a photo of the resulting halo is used to establish that.
        """
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": "map_h1270_background_12_sections",
            "success": False,
            "handshake_authenticated": False,
            "background_segment_count": H1270_BACKGROUND_SEGMENT_COUNT,
            "main_segment_mask_hex": f"{H1270_MAIN_SEGMENT_MASK:04x}",
            "all_segments_mask_hex": (
                f"{H1270_BACKGROUND_ALL_SEGMENTS_MASK:04x}"
            ),
            "colors": [],
        }

        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug(
                "H1270 background segment mapper disconnected from %s", address
            )

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_prefix(
            session: H1270BleV2Session,
            prefix: bytes,
            timeout: float = 3.0,
        ) -> tuple[int, bytes]:
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {prefix.hex()}"
                    )
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                _LOGGER.info(
                    "H1270 background mapper authenticated RX counter=%d "
                    "plaintext=%s",
                    counter,
                    plaintext.hex(),
                )
                if plaintext.startswith(prefix):
                    return counter, plaintext

        async def send_and_wait(
            client: BleakClient,
            characteristic: Any,
            session: H1270BleV2Session,
            plaintext: bytes,
            response_prefix: bytes,
        ) -> tuple[int, bytes]:
            await client.write_gatt_char(
                characteristic, session.seal(plaintext), response=False
            )
            return await wait_for_prefix(session, response_prefix)

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} background segment mapper",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)

                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )

                await client.start_notify(notify_characteristic, notification_callback)

                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                response_raw = await asyncio.wait_for(handshake_future, timeout=5.0)
                response = parse_handshake_response(response_raw)
                result.update(
                    {
                        "handshake_authenticated": True,
                        "reported_sku": response.sku,
                        "reported_mac": response.mac,
                    }
                )
                if response.sku.upper() != H1270_SKU:
                    raise H1270BleV2Error(
                        f"BLE peer reported SKU {response.sku!r}, expected H1270"
                    )
                if response.mac.upper() != address.upper():
                    raise H1270BleV2Error(
                        "BLE handshake MAC does not match discovered address"
                    )

                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                # Isolate the Background using the exact verified H1270 zone
                # opcodes: zone 0 = Main, zone 1 = Background.
                main_off = h1270_zone_frame(0, False)
                _LOGGER.info(
                    "H1270 background mapper isolating Background: Main OFF %s",
                    main_off.hex(),
                )
                await send_and_wait(
                    client, write_characteristic, session, main_off, b"\x33\x30"
                )

                background_on = h1270_zone_frame(1, True)
                _LOGGER.info(
                    "H1270 background mapper isolating Background: "
                    "Background ON %s",
                    background_on.hex(),
                )
                await send_and_wait(
                    client,
                    write_characteristic,
                    session,
                    background_on,
                    b"\x33\x30",
                )

                # The real app used 33/04 while one zone was isolated. Use the
                # same captured behavior so the mapping is easily visible.
                brightness = h1270_global_brightness_frame(100)
                _LOGGER.info(
                    "H1270 background mapper setting isolated Background "
                    "brightness to 100%%: %s",
                    brightness.hex(),
                )
                await send_and_wait(
                    client,
                    write_characteristic,
                    session,
                    brightness,
                    b"\x33\x04",
                )

                for index, (name, rgb) in enumerate(
                    H1270_BACKGROUND_SEGMENT_MAP_COLORS
                ):
                    mask = 1 << index
                    frame = h1270_segment_color_frame(*rgb, mask)
                    _LOGGER.info(
                        "H1270 background mapper segment=%d mask=0x%04x "
                        "color=%s rgb=%s TX=%s",
                        index,
                        mask,
                        name,
                        rgb,
                        frame.hex(),
                    )
                    rx_counter, ack = await send_and_wait(
                        client,
                        write_characteristic,
                        session,
                        frame,
                        b"\x33\x05",
                    )
                    result["colors"].append(
                        {
                            "segment": index,
                            "mask_hex": f"{mask:04x}",
                            "color": name,
                            "rgb": list(rgb),
                            "ack_counter": rx_counter,
                            "ack_hex": ack.hex(),
                        }
                    )
                    await asyncio.sleep(0.035)

                # Read back render mode only; this is the already proven safe
                # AA05 query from v8.2.
                aa05 = next(
                    q for q in H1270_CAPTURED_SAFE_READ_QUERIES
                    if q.name == "aa0501"
                )
                await client.write_gatt_char(
                    write_characteristic,
                    session.seal(aa05.frame),
                    response=False,
                )
                _, aa05_reply = await wait_for_prefix(
                    session, aa05.response_prefix
                )
                result["aa05_reply_hex"] = aa05_reply.hex()
                result["aa05_xor_valid"] = xor_checksum_valid(aa05_reply)
                result["success"] = True

                _LOGGER.info(
                    "H1270 background 12-section map succeeded; "
                    "take a photo before restoring the lamp. "
                    "AA05=%s",
                    aa05_reply.hex(),
                )

        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 background segment mapper failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_send_authenticated_frames(
        self,
        address: str,
        *,
        frames: tuple[tuple[bytes, bytes | None], ...],
        label: str = "authenticated command",
    ) -> dict[str, Any]:
        """Send small captured/derived plaintext frames through BLE-v2.

        This is the fallback transport for commands that have an equivalent
        LAN ``ptReal`` representation.  Each tuple contains plaintext plus an
        optional authenticated reply prefix to await.
        """
        result: dict[str, Any] = {
            "started_at": datetime.now(timezone.utc).isoformat(),
            "ble_address": address,
            "operation": label,
            "success": False,
            "frame_count": len(frames),
            "stage": "resolve_ble_device",
        }
        if not frames:
            result.update(success=True, stage="complete")
            result["finished_at"] = datetime.now(timezone.utc).isoformat()
            return result

        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            result["finished_at"] = datetime.now(timezone.utc).isoformat()
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 %s disconnected from %s", label, address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            queue.put_nowait(raw)

        async def wait_for_prefix(
            session: H1270BleV2Session, prefix: bytes, timeout: float = 4.0
        ) -> tuple[int, bytes]:
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {prefix.hex()}"
                    )
                wire = await asyncio.wait_for(queue.get(), remaining)
                counter, plaintext = session.open(wire)
                if plaintext.startswith(prefix):
                    return counter, plaintext

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} {label}",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                wc = client.services.get_characteristic(H1270_BLE_WRITE_UUID)
                nc = client.services.get_characteristic(H1270_BLE_NOTIFY_UUID)
                if wc is None or nc is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )
                required = max(len(frame) + 4 + _TAG_LEN for frame, _ in frames)
                max_write = wc.max_write_without_response_size
                result["required_write_without_response_size"] = required
                result["max_write_without_response_size"] = max_write
                if max_write < required:
                    raise H1270BleV2Error(
                        f"Bluetooth path supports {max_write}-byte writes, "
                        f"{label} requires {required}"
                    )

                result["stage"] = "start_notify"
                await client.start_notify(nc, notification_callback)
                result["stage"] = "handshake_tx"
                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(wc, handshake, response=False)
                response = parse_handshake_response(
                    await asyncio.wait_for(handshake_future, timeout=5.0)
                )
                if response.sku.upper() != H1270_SKU or response.mac.upper() != address.upper():
                    raise H1270BleV2Error("H1270 BLE-v2 peer identity mismatch")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                acknowledgements: list[dict[str, Any]] = []
                result["stage"] = "command_tx"
                for index, (plaintext, expected_prefix) in enumerate(frames):
                    await client.write_gatt_char(
                        wc, session.seal(plaintext), response=False
                    )
                    if expected_prefix:
                        counter, reply = await wait_for_prefix(
                            session, expected_prefix
                        )
                        acknowledgements.append(
                            {
                                "index": index,
                                "counter": counter,
                                "reply_hex": reply.hex(),
                            }
                        )
                    if index + 1 < len(frames):
                        await asyncio.sleep(0.025)
                result.update(
                    success=True,
                    stage="complete",
                    acknowledgements=acknowledgements,
                )
        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 %s BLE fallback failed: %s", label, err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def _async_upload_generated_matrix_fixture(
        self,
        address: str,
        *,
        label: str,
        frames: tuple[bytes, ...],
        activation: bytes,
        isolate_zone: int | None = None,
        progress_cb: Callable[[str, int, str, dict[str, Any] | None], None] | None = None,
    ) -> dict[str, Any]:
        """Upload one generated fixture through the capture-proven A4 envelope."""
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": label,
            "success": False,
            "handshake_authenticated": False,
            "a4_ack_authenticated": False,
            "activation_ack_authenticated": False,
            "a4_frames": len(frames),
            "activation_hex": activation.hex(),
            "isolate_zone": isolate_zone,
            "stage": "resolve_ble_device",
        }
        progress_percent = 28

        def emit(
            stage: str,
            percent: int,
            message: str,
            details: dict[str, Any] | None = None,
        ) -> None:
            nonlocal progress_percent
            progress_percent = max(0, min(100, int(percent)))
            result["progress_percent"] = progress_percent
            if progress_cb:
                progress_cb(stage, progress_percent, message, details)

        emit("ble_resolve", 28, "Resolving H1270 Bluetooth device", None)
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            emit(
                "failed",
                progress_percent,
                result["error"],
                {"failed_stage": "resolve_ble_device"},
            )
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 %s disconnected from %s", label, address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_prefix(session, prefix: bytes, timeout: float = 5.0):
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {prefix.hex()} "
                        f"within {timeout:.1f}s"
                    )
                try:
                    wire = await asyncio.wait_for(
                        data_queue.get(), remaining
                    )
                except TimeoutError as err:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {prefix.hex()} "
                        f"within {timeout:.1f}s"
                    ) from err
                counter, plaintext = session.open(wire)
                _LOGGER.info(
                    "H1270 %s authenticated RX counter=%d plaintext=%s",
                    label,
                    counter,
                    plaintext.hex(),
                )
                if plaintext.startswith(prefix):
                    return counter, plaintext

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                emit("ble_connect", 32, "Connecting to H1270 over Bluetooth", None)
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} {label}",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                emit("ble_connected", 38, "Bluetooth connected", None)
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )
                required_wire_size = max(len(frame) + 4 + _TAG_LEN for frame in frames)
                max_write = write_characteristic.max_write_without_response_size
                result["required_write_without_response_size"] = required_wire_size
                result["max_write_without_response_size"] = max_write
                if max_write < required_wire_size:
                    raise H1270BleV2Error(
                        f"Bluetooth path supports {max_write}-byte writes, "
                        f"{label} requires {required_wire_size}"
                    )
                result["stage"] = "start_notify"
                emit(
                    "notifications",
                    40,
                    "Starting authenticated notification channel",
                    None,
                )
                await client.start_notify(
                    notify_characteristic, notification_callback
                )
                result["stage"] = "handshake_tx"
                emit("handshake", 43, "Authenticating BLE-v2 session", None)
                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                response_raw = await asyncio.wait_for(handshake_future, timeout=5.0)
                response = parse_handshake_response(response_raw)
                result.update(
                    {
                        "handshake_authenticated": True,
                        "reported_sku": response.sku,
                        "reported_mac": response.mac,
                    }
                )
                if response.sku.upper() != H1270_SKU:
                    raise H1270BleV2Error(
                        f"BLE peer reported SKU {response.sku!r}, expected H1270"
                    )
                if response.mac.upper() != address.upper():
                    raise H1270BleV2Error(
                        "BLE handshake MAC does not match discovered address"
                    )
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)
                emit("authenticated", 48, "BLE-v2 session authenticated", None)

                if isolate_zone is not None:
                    if isolate_zone not in (0, 1):
                        raise H1270BleV2Error(
                            f"invalid H1270 isolate zone {isolate_zone}"
                        )

                    async def send_zone(zone: int, enabled: bool) -> bytes:
                        plaintext = h1270_zone_frame(zone, enabled)
                        _LOGGER.info(
                            "H1270 %s zone isolation TX zone=%d enabled=%s "
                            "plaintext=%s",
                            label,
                            zone,
                            enabled,
                            plaintext.hex(),
                        )
                        await client.write_gatt_char(
                            write_characteristic,
                            session.seal(plaintext),
                            response=False,
                        )
                        while True:
                            wire = await asyncio.wait_for(
                                data_queue.get(), timeout=3.0
                            )
                            _counter, reply = session.open(wire)
                            if reply.startswith(b"\x33\x30"):
                                return reply

                    await send_zone(1 - isolate_zone, False)
                    await asyncio.sleep(0.10)
                    await send_zone(isolate_zone, True)
                    await asyncio.sleep(0.10)

                result["stage"] = "a4_upload"
                emit(
                    "a4_upload",
                    52,
                    "Uploading A4 matrix resource",
                    {"total_frames": len(frames)},
                )
                result["a4_plaintext_lengths"] = [
                    len(frame) for frame in frames
                ]
                result["a4_sequences"] = [
                    f"{int.from_bytes(frame[1:3], 'little'):04x}"
                    for frame in frames
                ]
                _LOGGER.info(
                    "H1270 %s A4 resource prepared: frames=%d "
                    "lengths=%s sequences=%s",
                    label,
                    len(frames),
                    result["a4_plaintext_lengths"],
                    result["a4_sequences"],
                )
                for number, plaintext in enumerate(frames, start=1):
                    sequence = int.from_bytes(plaintext[1:3], "little")
                    _LOGGER.info(
                        "H1270 %s TX A4 frame=%d/%d seq=%04x length=%d",
                        label,
                        number,
                        len(frames),
                        sequence,
                        len(plaintext),
                    )
                    await client.write_gatt_char(
                        write_characteristic,
                        session.seal(plaintext),
                        response=False,
                    )
                    emit(
                        "a4_frame",
                        52 + round((number / max(1, len(frames))) * 28),
                        f"Uploading A4 frame {number}/{len(frames)}",
                        {"frame": number, "total_frames": len(frames)},
                    )
                    await asyncio.sleep(0.020)
                emit(
                    "a4_ack_wait",
                    82,
                    "Waiting for authenticated A4 acknowledgement",
                    None,
                )
                a4_counter, a4_reply = await wait_for_prefix(session, b"\xa4\x58")
                result.update(
                    {
                        "a4_ack_authenticated": True,
                        "a4_ack_counter": a4_counter,
                        "a4_ack_hex": a4_reply.hex(),
                    }
                )
                emit("a4_ack", 87, "Lamp authenticated A4 resource", None)
                _LOGGER.info(
                    "H1270 %s A4 upload acknowledged; activation=%s",
                    label,
                    activation.hex(),
                )
                result["stage"] = "activation_tx"
                emit("activation", 92, "Activating scene on lamp", None)
                await client.write_gatt_char(
                    write_characteristic,
                    session.seal(activation),
                    response=False,
                )
                result["stage"] = "activation_ack_wait"
                emit(
                    "activation_ack_wait",
                    96,
                    "Waiting for authenticated activation acknowledgement",
                    None,
                )
                act_counter, act_reply = await wait_for_prefix(
                    session, b"\x33\x05", timeout=7.0
                )
                result.update(
                    {
                        "activation_ack_authenticated": True,
                        "activation_ack_counter": act_counter,
                        "activation_ack_hex": act_reply.hex(),
                        "success": True,
                        "stage": "complete",
                    }
                )
                emit(
                    "complete",
                    100,
                    "Lamp acknowledged A4 resource and scene activation",
                    {
                        "a4_ack_authenticated": True,
                        "activation_ack_authenticated": True,
                    },
                )
                _LOGGER.info(
                    "H1270 %s succeeded: generated resource accepted and activated",
                    label,
                )
        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            emit(
                "failed",
                progress_percent,
                str(err) or repr(err),
                {"failed_stage": str(result.get("stage") or "unknown")},
            )
            _LOGGER.warning(
                "H1270 %s failed at stage=%s type=%s error=%r "
                "frames=%s sequences=%s",
                label,
                result.get("stage"),
                type(err).__name__,
                err,
                result.get("a4_plaintext_lengths"),
                result.get("a4_sequences"),
            )
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_upload_generated_static_orientation(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="generated static orientation test",
            frames=GENERATED_STATIC_ORIENTATION_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
        )

    async def async_upload_generated_animation(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="generated animation test",
            frames=GENERATED_ANIMATION_A4_FRAMES,
            activation=CAPTURED_ANIMATION_ACTIVATE,
        )

    async def async_upload_primary_only_orientation(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="primary-only orientation test",
            frames=GENERATED_PRIMARY_ONLY_ORIENTATION_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
        )

    async def async_upload_aux_only_orientation(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="aux-only orientation test",
            frames=GENERATED_AUX_ONLY_ORIENTATION_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
        )

    async def async_upload_masked_corners_red(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="masked-corners-red test",
            frames=GENERATED_MASKED_CORNERS_RED_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
        )

    async def async_upload_edge_wheel(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="13-sector edge-wheel test",
            frames=GENERATED_EDGE_WHEEL_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
        )

    async def async_upload_primary_red_aux_black(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="primary-red aux-black test",
            frames=V88_PRIMARY_RED_AUX_BLACK_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
        )

    async def async_upload_primary_black_aux_green(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="primary-black aux-green test",
            frames=V88_PRIMARY_BLACK_AUX_GREEN_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
        )

    async def async_upload_static_red_zone_test(
        self, address: str, zone: int
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label=(
                "A4 static red Main-only test"
                if zone == 0
                else "A4 static red Background-only test"
            ),
            frames=V88_PRIMARY_RED_AUX_BLACK_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
            isolate_zone=zone,
        )

    async def async_upload_animation_zone_test(
        self, address: str, zone: int
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label=(
                "A4 animation Main-only test"
                if zone == 0
                else "A4 animation Background-only test"
            ),
            frames=GENERATED_ANIMATION_A4_FRAMES,
            activation=CAPTURED_ANIMATION_ACTIVATE,
            isolate_zone=zone,
        )

    async def async_upload_primary_aux_overlay_test(
        self, address: str
    ) -> dict[str, Any]:
        return await self._async_upload_generated_matrix_fixture(
            address,
            label="A4 primary-red AUX-five-green-markers test",
            frames=V89_PRIMARY_RED_AUX_GREEN_MARKERS_A4_FRAMES,
            activation=CAPTURED_STATIC_ACTIVATE,
            isolate_zone=1,
        )

    async def async_set_isolated_segment_test(
        self,
        address: str,
        *,
        zone: int,
        segment_mask: int,
        rgb: tuple[int, int, int],
        brightness: int | None = None,
    ) -> dict[str, Any]:
        """Set captured segmented RGB on one isolated H1270 zone."""
        if zone not in (0, 1):
            raise ValueError("H1270 test zone must be 0 or 1")
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": "isolated_segment_rgb_test",
            "zone": zone,
            "segment_mask_hex": f"{segment_mask:04x}",
            "rgb": list(rgb),
            "brightness": brightness,
            "success": False,
            "handshake_authenticated": False,
        }
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result
        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 isolated segment test disconnected from %s", address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_prefix(session, prefix: bytes, timeout: float = 3.0):
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {prefix.hex()}"
                    )
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                _LOGGER.info(
                    "H1270 isolated segment test authenticated RX counter=%d plaintext=%s",
                    counter,
                    plaintext.hex(),
                )
                if plaintext.startswith(prefix):
                    return counter, plaintext

        async def send_and_wait(client, characteristic, session, plaintext, prefix):
            _LOGGER.info(
                "H1270 isolated segment test TX zone=%d plaintext=%s",
                zone,
                plaintext.hex(),
            )
            await client.write_gatt_char(
                characteristic, session.seal(plaintext), response=False
            )
            return await wait_for_prefix(session, prefix)

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} isolated segment test",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )
                await client.start_notify(notify_characteristic, notification_callback)
                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                response_raw = await asyncio.wait_for(handshake_future, timeout=5.0)
                response = parse_handshake_response(response_raw)
                result.update(
                    {
                        "handshake_authenticated": True,
                        "reported_sku": response.sku,
                        "reported_mac": response.mac,
                    }
                )
                if response.sku.upper() != H1270_SKU or response.mac.upper() != address.upper():
                    raise H1270BleV2Error("H1270 BLE-v2 peer identity mismatch")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)
                await send_and_wait(
                    client,
                    write_characteristic,
                    session,
                    h1270_zone_frame(1 - zone, False),
                    b"\x33\x30",
                )
                await send_and_wait(
                    client,
                    write_characteristic,
                    session,
                    h1270_zone_frame(zone, True),
                    b"\x33\x30",
                )
                if brightness is not None:
                    await send_and_wait(
                        client,
                        write_characteristic,
                        session,
                        h1270_global_brightness_frame(brightness),
                        b"\x33\x04",
                    )
                _, color_ack = await send_and_wait(
                    client,
                    write_characteristic,
                    session,
                    h1270_segment_color_frame(*rgb, segment_mask),
                    b"\x33\x05",
                )
                result["color_ack_hex"] = color_ack.hex()
                result["success"] = True
        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 isolated segment test failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_chase_segments(self, address: str, *, zone: int) -> dict[str, Any]:
        """Run a visible captured-mask test on Main or a bit-0 -> bit-11 Background chase."""
        if zone not in (0, 1):
            raise ValueError("H1270 chase zone must be 0 or 1")
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": "segment_chase_test",
            "zone": zone,
            "success": False,
            "steps": [],
        }
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result
        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 segment chase disconnected from %s", address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_prefix(session, prefix: bytes, timeout: float = 3.0):
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(f"no reply with prefix {prefix.hex()}")
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                if plaintext.startswith(prefix):
                    return counter, plaintext

        async def send(client, characteristic, session, plaintext, prefix):
            await client.write_gatt_char(
                characteristic, session.seal(plaintext), response=False
            )
            return await wait_for_prefix(session, prefix)

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} segment chase",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )
                await client.start_notify(notify_characteristic, notification_callback)
                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                response_raw = await asyncio.wait_for(handshake_future, timeout=5.0)
                response = parse_handshake_response(response_raw)
                if response.sku.upper() != H1270_SKU or response.mac.upper() != address.upper():
                    raise H1270BleV2Error("H1270 BLE-v2 peer identity mismatch")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)
                await send(
                    client, write_characteristic, session,
                    h1270_zone_frame(1 - zone, False), b"\x33\x30"
                )
                await send(
                    client, write_characteristic, session,
                    h1270_zone_frame(zone, True), b"\x33\x30"
                )
                await send(
                    client, write_characteristic, session,
                    h1270_global_brightness_frame(100), b"\x33\x04"
                )

                if zone == 0:
                    # This sequence is deliberately limited to masks and RGB
                    # combinations seen in the original H1270 phone capture
                    # while Main was isolated:
                    #   0x0020 blue/red
                    #   0x1021 red/blue
                    # The previous guessed "Main bits 0..12 chase" is removed.
                    captured_steps = (
                        ("mask0020_blue", 0x0020, (0, 0, 255)),
                        ("mask0020_red",  0x0020, (255, 0, 0)),
                        ("mask1021_red",  0x1021, (255, 0, 0)),
                        ("mask1021_blue", 0x1021, (0, 0, 255)),
                    )
                    for index, (name, mask_value, color) in enumerate(captured_steps):
                        _, ack = await send(
                            client,
                            write_characteristic,
                            session,
                            h1270_segment_color_frame(*color, mask_value),
                            b"\x33\x05",
                        )
                        _LOGGER.info(
                            "H1270 Main captured-mask test step=%d "
                            "mask=0x%04x color=%s",
                            index,
                            mask_value,
                            name,
                        )
                        result["steps"].append(
                            {
                                "step": index,
                                "mask_hex": f"{mask_value:04x}",
                                "color": name,
                                "ack_hex": ack.hex(),
                            }
                        )
                        await asyncio.sleep(1.50)
                    result["success"] = True
                    _LOGGER.info(
                        "H1270 Main captured-mask test succeeded; "
                        "four capture-grounded states displayed"
                    )
                else:
                    # Background 0..12 addressing is now physically proven.
                    await send(
                        client, write_characteristic, session,
                        h1270_segment_color_frame(
                            0, 0, 0, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                        ),
                        b"\x33\x05",
                    )
                    previous: int | None = None
                    for index in range(H1270_BACKGROUND_SEGMENT_COUNT):
                        if previous is not None:
                            await send(
                                client,
                                write_characteristic,
                                session,
                                h1270_segment_color_frame(
                                    0, 0, 0, 1 << previous
                                ),
                                b"\x33\x05",
                            )
                        name, color = H1270_BACKGROUND_SEGMENT_MAP_COLORS[index]
                        _, ack = await send(
                            client,
                            write_characteristic,
                            session,
                            h1270_segment_color_frame(*color, 1 << index),
                            b"\x33\x05",
                        )
                        _LOGGER.info(
                            "H1270 Background segment chase step=%d "
                            "mask=0x%04x color=%s",
                            index,
                            1 << index,
                            name,
                        )
                        result["steps"].append(
                            {
                                "segment": index,
                                "mask_hex": f"{1 << index:04x}",
                                "color": name,
                                "ack_hex": ack.hex(),
                            }
                        )
                        previous = index
                        await asyncio.sleep(0.60)
                    result["success"] = True
                    _LOGGER.info(
                        "H1270 Background segment chase succeeded, bits 0..12"
                    )
        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 segment chase failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_run_segment_program(
        self,
        address: str,
        *,
        zone: int,
        label: str,
        steps: tuple[tuple[int, tuple[int, int, int], float], ...],
        initial_black_mask: int | None = None,
        brightness_steps: tuple[tuple[int, float], ...] = (),
    ) -> dict[str, Any]:
        """Run a controlled RGB-mask program on one isolated H1270 zone."""
        if zone not in (0, 1):
            raise ValueError("H1270 test zone must be 0 or 1")

        result: dict[str, Any] = {
            "started_at": datetime.now(timezone.utc).isoformat(),
            "ble_address": address,
            "operation": label,
            "zone": zone,
            "success": False,
            "steps": [],
            "brightness_steps": [],
        }

        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 %s disconnected from %s", label, address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_prefix(session, prefix, timeout=3.0):
            deadline = asyncio.get_running_loop().time() + timeout
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError(
                        f"no authenticated reply with prefix {prefix.hex()}"
                    )
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                _LOGGER.info(
                    "H1270 %s authenticated RX counter=%d plaintext=%s",
                    label,
                    counter,
                    plaintext.hex(),
                )
                if plaintext.startswith(prefix):
                    return counter, plaintext

        async def send(client, characteristic, session, plaintext, prefix):
            _LOGGER.info("H1270 %s TX plaintext=%s", label, plaintext.hex())
            await client.write_gatt_char(
                characteristic, session.seal(plaintext), response=False
            )
            return await wait_for_prefix(session, prefix)

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} {label}",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                write_characteristic = client.services.get_characteristic(
                    H1270_BLE_WRITE_UUID
                )
                notify_characteristic = client.services.get_characteristic(
                    H1270_BLE_NOTIFY_UUID
                )
                if write_characteristic is None or notify_characteristic is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )

                await client.start_notify(
                    notify_characteristic, notification_callback
                )
                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(
                    write_characteristic, handshake, response=False
                )
                response_raw = await asyncio.wait_for(
                    handshake_future, timeout=5.0
                )
                response = parse_handshake_response(response_raw)
                if (
                    response.sku.upper() != H1270_SKU
                    or response.mac.upper() != address.upper()
                ):
                    raise H1270BleV2Error("H1270 BLE-v2 peer identity mismatch")

                session = H1270BleV2Session.from_handshake(
                    tx_iv_key, response
                )

                # Isolate only the intended physical zone.
                await send(
                    client,
                    write_characteristic,
                    session,
                    h1270_zone_frame(1 - zone, False),
                    b"\x33\x30",
                )
                await send(
                    client,
                    write_characteristic,
                    session,
                    h1270_zone_frame(zone, True),
                    b"\x33\x30",
                )

                if initial_black_mask is not None:
                    await send(
                        client,
                        write_characteristic,
                        session,
                        h1270_segment_color_frame(
                            0, 0, 0, initial_black_mask
                        ),
                        b"\x33\x05",
                    )

                for index, (mask, rgb, hold_seconds) in enumerate(steps):
                    _, ack = await send(
                        client,
                        write_characteristic,
                        session,
                        h1270_segment_color_frame(*rgb, mask),
                        b"\x33\x05",
                    )
                    result["steps"].append(
                        {
                            "index": index,
                            "mask_hex": f"{mask:04x}",
                            "rgb": list(rgb),
                            "ack_hex": ack.hex(),
                        }
                    )
                    await asyncio.sleep(hold_seconds)

                for brightness, hold_seconds in brightness_steps:
                    _, ack = await send(
                        client,
                        write_characteristic,
                        session,
                        h1270_global_brightness_frame(brightness),
                        b"\x33\x04",
                    )
                    result["brightness_steps"].append(
                        {
                            "brightness": brightness,
                            "ack_hex": ack.hex(),
                        }
                    )
                    await asyncio.sleep(hold_seconds)

                result["success"] = True
                _LOGGER.info("H1270 %s succeeded", label)

        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 %s failed: %s", label, err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_background_anchor_test(
        self, address: str
    ) -> dict[str, Any]:
        """Leave only three Background anchors lit.

        bit 0 = RED
        bit 1 = GREEN
        bit 12 = BLUE

        This establishes the exact wrap point and physical direction.
        """
        return await self.async_run_segment_program(
            address,
            zone=1,
            label="background anchor map test",
            initial_black_mask=H1270_BACKGROUND_ALL_SEGMENTS_MASK,
            steps=(
                (0x0001, (255, 0, 0), 0.10),
                (0x0002, (0, 255, 0), 0.10),
                (0x1000, (0, 0, 255), 0.10),
            ),
        )

    async def async_main_three_mask_anchor_test(
        self, address: str
    ) -> dict[str, Any]:
        """Test the three bits present in the captured Main mask 0x1021.

        The union 0x1021 is capture-proven while Main was isolated.
        We clear that exact union, then address its component bits separately:
        bit 0 RED, bit 5 GREEN, bit 12 BLUE.

        If the final Main shows three different regions, the mask has physical
        meaning on Main. If the whole Main ends blue, those bits target one
        grouped Main channel / are not independently spatial.
        """
        return await self.async_run_segment_program(
            address,
            zone=0,
            label="main captured 3-mask anchor test",
            initial_black_mask=0x1021,
            steps=(
                (0x0001, (255, 0, 0), 0.75),
                (0x0020, (0, 255, 0), 0.75),
                (0x1000, (0, 0, 255), 2.50),
            ),
        )

    async def async_background_brightness_retention_test(
        self, address: str
    ) -> dict[str, Any]:
        """Set 13 distinct section colors then sweep whole-zone brightness."""
        steps = tuple(
            (1 << index, rgb, 0.04)
            for index, (_name, rgb) in enumerate(
                H1270_BACKGROUND_SEGMENT_MAP_COLORS
            )
        )
        return await self.async_run_segment_program(
            address,
            zone=1,
            label="background color-retention brightness test",
            initial_black_mask=H1270_BACKGROUND_ALL_SEGMENTS_MASK,
            steps=steps,
            brightness_steps=(
                (20, 1.25),
                (100, 1.25),
                (50, 2.00),
            ),
        )

    async def async_background_anchor_locator(
        self, address: str
    ) -> dict[str, Any]:
        """Locate Background bits 0, 1 and 12 one at a time."""
        result = {
            "operation": "background_anchor_locator",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "success": False,
        }
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not reachable"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected(_client):
            _LOGGER.debug("H1270 background locator disconnected")

        def notify(_sender, data):
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
            else:
                queue.put_nowait(raw)

        async def wait_prefix(session, prefix):
            while True:
                wire = await asyncio.wait_for(queue.get(), timeout=3.0)
                counter, plain = session.open(wire)
                _LOGGER.info(
                    "H1270 background locator RX counter=%d plaintext=%s",
                    counter, plain.hex()
                )
                if plain.startswith(prefix):
                    return plain

        async def send(client, characteristic, session, plain, prefix):
            _LOGGER.info(
                "H1270 background locator TX plaintext=%s", plain.hex()
            )
            await client.write_gatt_char(
                characteristic, session.seal(plain), response=False
            )
            return await wait_prefix(session, prefix)

        client = None
        try:
            async with asyncio.timeout(35):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} background anchor locator",
                    disconnected_callback=disconnected,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                wc = client.services.get_characteristic(H1270_BLE_WRITE_UUID)
                nc = client.services.get_characteristic(H1270_BLE_NOTIFY_UUID)
                if wc is None or nc is None:
                    raise H1270BleV2Error("Govee BLE characteristics missing")
                await client.start_notify(nc, notify)
                hs, tx_iv_key = build_handshake()
                await client.write_gatt_char(wc, hs, response=False)
                response = parse_handshake_response(
                    await asyncio.wait_for(handshake_future, timeout=5.0)
                )
                if response.sku.upper() != H1270_SKU:
                    raise H1270BleV2Error("unexpected BLE peer")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                await send(client, wc, session, h1270_zone_frame(0, False), b"\x33\x30")
                await send(client, wc, session, h1270_zone_frame(1, True), b"\x33\x30")
                await send(client, wc, session, h1270_global_brightness_frame(100), b"\x33\x04")

                for label, mask, rgb in (
                    ("BIT0 RED", 0x0001, (255, 0, 0)),
                    ("BIT1 GREEN", 0x0002, (0, 255, 0)),
                    ("BIT12 BLUE", 0x1000, (0, 0, 255)),
                ):
                    await send(
                        client, wc, session,
                        h1270_segment_color_frame(
                            0, 0, 0, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                        ),
                        b"\x33\x05",
                    )
                    await asyncio.sleep(1.0)
                    _LOGGER.info(
                        "H1270 background locator SHOWING %s mask=0x%04x",
                        label, mask
                    )
                    await send(
                        client, wc, session,
                        h1270_segment_color_frame(*rgb, mask),
                        b"\x33\x05",
                    )
                    await asyncio.sleep(4.0)

                result["success"] = True
        except Exception as err:
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 background locator failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_main_bit_locator(
        self, address: str
    ) -> dict[str, Any]:
        """Test Main bits 0, 5 and 12 independently with power reset gaps."""
        result = {
            "operation": "main_bit_locator",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "success": False,
        }
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not reachable"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected(_client):
            _LOGGER.debug("H1270 Main bit locator disconnected")

        def notify(_sender, data):
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
            else:
                queue.put_nowait(raw)

        async def wait_prefix(session, prefix):
            while True:
                wire = await asyncio.wait_for(queue.get(), timeout=3.0)
                counter, plain = session.open(wire)
                _LOGGER.info(
                    "H1270 Main bit locator RX counter=%d plaintext=%s",
                    counter, plain.hex()
                )
                if plain.startswith(prefix):
                    return plain

        async def send(client, characteristic, session, plain, prefix):
            _LOGGER.info(
                "H1270 Main bit locator TX plaintext=%s", plain.hex()
            )
            await client.write_gatt_char(
                characteristic, session.seal(plain), response=False
            )
            return await wait_prefix(session, prefix)

        client = None
        try:
            async with asyncio.timeout(40):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} Main bit locator",
                    disconnected_callback=disconnected,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                wc = client.services.get_characteristic(H1270_BLE_WRITE_UUID)
                nc = client.services.get_characteristic(H1270_BLE_NOTIFY_UUID)
                if wc is None or nc is None:
                    raise H1270BleV2Error("Govee BLE characteristics missing")
                await client.start_notify(nc, notify)
                hs, tx_iv_key = build_handshake()
                await client.write_gatt_char(wc, hs, response=False)
                response = parse_handshake_response(
                    await asyncio.wait_for(handshake_future, timeout=5.0)
                )
                if response.sku.upper() != H1270_SKU:
                    raise H1270BleV2Error("unexpected BLE peer")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                await send(client, wc, session, h1270_zone_frame(1, False), b"\x33\x30")
                await send(client, wc, session, h1270_global_brightness_frame(100), b"\x33\x04")

                for label, mask, rgb in (
                    ("BIT0 RED", 0x0001, (255, 0, 0)),
                    ("BIT5 GREEN", 0x0020, (0, 255, 0)),
                    ("BIT12 BLUE", 0x1000, (0, 0, 255)),
                ):
                    await send(client, wc, session, h1270_zone_frame(0, False), b"\x33\x30")
                    await asyncio.sleep(1.0)
                    await send(client, wc, session, h1270_zone_frame(0, True), b"\x33\x30")
                    _LOGGER.info(
                        "H1270 Main bit locator SHOWING %s mask=0x%04x",
                        label, mask
                    )
                    await send(
                        client, wc, session,
                        h1270_segment_color_frame(*rgb, mask),
                        b"\x33\x05",
                    )
                    await asyncio.sleep(4.0)

                result["success"] = True
        except Exception as err:
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 Main bit locator failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()
        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_background_brightness_retention_slow(
        self, address: str
    ) -> dict[str, Any]:
        """Paint 13 colors, then make brightness-only stages easy to observe."""
        steps = tuple(
            (1 << index, rgb, 0.05)
            for index, (_name, rgb) in enumerate(
                H1270_BACKGROUND_SEGMENT_MAP_COLORS
            )
        )
        # The underlying routine applies all colors first; these long holds make
        # it obvious whether brightness preserves the programmed section colors.
        return await self.async_run_segment_program(
            address,
            zone=1,
            label="background slow brightness retention test",
            initial_black_mask=H1270_BACKGROUND_ALL_SEGMENTS_MASK,
            steps=steps,
            brightness_steps=(
                (100, 4.0),
                (20, 4.0),
                (100, 4.0),
                (50, 4.0),
            ),
        )

    async def async_dual_zone_rgb_retention_test(
        self, address: str
    ) -> dict[str, Any]:
        """Program different RGB+brightness per physical zone, then enable both.

        Expected final state if the lamp retains zone-local state:
          Main       = red at 30%
          Background = blue at 80%
        """
        result: dict[str, Any] = {
            "operation": "dual_zone_rgb_retention_test",
            "started_at": datetime.now(timezone.utc).isoformat(),
            "success": False,
            "expected_final": {
                "main": {"rgb": [255, 0, 0], "brightness": 30},
                "background": {"rgb": [0, 0, 255], "brightness": 80},
            },
        }

        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 dual RGB test disconnected")

        def notify(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
            else:
                queue.put_nowait(raw)

        async def wait_prefix(session: H1270BleV2Session, prefix: bytes):
            while True:
                wire = await asyncio.wait_for(queue.get(), timeout=3.0)
                counter, plain = session.open(wire)
                _LOGGER.info(
                    "H1270 dual RGB authenticated RX counter=%d plaintext=%s",
                    counter,
                    plain.hex(),
                )
                if plain.startswith(prefix):
                    return counter, plain

        async def send(client, characteristic, session, plain, prefix):
            _LOGGER.info("H1270 dual RGB TX plaintext=%s", plain.hex())
            await client.write_gatt_char(
                characteristic, session.seal(plain), response=False
            )
            return await wait_prefix(session, prefix)

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(30):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} dual RGB retention",
                    disconnected_callback=disconnected,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                wc = client.services.get_characteristic(H1270_BLE_WRITE_UUID)
                nc = client.services.get_characteristic(H1270_BLE_NOTIFY_UUID)
                if wc is None or nc is None:
                    raise H1270BleV2Error("Govee BLE characteristics missing")
                await client.start_notify(nc, notify)

                hs, tx_iv_key = build_handshake()
                await client.write_gatt_char(wc, hs, response=False)
                response = parse_handshake_response(
                    await asyncio.wait_for(handshake_future, timeout=5.0)
                )
                if (
                    response.sku.upper() != H1270_SKU
                    or response.mac.upper() != address.upper()
                ):
                    raise H1270BleV2Error("H1270 BLE-v2 peer identity mismatch")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                # Main only -> 30% red using only Main's proven bit 12.
                await send(
                    client, wc, session,
                    h1270_zone_frame(1, False), b"\x33\x30"
                )
                await send(
                    client, wc, session,
                    h1270_zone_frame(0, True), b"\x33\x30"
                )
                await send(
                    client, wc, session,
                    h1270_global_brightness_frame(30), b"\x33\x04"
                )
                await send(
                    client, wc, session,
                    h1270_segment_color_frame(
                        255, 0, 0, H1270_MAIN_SEGMENT_MASK
                    ),
                    b"\x33\x05",
                )
                await asyncio.sleep(1.0)

                # Background only -> 80% blue using only bits 0..11.
                await send(
                    client, wc, session,
                    h1270_zone_frame(0, False), b"\x33\x30"
                )
                await send(
                    client, wc, session,
                    h1270_zone_frame(1, True), b"\x33\x30"
                )
                await send(
                    client, wc, session,
                    h1270_global_brightness_frame(80), b"\x33\x04"
                )
                await send(
                    client, wc, session,
                    h1270_segment_color_frame(
                        0, 0, 255, H1270_BACKGROUND_ALL_SEGMENTS_MASK
                    ),
                    b"\x33\x05",
                )
                await asyncio.sleep(1.0)

                # Enable both without another brightness/color command.
                await send(
                    client, wc, session,
                    h1270_zone_frame(0, True), b"\x33\x30"
                )
                await send(
                    client, wc, session,
                    h1270_zone_frame(1, True), b"\x33\x30"
                )
                _LOGGER.info(
                    "H1270 dual RGB FINAL HOLD: Main red 30%%, "
                    "Background blue 80%% expected"
                )
                await asyncio.sleep(8.0)
                result["success"] = True

        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 dual RGB retention failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_background_wrap_anchor_test(
        self, address: str
    ) -> dict[str, Any]:
        """Show the Background wrap using only known Background bits.

        bit 11 = BLUE
        bit 0  = RED
        bit 1  = GREEN

        If the 12-section model is correct these should be three neighboring
        sections spanning the physical wrap point. Main is kept off.
        """
        return await self.async_run_segment_program(
            address,
            zone=1,
            label="background 12-section wrap anchor",
            initial_black_mask=H1270_BACKGROUND_ALL_SEGMENTS_MASK,
            steps=(
                (0x0800, (0, 0, 255), 0.10),
                (0x0001, (255, 0, 0), 0.10),
                (0x0002, (0, 255, 0), 8.0),
            ),
        )

    async def async_set_segment_rgb_direct(
        self,
        address: str,
        *,
        segment_mask: int,
        rgb: tuple[int, int, int],
    ) -> dict[str, Any]:
        """Set only the selected proven H1270 RGB mask without zone isolation.

        Physical model established on the real lamp:
          0x0001..0x0800 -> Background sections 0..11
          0x0FFF         -> all Background sections
          0x1000         -> whole Main
          0x1FFF         -> whole fixture

        This method intentionally sends no brightness, power, scene or A4
        command. It therefore cannot disturb the other physical zone.
        """
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": "segment_rgb_direct",
            "segment_mask_hex": f"{segment_mask:04x}",
            "rgb": list(rgb),
            "success": False,
        }
        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 direct RGB disconnected from %s", address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_3305(session: H1270BleV2Session) -> tuple[int, bytes]:
            deadline = asyncio.get_running_loop().time() + 3.0
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError("no authenticated 33/05 acknowledgement")
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                if plaintext.startswith(b"\x33\x05"):
                    return counter, plaintext

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(H1270_BLE_PROBE_TIMEOUT):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} direct RGB",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                wc = client.services.get_characteristic(H1270_BLE_WRITE_UUID)
                nc = client.services.get_characteristic(H1270_BLE_NOTIFY_UUID)
                if wc is None or nc is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )
                await client.start_notify(nc, notification_callback)

                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(wc, handshake, response=False)
                response = parse_handshake_response(
                    await asyncio.wait_for(handshake_future, timeout=5.0)
                )
                if (
                    response.sku.upper() != H1270_SKU
                    or response.mac.upper() != address.upper()
                ):
                    raise H1270BleV2Error("H1270 BLE-v2 peer identity mismatch")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                plaintext = h1270_segment_color_frame(
                    *rgb, segment_mask
                )
                _LOGGER.debug(
                    "H1270 direct RGB TX mask=0x%04x rgb=%s plaintext=%s",
                    segment_mask,
                    rgb,
                    plaintext.hex(),
                )
                await client.write_gatt_char(
                    wc, session.seal(plaintext), response=False
                )
                counter, ack = await wait_for_3305(session)
                result.update(
                    {
                        "success": True,
                        "ack_counter": counter,
                        "ack_hex": ack.hex(),
                    }
                )
        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 direct RGB failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result


    async def async_set_segment_rgb_batch(
        self,
        address: str,
        *,
        segments: tuple[tuple[int, tuple[int, int, int]], ...],
    ) -> dict[str, Any]:
        """Set several proven H1270 RGB masks in one authenticated BLE session."""
        started = datetime.now(timezone.utc)
        result: dict[str, Any] = {
            "started_at": started.isoformat(),
            "ble_address": address,
            "operation": "segment_rgb_batch",
            "success": False,
            "segments": [],
        }
        if not segments:
            result["success"] = True
            result["finished_at"] = datetime.now(timezone.utc).isoformat()
            return result

        for mask, rgb in segments:
            if not 0 <= mask <= H1270_ALL_SEGMENTS_MASK:
                raise ValueError(f"invalid H1270 segment mask 0x{mask:04x}")
            if len(rgb) != 3 or any(not 0 <= value <= 255 for value in rgb):
                raise ValueError("invalid H1270 RGB tuple")

        ble_device = bluetooth.async_ble_device_from_address(
            self._hass, address.upper(), connectable=True
        )
        if ble_device is None:
            result["error"] = "BLE device not currently reachable by Home Assistant"
            return result

        handshake_future: asyncio.Future[bytes] = self._hass.loop.create_future()
        data_queue: asyncio.Queue[bytes] = asyncio.Queue()

        def disconnected_callback(_client: BleakClient) -> None:
            _LOGGER.debug("H1270 RGB batch disconnected from %s", address)

        def notification_callback(_sender: Any, data: bytearray) -> None:
            raw = bytes(data)
            if raw[:2] == b"\xe7\x11" and not handshake_future.done():
                handshake_future.set_result(raw)
                return
            data_queue.put_nowait(raw)

        async def wait_for_3305(session: H1270BleV2Session) -> tuple[int, bytes]:
            deadline = asyncio.get_running_loop().time() + 3.0
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise TimeoutError("no authenticated 33/05 acknowledgement")
                wire = await asyncio.wait_for(data_queue.get(), remaining)
                counter, plaintext = session.open(wire)
                if plaintext.startswith(b"\x33\x05"):
                    return counter, plaintext

        client: BleakClient | None = None
        try:
            async with asyncio.timeout(max(H1270_BLE_PROBE_TIMEOUT, 25.0)):
                client = await establish_connection(
                    BleakClient,
                    ble_device,
                    f"Govee {H1270_SKU} RGB batch",
                    disconnected_callback=disconnected_callback,
                    max_attempts=3,
                )
                await self._try_acquire_mtu(client)
                result["mtu_size"] = getattr(client, "mtu_size", None)
                wc = client.services.get_characteristic(H1270_BLE_WRITE_UUID)
                nc = client.services.get_characteristic(H1270_BLE_NOTIFY_UUID)
                if wc is None or nc is None:
                    raise H1270BleV2Error(
                        "H1270 Govee BLE write/notify characteristics were not found"
                    )
                await client.start_notify(nc, notification_callback)

                handshake, tx_iv_key = build_handshake()
                await client.write_gatt_char(wc, handshake, response=False)
                response = parse_handshake_response(
                    await asyncio.wait_for(handshake_future, timeout=5.0)
                )
                if (
                    response.sku.upper() != H1270_SKU
                    or response.mac.upper() != address.upper()
                ):
                    raise H1270BleV2Error("H1270 BLE-v2 peer identity mismatch")
                session = H1270BleV2Session.from_handshake(tx_iv_key, response)

                for mask, rgb in segments:
                    plaintext = h1270_segment_color_frame(*rgb, mask)
                    await client.write_gatt_char(
                        wc, session.seal(plaintext), response=False
                    )
                    counter, ack = await wait_for_3305(session)
                    result["segments"].append(
                        {
                            "mask_hex": f"{mask:04x}",
                            "rgb": list(rgb),
                            "ack_counter": counter,
                            "ack_hex": ack.hex(),
                        }
                    )
                    await asyncio.sleep(0.020)

                result["success"] = True
        except Exception as err:
            result["error_type"] = type(err).__name__
            result["error"] = str(err) or repr(err)
            _LOGGER.warning("H1270 RGB batch failed: %s", err)
        finally:
            if client is not None:
                with suppress(Exception):
                    if client.is_connected:
                        await client.stop_notify(H1270_BLE_NOTIFY_UUID)
                with suppress(Exception):
                    if client.is_connected:
                        await client.disconnect()

        result["finished_at"] = datetime.now(timezone.utc).isoformat()
        return result

    async def async_upload_custom_static(
        self,
        address: str,
        *,
        primary_png: bytes,
        aux_png: bytes | None = None,
        primary_brightness: int = 100,
        aux_effect: int = 4,
        aux_speed: int = 76,
        aux_brightness: int = 100,
        aux_cycle_ms: int = 10_000,
        label: str = "custom static image",
        progress_cb: Callable[[str, int, str, dict[str, Any] | None], None] | None = None,
    ) -> dict[str, Any]:
        """Upload the decoded PRIMARY + AUX A4 compositor through BLE-v2."""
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
        result = await self._async_upload_generated_matrix_fixture(
            address,
            label=label,
            frames=frames,
            activation=CAPTURED_STATIC_ACTIVATE,
            progress_cb=progress_cb,
        )
        result["primary_brightness"] = primary_brightness
        result["aux_effect"] = aux_effect
        result["aux_speed"] = aux_speed
        result["aux_brightness"] = aux_brightness
        result["aux_cycle_ms"] = aux_cycle_ms
        result["compositor"] = "aux_nonblack_over_primary_black_passthrough"
        return result

    async def async_upload_custom_animation(
        self,
        address: str,
        *,
        pngs: tuple[bytes, ...],
        label: str = "custom animation",
    ) -> dict[str, Any]:
        """Upload user-supplied 28x28 RGB PNG frames using the proven A4 envelope."""
        frames = build_a4_frames(build_animation_payload(pngs))
        return await self._async_upload_generated_matrix_fixture(
            address,
            label=label,
            frames=frames,
            activation=CAPTURED_ANIMATION_ACTIVATE,
        )

