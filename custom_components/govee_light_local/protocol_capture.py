"""Purely passive H1270 PT-frame analysis.

This module does not transmit anything. It only compares binary blobs already
returned by the lamp in its normal status response.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


def _xor_zero(frame: bytes) -> bool:
    value = 0
    for byte in frame:
        value ^= byte
    return value == 0


def _common_prefix(a: bytes, b: bytes) -> int:
    count = 0
    for old, new in zip(a, b, strict=False):
        if old != new:
            break
        count += 1
    return count


def _common_suffix(a: bytes, b: bytes) -> int:
    count = 0
    for old, new in zip(reversed(a), reversed(b), strict=False):
        if old != new:
            break
        count += 1
    return count


def frame_summary(raw: bytes) -> dict[str, Any]:
    """Describe one passive binary blob without making protocol assumptions."""
    chunks: list[dict[str, Any]] = []
    if raw and len(raw) % 20 == 0:
        for index, offset in enumerate(range(0, len(raw), 20)):
            frame = raw[offset : offset + 20]
            chunks.append(
                {
                    "index": index,
                    "offset": offset,
                    "hex": frame.hex(),
                    "first_bytes": frame[:6].hex(),
                    "header": f"0x{frame[0]:02x}" if frame else None,
                    "domain": f"0x{frame[1]:02x}" if len(frame) >= 2 else None,
                    "xor_checksum_ok": _xor_zero(frame),
                }
            )

    return {
        "length": len(raw),
        "hex": raw.hex(),
        "first_bytes": raw[:12].hex(),
        "last_bytes": raw[-12:].hex() if raw else "",
        "is_20_byte_aligned": bool(raw) and len(raw) % 20 == 0,
        "frames": chunks,
    }


def diff_summary(previous: bytes | None, current: bytes) -> dict[str, Any]:
    """Return byte-level differences between two passive PT states."""
    if previous is None:
        return {
            "previous_length": None,
            "current_length": len(current),
            "length_changed": None,
            "changed_count": None,
            "changed_offsets": [],
            "changed_bytes": [],
            "common_prefix_bytes": 0,
            "common_suffix_bytes": 0,
        }

    max_len = max(len(previous), len(current))
    changed_offsets: list[int] = []
    changed_bytes: list[dict[str, Any]] = []

    for offset in range(max_len):
        old = previous[offset] if offset < len(previous) else None
        new = current[offset] if offset < len(current) else None
        if old == new:
            continue
        changed_offsets.append(offset)
        changed_bytes.append(
            {
                "offset": offset,
                "old": f"{old:02x}" if old is not None else None,
                "new": f"{new:02x}" if new is not None else None,
            }
        )

    # Keep diagnostics bounded even if a large matrix blob changes completely.
    displayed = changed_bytes[:96]

    return {
        "previous_length": len(previous),
        "current_length": len(current),
        "length_changed": len(previous) != len(current),
        "changed_count": len(changed_offsets),
        "changed_offsets": changed_offsets[:96],
        "changed_bytes": displayed,
        "diff_truncated": len(changed_bytes) > len(displayed),
        "common_prefix_bytes": _common_prefix(previous, current),
        "common_suffix_bytes": _common_suffix(previous, current),
    }
