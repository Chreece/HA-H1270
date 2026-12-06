
"""H1270 Studio helpers: presets, drawing uploads, and optional AI bridge."""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
import json
import logging
import math
import re
from pathlib import Path
import uuid
from typing import Any

from PIL import Image, ImageDraw, ImageOps

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .coordinator import GoveeLocalApiCoordinator

_LOGGER = logging.getLogger(__name__)

CANVAS_SIZE = 28
CARD_RESOURCE_PATH = "/govee_light_local/h1270-studio-card.js"
CARD_FILESYSTEM_DIRNAME = "www"
GENERATED_ROOT = Path("/config/www/h1270/generated")
SUPPORTED_TARGET_ZONES = {"main", "background", "both"}


@dataclass(frozen=True)
class StudioPreset:
    preset_id: str
    name: str
    category: str
    animated: bool
    description: str


def _ensure_generated_root() -> Path:
    """Return the generated-content root without touching the filesystem."""
    return GENERATED_ROOT


def _blank(bg: tuple[int, int, int] = (0, 0, 0)) -> Image.Image:
    return Image.new("RGB", (CANVAS_SIZE, CANVAS_SIZE), bg)


def _sync_save_png(image: Image.Image, path: Path) -> str:
    """Save one PNG. MUST run in an executor, never on the HA event loop."""
    image = image.convert("RGB").resize(
        (CANVAS_SIZE, CANVAS_SIZE), Image.Resampling.NEAREST
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, format="PNG", optimize=False)
    return str(path)


def _sync_save_png_sequence(
    images: list[Image.Image] | tuple[Image.Image, ...],
    directory: Path,
) -> tuple[str, ...]:
    """Save a numbered PNG sequence in one executor job."""
    directory.mkdir(parents=True, exist_ok=True)
    paths: list[str] = []
    for index, image in enumerate(images, start=1):
        path = directory / f"{index:03d}.png"
        _sync_save_png(image, path)
        paths.append(str(path))
    return tuple(paths)


def _draw_house() -> Image.Image:
    img = _blank((5, 5, 15))
    d = ImageDraw.Draw(img)
    d.rectangle((6, 12, 21, 24), fill=(130, 70, 35))
    d.polygon([(4, 13), (14, 4), (24, 13)], fill=(200, 50, 40))
    d.rectangle((11, 17, 16, 24), fill=(90, 50, 25))
    for x in (8, 17):
        d.rectangle((x, 15, x + 2, 17), fill=(255, 220, 120))
    return img


def _draw_coffee() -> Image.Image:
    img = _blank((20, 10, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((6, 11, 19, 20), radius=2, fill=(220, 220, 220))
    d.rectangle((7, 12, 18, 17), fill=(95, 52, 18))
    d.arc((17, 12, 23, 19), start=270, end=90, fill=(220, 220, 220), width=2)
    d.line((10, 8, 10, 4), fill=(220, 220, 220))
    d.line((14, 8, 14, 3), fill=(220, 220, 220))
    return img


def _draw_heart(bg=(0, 0, 0), heart=(255, 55, 95)) -> Image.Image:
    img = _blank(bg)
    d = ImageDraw.Draw(img)
    d.ellipse((6, 6, 14, 14), fill=heart)
    d.ellipse((13, 6, 21, 14), fill=heart)
    d.polygon([(5, 11), (14, 24), (23, 11)], fill=heart)
    return img


def _draw_cake() -> Image.Image:
    img = _blank((35, 5, 50))
    d = ImageDraw.Draw(img)
    d.rectangle((6, 14, 22, 22), fill=(255, 170, 210))
    d.rectangle((6, 12, 22, 15), fill=(255, 245, 245))
    for x in (9, 14, 19):
        d.rectangle((x, 8, x + 1, 12), fill=(255, 220, 120))
        d.polygon([(x, 7), (x + 1, 5), (x + 2, 7)], fill=(255, 130, 0))
    return img


def _draw_balloons() -> Image.Image:
    img = _blank((0, 10, 30))
    d = ImageDraw.Draw(img)
    colors = [(255, 60, 80), (60, 180, 255), (255, 200, 40)]
    centers = [(9, 9), (17, 8), (14, 14)]
    for (cx, cy), color in zip(centers, colors, strict=False):
        d.ellipse((cx - 4, cy - 5, cx + 4, cy + 5), fill=color)
        d.line((cx, cy + 5, cx - 1, 24), fill=(220, 220, 220))
    return img


def _draw_firework() -> Image.Image:
    img = _blank((0, 0, 20))
    d = ImageDraw.Draw(img)
    center = (14, 14)
    colors = [(255, 80, 80), (255, 220, 40), (80, 170, 255), (120, 255, 120)]
    for i, angle in enumerate(range(0, 360, 30)):
        rad = math.radians(angle)
        length = 9 if i % 2 == 0 else 6
        x = center[0] + int(math.cos(rad) * length)
        y = center[1] + int(math.sin(rad) * length)
        d.line((center[0], center[1], x, y), fill=colors[i % len(colors)], width=1)
    d.ellipse((12, 12, 16, 16), fill=(255, 255, 255))
    return img


def _draw_tree() -> Image.Image:
    img = _blank((5, 10, 30))
    d = ImageDraw.Draw(img)
    d.polygon([(14, 4), (7, 14), (11, 14), (6, 21), (22, 21), (17, 14), (21, 14)], fill=(30, 170, 70))
    d.rectangle((12, 21, 15, 25), fill=(120, 70, 25))
    d.ellipse((13, 2, 15, 4), fill=(255, 220, 80))
    for x, y, c in ((10, 11, (255, 60, 80)), (17, 11, (80, 180, 255)), (13, 16, (255, 220, 80)), (18, 17, (255, 80, 200))):
        d.ellipse((x, y, x + 2, y + 2), fill=c)
    return img


def _draw_pumpkin() -> Image.Image:
    img = _blank((10, 0, 20))
    d = ImageDraw.Draw(img)
    d.ellipse((6, 8, 22, 23), fill=(255, 120, 0))
    d.rectangle((13, 5, 15, 9), fill=(70, 170, 40))
    d.polygon([(10, 13), (12, 16), (8, 16)], fill=(0, 0, 0))
    d.polygon([(18, 13), (20, 16), (16, 16)], fill=(0, 0, 0))
    d.polygon([(10, 19), (14, 16), (18, 19), (14, 21)], fill=(0, 0, 0))
    return img


def _draw_flower() -> Image.Image:
    img = _blank((10, 20, 8))
    d = ImageDraw.Draw(img)
    for box in ((10, 5, 15, 10), (14, 9, 19, 14), (10, 13, 15, 18), (6, 9, 11, 14)):
        d.ellipse(box, fill=(255, 120, 200))
    d.ellipse((10, 9, 15, 14), fill=(255, 230, 90))
    d.line((12, 14, 12, 24), fill=(60, 180, 70), width=2)
    d.arc((8, 17, 14, 22), start=0, end=180, fill=(60, 180, 70), width=1)
    d.arc((10, 19, 16, 24), start=180, end=360, fill=(60, 180, 70), width=1)
    return img


def _draw_sun() -> Image.Image:
    img = _blank((10, 70, 120))
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, 20, 20), fill=(255, 210, 40))
    for angle in range(0, 360, 30):
        rad = math.radians(angle)
        x1 = 14 + int(math.cos(rad) * 8)
        y1 = 14 + int(math.sin(rad) * 8)
        x2 = 14 + int(math.cos(rad) * 12)
        y2 = 14 + int(math.sin(rad) * 12)
        d.line((x1, y1, x2, y2), fill=(255, 210, 40), width=1)
    return img


def _draw_leaf() -> Image.Image:
    img = _blank((35, 12, 0))
    d = ImageDraw.Draw(img)
    d.polygon([(14, 4), (20, 8), (22, 14), (18, 22), (12, 23), (8, 15), (10, 8)], fill=(230, 120, 20))
    d.line((10, 22, 18, 6), fill=(150, 70, 10), width=1)
    return img


def _draw_snowflake() -> Image.Image:
    img = _blank((0, 12, 40))
    d = ImageDraw.Draw(img)
    c = (14, 14)
    for dx, dy in ((0, -9), (0, 9), (-9, 0), (9, 0), (-7, -7), (7, 7), (-7, 7), (7, -7)):
        d.line((c[0], c[1], c[0] + dx, c[1] + dy), fill=(220, 240, 255), width=1)
    return img


def _draw_mona() -> Image.Image:
    img = _blank((60, 90, 40))
    d = ImageDraw.Draw(img)
    d.rectangle((8, 7, 20, 23), fill=(60, 30, 10))
    d.ellipse((9, 8, 19, 18), fill=(224, 190, 150))
    d.rectangle((11, 18, 17, 24), fill=(70, 50, 30))
    d.rectangle((6, 23, 22, 27), fill=(55, 30, 15))
    d.point((12, 12), fill=(0, 0, 0))
    d.point((16, 12), fill=(0, 0, 0))
    d.line((12, 16, 16, 16), fill=(120, 60, 50), width=1)
    return img


def _draw_pearl() -> Image.Image:
    img = _blank((8, 25, 35))
    d = ImageDraw.Draw(img)
    d.polygon([(9, 8), (19, 8), (22, 12), (19, 16), (9, 16), (6, 12)], fill=(200, 160, 50))
    d.ellipse((8, 10, 19, 22), fill=(230, 190, 150))
    d.ellipse((18, 19, 21, 22), fill=(240, 240, 255))
    d.point((12, 14), fill=(0, 0, 0))
    d.point((16, 14), fill=(0, 0, 0))
    return img


def _draw_einstein() -> Image.Image:
    img = _blank((15, 20, 40))
    d = ImageDraw.Draw(img)
    d.ellipse((7, 8, 20, 21), fill=(235, 205, 175))
    d.polygon([(5, 11), (8, 6), (12, 8), (16, 5), (20, 8), (23, 11), (23, 15), (5, 15)], fill=(235, 235, 235))
    d.point((11, 14), fill=(0, 0, 0))
    d.point((16, 14), fill=(0, 0, 0))
    d.line((10, 18, 17, 18), fill=(150, 70, 50), width=1)
    d.line((11, 16, 17, 16), fill=(255, 255, 255), width=1)
    return img


def _draw_marilyn() -> Image.Image:
    img = _blank((30, 8, 35))
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, 19, 20), fill=(240, 205, 170))
    d.polygon([(6, 12), (8, 5), (14, 4), (20, 6), (22, 12), (20, 10), (18, 8), (15, 7), (10, 8)], fill=(255, 220, 80))
    d.point((12, 14), fill=(0, 0, 0))
    d.point((16, 14), fill=(0, 0, 0))
    d.line((11, 18, 17, 18), fill=(220, 30, 70), width=1)
    return img


def _draw_doge() -> Image.Image:
    img = _blank((15, 18, 45))
    d = ImageDraw.Draw(img)
    d.polygon([(9, 8), (12, 4), (14, 8)], fill=(215, 170, 95))
    d.polygon([(14, 8), (17, 4), (20, 8)], fill=(215, 170, 95))
    d.ellipse((8, 8, 20, 21), fill=(225, 180, 100))
    d.ellipse((10, 14, 18, 21), fill=(240, 220, 180))
    d.point((12, 13), fill=(0, 0, 0))
    d.point((17, 14), fill=(0, 0, 0))
    d.point((14, 17), fill=(0, 0, 0))
    return img


def _draw_deal_with_it() -> Image.Image:
    img = _blank((25, 25, 25))
    d = ImageDraw.Draw(img)
    d.ellipse((7, 7, 20, 20), fill=(240, 200, 160))
    d.rectangle((8, 11, 12, 14), fill=(0, 0, 0))
    d.rectangle((15, 11, 19, 14), fill=(0, 0, 0))
    d.rectangle((12, 12, 15, 13), fill=(0, 0, 0))
    d.line((11, 17, 17, 17), fill=(120, 60, 45), width=1)
    return img


def _draw_stonks() -> Image.Image:
    img = _blank((0, 30, 20))
    d = ImageDraw.Draw(img)
    d.line((5, 21, 11, 14), fill=(255, 255, 255), width=2)
    d.line((11, 14, 16, 16), fill=(255, 255, 255), width=2)
    d.line((16, 16, 23, 8), fill=(255, 255, 255), width=2)
    d.polygon([(23, 8), (18, 8), (21, 12)], fill=(255, 255, 255))
    d.rectangle((3, 22, 6, 24), fill=(0, 160, 90))
    d.rectangle((8, 19, 11, 24), fill=(0, 160, 90))
    d.rectangle((13, 17, 16, 24), fill=(0, 160, 90))
    d.rectangle((18, 12, 21, 24), fill=(0, 160, 90))
    return img


def _anim_confetti() -> list[Image.Image]:
    frames = []
    palette = [(255, 70, 80), (255, 220, 50), (80, 200, 255), (120, 255, 120), (255, 90, 220)]
    for step in range(8):
        img = _blank((0, 0, 15))
        d = ImageDraw.Draw(img)
        for i in range(14):
            x = (i * 7 + step * 3) % 28
            y = (i * 11 + step * 5) % 28
            c = palette[(i + step) % len(palette)]
            d.rectangle((x, y, min(27, x + 1), min(27, y + 1)), fill=c)
        frames.append(img)
    return frames


def _anim_disco() -> list[Image.Image]:
    frames = []
    colors = [(255, 0, 120), (0, 220, 255), (140, 255, 0), (255, 190, 0)]
    for step in range(10):
        img = _blank((0, 0, 0))
        d = ImageDraw.Draw(img)
        for ring in range(5):
            color = colors[(step + ring) % len(colors)]
            box = (ring * 2, ring * 2, 27 - ring * 2, 27 - ring * 2)
            d.ellipse(box, outline=color)
        frames.append(img)
    return frames


def _anim_candles() -> list[Image.Image]:
    frames = []
    base = _draw_cake()
    flame_offsets = [0, 1, 0, -1, 0, 1]
    for off in flame_offsets:
        img = base.copy()
        d = ImageDraw.Draw(img)
        for x in (9, 14, 19):
            d.polygon([(x, 7), (x + 1, 4 + off), (x + 2, 7)], fill=(255, 150 + off * 10, 0))
        frames.append(img)
    return frames


def _anim_tree_twinkle() -> list[Image.Image]:
    frames = []
    lights = [(10, 11), (17, 11), (13, 16), (18, 17), (9, 17)]
    colors = [(255, 60, 80), (80, 180, 255), (255, 220, 80), (255, 80, 200), (120, 255, 150)]
    for step in range(8):
        img = _draw_tree()
        d = ImageDraw.Draw(img)
        for i, (x, y) in enumerate(lights):
            c = colors[(i + step) % len(colors)]
            size = 2 if (i + step) % 2 == 0 else 1
            d.ellipse((x, y, x + size, y + size), fill=c)
        frames.append(img)
    return frames


def _anim_fireworks() -> list[Image.Image]:
    frames = []
    centers = [(8, 9), (19, 10), (14, 18)]
    colors = [(255, 80, 80), (255, 220, 50), (80, 180, 255)]
    for step in range(8):
        img = _blank((0, 0, 20))
        d = ImageDraw.Draw(img)
        for idx, center in enumerate(centers):
            radius = 2 + ((step + idx) % 4) * 2
            color = colors[(idx + step) % len(colors)]
            for angle in range(0, 360, 45):
                rad = math.radians(angle)
                x = center[0] + int(math.cos(rad) * radius)
                y = center[1] + int(math.sin(rad) * radius)
                d.line((center[0], center[1], x, y), fill=color)
        frames.append(img)
    return frames


def _anim_snowfall() -> list[Image.Image]:
    frames = []
    flakes = [(4, 1), (9, 8), (14, 4), (20, 12), (24, 6), (16, 17)]
    for step in range(8):
        img = _blank((0, 12, 40))
        d = ImageDraw.Draw(img)
        for x, y in flakes:
            yy = (y + step * 3) % 28
            d.point((x, yy), fill=(220, 240, 255))
            if yy > 0:
                d.point((x, yy - 1), fill=(150, 180, 220))
        frames.append(img)
    return frames


def _anim_leaves() -> list[Image.Image]:
    frames = []
    leaves = [((5, 2), (230, 120, 20)), ((14, 7), (200, 60, 10)), ((21, 1), (255, 180, 0))]
    for step in range(8):
        img = _blank((35, 12, 0))
        d = ImageDraw.Draw(img)
        for index, ((x, y), color) in enumerate(leaves):
            xx = (x + step + index * 2) % 28
            yy = (y + step * 2 + index * 3) % 28
            d.polygon([(xx, yy), (xx + 2, yy + 1), (xx + 1, yy + 3), (xx - 1, yy + 2)], fill=color)
        frames.append(img)
    return frames


def _anim_heartbeat() -> list[Image.Image]:
    scales = [0.85, 1.0, 1.2, 1.0, 0.85, 1.0]
    frames = []
    for scale in scales:
        img = _blank((0, 0, 0))
        d = ImageDraw.Draw(img)
        left = 10 - int(4 * scale)
        top = 7 - int(2 * scale)
        right = 10 + int(4 * scale)
        bottom = 7 + int(2 * scale) + 4
        d.ellipse((left, top, right, bottom), fill=(255, 55, 95))
        d.ellipse((18 - int(4 * scale), top, 18 + int(4 * scale), bottom), fill=(255, 55, 95))
        d.polygon([(6, 12), (14, 24), (22, 12)], fill=(255, 55, 95))
        frames.append(img)
    return frames


def _anim_equalizer() -> list[Image.Image]:
    patterns = [
        [5, 12, 8, 16, 10],
        [12, 6, 15, 8, 18],
        [8, 16, 10, 14, 7],
        [15, 9, 18, 7, 12],
    ]
    frames = []
    for pat in patterns:
        img = _blank((0, 0, 0))
        d = ImageDraw.Draw(img)
        for i, h in enumerate(pat):
            x0 = 4 + i * 4
            d.rectangle((x0, 24 - h, x0 + 2, 24), fill=(80 + i * 30, 160 + i * 15, 255 - i * 30))
        frames.append(img)
    return frames


def _anim_wink_face() -> list[Image.Image]:
    frames = []
    for step in range(6):
        img = _blank((25, 25, 25))
        d = ImageDraw.Draw(img)
        d.ellipse((7, 7, 20, 20), fill=(240, 200, 160))
        if step % 2 == 0:
            d.rectangle((8, 11, 12, 14), fill=(0, 0, 0))
        else:
            d.line((8, 13, 12, 13), fill=(0, 0, 0), width=1)
        d.rectangle((15, 11, 19, 14), fill=(0, 0, 0))
        d.rectangle((12, 12, 15, 13), fill=(0, 0, 0))
        d.line((11, 17, 17, 17), fill=(120, 60, 45), width=1)
        frames.append(img)
    return frames


STATIC_BUILDERS = {
    "home_cozy": _draw_house,
    "home_coffee": _draw_coffee,
    "home_heart": _draw_heart,
    "celebration_birthday": _draw_cake,
    "celebration_balloons": _draw_balloons,
    "party_neon_burst": _draw_firework,
    "holiday_christmas_tree": _draw_tree,
    "holiday_pumpkin": _draw_pumpkin,
    "holiday_firework": _draw_firework,
    "season_spring_flower": _draw_flower,
    "season_summer_sun": _draw_sun,
    "season_autumn_leaf": _draw_leaf,
    "season_winter_snowflake": _draw_snowflake,
    "portrait_mona_lisa": _draw_mona,
    "portrait_girl_with_pearl": _draw_pearl,
    "people_einstein": _draw_einstein,
    "people_marilyn": _draw_marilyn,
    "meme_dogeish": _draw_doge,
    "meme_deal_with_it": _draw_deal_with_it,
    "meme_stonks": _draw_stonks,
}

ANIMATION_BUILDERS = {
    "party_confetti": _anim_confetti,
    "party_disco": _anim_disco,
    "celebration_candles": _anim_candles,
    "holiday_tree_twinkle": _anim_tree_twinkle,
    "holiday_fireworks": _anim_fireworks,
    "season_snowfall": _anim_snowfall,
    "season_falling_leaves": _anim_leaves,
    "home_heartbeat": _anim_heartbeat,
    "party_equalizer": _anim_equalizer,
    "meme_wink": _anim_wink_face,
}

PRESETS: tuple[StudioPreset, ...] = (
    StudioPreset("home_cozy", "Cozy home", "home", False, "Warm house icon"),
    StudioPreset("home_coffee", "Coffee break", "home", False, "Cup of coffee"),
    StudioPreset("home_heart", "Love", "home", False, "Classic heart"),
    StudioPreset("celebration_birthday", "Birthday cake", "celebrations", False, "Cake with candles"),
    StudioPreset("celebration_balloons", "Balloons", "celebrations", False, "Colorful balloons"),
    StudioPreset("party_neon_burst", "Neon burst", "parties", False, "Neon firework burst"),
    StudioPreset("holiday_christmas_tree", "Christmas tree", "holidays", False, "Holiday tree"),
    StudioPreset("holiday_pumpkin", "Pumpkin", "holidays", False, "Halloween pumpkin"),
    StudioPreset("holiday_firework", "Holiday fireworks", "holidays", False, "Single fireworks icon"),
    StudioPreset("season_spring_flower", "Spring flower", "seasons", False, "Blooming flower"),
    StudioPreset("season_summer_sun", "Summer sun", "seasons", False, "Bright sun"),
    StudioPreset("season_autumn_leaf", "Autumn leaf", "seasons", False, "Orange leaf"),
    StudioPreset("season_winter_snowflake", "Winter snowflake", "seasons", False, "Snowflake"),
    StudioPreset("portrait_mona_lisa", "Mona Lisa", "famous portraits", False, "Stylized portrait"),
    StudioPreset("portrait_girl_with_pearl", "Girl with a Pearl Earring", "famous portraits", False, "Stylized portrait"),
    StudioPreset("people_einstein", "Einstein", "famous people", False, "Stylized portrait"),
    StudioPreset("people_marilyn", "Marilyn", "famous people", False, "Stylized portrait"),
    StudioPreset("meme_dogeish", "Doge-ish", "memes", False, "Doge-inspired face"),
    StudioPreset("meme_deal_with_it", "Deal with it", "memes", False, "Sunglasses face"),
    StudioPreset("meme_stonks", "Stonks", "memes", False, "Arrow up meme vibe"),
    StudioPreset("party_confetti", "Confetti", "parties", True, "Confetti animation"),
    StudioPreset("party_disco", "Disco", "parties", True, "Disco rings animation"),
    StudioPreset("celebration_candles", "Candles flicker", "celebrations", True, "Birthday candle flicker"),
    StudioPreset("holiday_tree_twinkle", "Twinkling tree", "holidays", True, "Christmas twinkle animation"),
    StudioPreset("holiday_fireworks", "Fireworks loop", "holidays", True, "Celebration fireworks animation"),
    StudioPreset("season_snowfall", "Snowfall", "seasons", True, "Winter falling snow"),
    StudioPreset("season_falling_leaves", "Falling leaves", "seasons", True, "Autumn animation"),
    StudioPreset("home_heartbeat", "Heartbeat", "home", True, "Pulsing heart"),
    StudioPreset("party_equalizer", "Equalizer", "parties", True, "Music equalizer animation"),
    StudioPreset("meme_wink", "Wink face", "memes", True, "Winking meme face"),
)

PRESET_LOOKUP = {preset.preset_id: preset for preset in PRESETS}


def list_presets() -> list[dict[str, Any]]:
    return [preset.__dict__.copy() for preset in PRESETS]


def _normalize_image_bytes(data: bytes) -> bytes:
    image = Image.open(BytesIO(data)).convert("RGB")
    image = image.resize((CANVAS_SIZE, CANVAS_SIZE), Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out, format="PNG", optimize=False)
    return out.getvalue()


def _sync_normalize_png_bytes(data: bytes) -> bytes:
    """Decode/resize a canvas PNG to canonical 28x28 RGB bytes off-loop."""
    with Image.open(BytesIO(data)) as source:
        image = source.convert("RGB")
    image = image.resize(
        (CANVAS_SIZE, CANVAS_SIZE), Image.Resampling.LANCZOS
    )
    output = BytesIO()
    image.save(output, format="PNG", compress_level=0, optimize=False)
    return output.getvalue()


def _sync_black_png_bytes() -> bytes:
    """Return a canonical black 28x28 PNG for an omitted Studio layer."""
    output = BytesIO()
    _blank().save(output, format="PNG", compress_level=0, optimize=False)
    return output.getvalue()


def _sync_write_normalized_png_bytes(data: bytes, path: Path) -> str:
    """Decode/resize/save PNG bytes entirely off the HA event loop."""
    normalized = _sync_normalize_png_bytes(data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(normalized)
    return str(path)


def _sync_write_canvas_animation(
    frames: list[str],
    directory: Path,
) -> tuple[str, ...]:
    """Decode data URLs and write a complete animation off the event loop."""
    directory.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for index, frame_data in enumerate(frames, start=1):
        blob = _decode_data_url(frame_data)
        path = directory / f"{index:03d}.png"
        _sync_write_normalized_png_bytes(blob, path)
        written.append(str(path))
    return tuple(written)


def _decode_data_url(data_url: str) -> bytes:
    if not isinstance(data_url, str) or "," not in data_url:
        raise ServiceValidationError("Expected a PNG data URL")
    try:
        _, encoded = data_url.split(",", 1)
        return base64.b64decode(encoded)
    except Exception as err:  # noqa: BLE001
        raise ServiceValidationError("Invalid PNG data URL") from err


def _sync_fit_media_frame(image: Image.Image, fit: str) -> Image.Image:
    """Normalize arbitrary artwork to the proven 28x28 A4 source canvas."""
    rgba = image.convert("RGBA")
    if fit == "stretch":
        fitted = rgba.resize((CANVAS_SIZE, CANVAS_SIZE), Image.Resampling.LANCZOS)
    elif fit == "cover":
        fitted = ImageOps.fit(
            rgba, (CANVAS_SIZE, CANVAS_SIZE), method=Image.Resampling.LANCZOS
        )
    elif fit == "contain":
        fitted = ImageOps.contain(
            rgba, (CANVAS_SIZE, CANVAS_SIZE), method=Image.Resampling.LANCZOS
        )
        canvas = Image.new("RGBA", (CANVAS_SIZE, CANVAS_SIZE), (0, 0, 0, 255))
        canvas.alpha_composite(
            fitted,
            ((CANVAS_SIZE - fitted.width) // 2, (CANVAS_SIZE - fitted.height) // 2),
        )
        fitted = canvas
    else:
        raise ServiceValidationError("fit must be contain, cover or stretch")
    background = Image.new("RGBA", fitted.size, (0, 0, 0, 255))
    background.alpha_composite(fitted)
    return background.convert("RGB")


def _sync_decode_media_bytes(
    data: bytes,
    fit: str,
    max_frames: int = 30,
) -> tuple[tuple[bytes, ...], dict[str, Any]]:
    """Decode a static image or animated image into canonical 28x28 PNG frames."""
    if not data:
        raise ServiceValidationError("Image file is empty")
    if len(data) > 2 * 1024 * 1024:
        raise ServiceValidationError("Image/GIF exceeds the Studio 2 MiB upload limit")
    try:
        with Image.open(BytesIO(data)) as source:
            source_format = str(source.format or "unknown").upper()
            source_size = [int(source.width), int(source.height)]
            source_frames = max(1, int(getattr(source, "n_frames", 1) or 1))
            upload_count = min(source_frames, max_frames)
            if upload_count == 1:
                indexes = [0]
            elif source_frames <= max_frames:
                indexes = list(range(source_frames))
            else:
                # Evenly sample long GIFs instead of silently taking only the
                # beginning. The H1270 animation path itself is already proven
                # and limited to 30 frames by this integration.
                indexes = [
                    round(i * (source_frames - 1) / (upload_count - 1))
                    for i in range(upload_count)
                ]
            frames: list[bytes] = []
            durations: list[int] = []
            for index in indexes:
                source.seek(index)
                frame = _sync_fit_media_frame(source.convert("RGBA"), fit)
                out = BytesIO()
                frame.save(out, format="PNG", compress_level=0, optimize=False)
                frames.append(out.getvalue())
                durations.append(int(source.info.get("duration", 0) or 0))
    except ServiceValidationError:
        raise
    except Exception as err:  # noqa: BLE001
        raise ServiceValidationError(f"Could not decode image/GIF: {err}") from err
    return tuple(frames), {
        "format": source_format,
        "source_size": source_size,
        "source_frame_count": source_frames,
        "uploaded_frame_count": len(frames),
        "frames_sampled": source_frames > len(frames),
        "source_durations_ms": durations,
        "timing_policy": "device_animation_cadence",
        "fit": fit,
    }


async def async_apply_media(
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    media_data_url: str,
    target_zone: str,
    name: str | None = None,
    fit: str = "contain",
    preblank: bool = True,
) -> dict[str, Any]:
    """Send a normal image or animated image/GIF through the verified A4 path."""
    if target_zone not in SUPPORTED_TARGET_ZONES:
        raise ServiceValidationError("target_zone must be main, background or both")
    blob = _decode_data_url(media_data_url)
    frames, metadata = await coordinator._hass.async_add_executor_job(
        _sync_decode_media_bytes, blob, fit, 30
    )
    label = f"Studio media {name or metadata['format']} -> {target_zone}"
    if len(frames) == 1:
        result = await coordinator.async_h1270_upload_static_bytes(
            device,
            png_bytes=frames[0],
            target_zone=target_zone,
            label=label,
            preblank=preblank,
        )
        media_kind = "static"
    else:
        result = await coordinator.async_h1270_upload_animation_bytes(
            device,
            pngs=frames,
            target_zone=target_zone,
            label=label,
            preblank=preblank,
        )
        media_kind = "animation"
    result["source"] = "studio_media"
    result["media_kind"] = media_kind
    result["media"] = metadata
    return result


def _service_split(service_name: str) -> tuple[str, str]:
    if "." not in service_name:
        raise ServiceValidationError(
            "ai_service must be in the form domain.service"
        )
    return tuple(service_name.split(".", 1))  # type: ignore[return-value]


def _collect_values(payload: Any) -> list[Any]:
    values: list[Any] = []
    if isinstance(payload, dict):
        for value in payload.values():
            values.append(value)
            values.extend(_collect_values(value))
    elif isinstance(payload, list):
        for value in payload:
            values.append(value)
            values.extend(_collect_values(value))
    return values


def _extract_path_or_url(payload: Any) -> tuple[str | None, str | None, str | None]:
    path_keys = {"path", "image_path", "file_path", "output_path", "filename"}
    b64_keys = {"png_base64", "image_base64", "b64_json", "base64", "image"}
    url_keys = {"url", "image_url", "href"}
    if isinstance(payload, str):
        if payload.startswith("http://") or payload.startswith("https://"):
            return None, None, payload
        if payload.startswith("/config/") or payload.startswith("/tmp/"):
            return payload, None, None
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key in path_keys and isinstance(value, str):
                return value, None, None
            if key in b64_keys and isinstance(value, str):
                return None, value, None
            if key in url_keys and isinstance(value, str):
                return None, None, value
        for value in payload.values():
            found = _extract_path_or_url(value)
            if any(found):
                return found
    if isinstance(payload, list):
        for value in payload:
            found = _extract_path_or_url(value)
            if any(found):
                return found
    return None, None, None


async def async_apply_preset(
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    preset_id: str,
    target_zone: str,
) -> dict[str, Any]:
    if target_zone not in SUPPORTED_TARGET_ZONES:
        raise ServiceValidationError("target_zone must be main, background or both")
    preset = PRESET_LOOKUP.get(preset_id)
    if preset is None:
        raise ServiceValidationError(f"Unknown H1270 preset {preset_id}")
    root = _ensure_generated_root() / "presets" / preset_id
    _LOGGER.info(
        "H1270 Studio applying preset id=%s name=%s animated=%s target=%s",
        preset_id,
        preset.name,
        preset.animated,
        target_zone,
    )
    if preset.animated:
        frames = ANIMATION_BUILDERS[preset_id]()
        anim_dir = root / uuid.uuid4().hex
        await coordinator._hass.async_add_executor_job(
            _sync_save_png_sequence, frames, anim_dir
        )
        result = await coordinator.async_h1270_upload_animation_directory(
            device,
            directory=str(anim_dir),
            target_zone=target_zone,
        )
    else:
        path = root / f"{uuid.uuid4().hex}.png"
        image = STATIC_BUILDERS[preset_id]()
        await coordinator._hass.async_add_executor_job(
            _sync_save_png, image, path
        )
        result = await coordinator.async_h1270_upload_static_file(
            device,
            path=str(path),
            aux_path=None,
            target_zone=target_zone,
        )
    result["preset_id"] = preset_id
    result["preset_name"] = preset.name
    _LOGGER.info(
        "H1270 Studio preset result id=%s success=%s target=%s error=%s",
        preset_id,
        result.get("success"),
        target_zone,
        result.get("error"),
    )
    return result


async def async_apply_canvas(
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    data_url: str,
    target_zone: str,
    name: str | None = None,
    preblank: bool = True,
) -> dict[str, Any]:
    if target_zone not in SUPPORTED_TARGET_ZONES:
        raise ServiceValidationError("target_zone must be main, background or both")
    blob = _decode_data_url(data_url)
    normalized = await coordinator._hass.async_add_executor_job(
        _sync_normalize_png_bytes, blob
    )
    result = await coordinator.async_h1270_upload_static_bytes(
        device,
        png_bytes=normalized,
        target_zone=target_zone,
        label=f"Studio canvas {name or 'drawing'} -> {target_zone}",
        preblank=preblank,
    )
    result["source"] = "canvas"
    result["live_update"] = not preblank
    if preblank:
        await coordinator.async_request_refresh()
    return result


async def async_apply_layers(
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    primary_data_url: str | None,
    aux_data_url: str | None,
    target_zone: str,
    primary_brightness: int = 100,
    aux_effect: int = 4,
    aux_speed: int = 76,
    aux_brightness: int = 100,
    aux_cycle_ms: int = 10_000,
    name: str | None = None,
    preblank: bool = True,
    progress_cb: Callable[[str, int, str, dict[str, Any] | None], None] | None = None,
) -> dict[str, Any]:
    """Apply the decoded H1270 PRIMARY + AUX A4 compositor.

    Both resources are always sent in one authenticated BLE-v2 transaction.
    Missing resources are encoded as black; black AUX pixels pass PRIMARY
    through while non-black AUX pixels replace PRIMARY at that coordinate.
    """
    if target_zone not in SUPPORTED_TARGET_ZONES:
        raise ServiceValidationError("target_zone must be main, background or both")
    if not primary_data_url and not aux_data_url:
        raise ServiceValidationError(
            "primary_data_url or aux_data_url is required"
        )

    async def normalize_or_black(data_url: str | None) -> bytes:
        if not data_url:
            return await coordinator._hass.async_add_executor_job(
                _sync_black_png_bytes
            )
        blob = _decode_data_url(data_url)
        return await coordinator._hass.async_add_executor_job(
            _sync_normalize_png_bytes, blob
        )

    if progress_cb:
        progress_cb("encode", 5, "Encoding PRIMARY + AUX canvas", None)
    primary_png, aux_png = await asyncio.gather(
        normalize_or_black(primary_data_url),
        normalize_or_black(aux_data_url),
    )
    if progress_cb:
        progress_cb("encoded", 12, "Canvas encoded", None)
    try:
        result = await coordinator.async_h1270_upload_layered_bytes(
            device,
            primary_png=primary_png,
            aux_png=aux_png,
            target_zone=target_zone,
            primary_brightness=int(primary_brightness),
            aux_effect=int(aux_effect),
            aux_speed=int(aux_speed),
            aux_brightness=int(aux_brightness),
            aux_cycle_ms=int(aux_cycle_ms),
            label=f"Studio layered {name or 'scene'} -> {target_zone}",
            preblank=preblank,
            progress_cb=progress_cb,
        )
    except (TypeError, ValueError) as err:
        raise ServiceValidationError(str(err)) from err
    result["source"] = "studio_layered_a4"
    result["live_update"] = not preblank
    if result.get("success"):
        if progress_cb:
            progress_cb(
                "complete",
                100,
                "Lamp acknowledged A4 resource and activation",
                {
                    "a4_ack_authenticated": bool(result.get("a4_ack_authenticated")),
                    "activation_ack_authenticated": bool(
                        result.get("activation_ack_authenticated")
                    ),
                },
            )
    elif progress_cb:
        progress_cb(
            "failed",
            int(result.get("progress_percent") or 0),
            str(result.get("error") or "Studio scene upload failed"),
            {"failed_stage": str(result.get("stage") or "unknown")},
        )
    if preblank:
        await coordinator.async_request_refresh()
    return result


async def async_apply_canvas_animation(
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    frames: list[str],
    target_zone: str,
    name: str | None = None,
) -> dict[str, Any]:
    if target_zone not in SUPPORTED_TARGET_ZONES:
        raise ServiceValidationError("target_zone must be main, background or both")
    if not frames or len(frames) > 30:
        raise ServiceValidationError("Canvas animation requires 1 to 30 frames")
    anim_dir = (
        _ensure_generated_root()
        / "canvas_animation"
        / f"{name or 'frames'}-{uuid.uuid4().hex}"
    )
    await coordinator._hass.async_add_executor_job(
        _sync_write_canvas_animation, frames, anim_dir
    )
    result = await coordinator.async_h1270_upload_animation_directory(
        device,
        directory=str(anim_dir),
        target_zone=target_zone,
    )
    result["source"] = "canvas_animation"
    return result



LLM_STATIC_MAX_COLORS = 16
LLM_ANIMATION_MAX_FRAMES = 12
_HEX_DIGITS = "0123456789ABCDEF"


def _extract_text_response(response: Any, mode: str) -> str:
    """Extract generated text from AI Task or Conversation response."""
    if mode == "ai_task":
        if isinstance(response, dict):
            value = response.get("data")
            if isinstance(value, str):
                return value
            if value is not None:
                return json.dumps(value)
    elif mode == "conversation":
        try:
            value = response["response"]["speech"]["plain"]["speech"]
        except (KeyError, TypeError):
            value = None
        if isinstance(value, str):
            return value

    if isinstance(response, str):
        return response
    if isinstance(response, dict):
        # Last-resort support for providers wrapping the text differently.
        for key in ("text", "content", "response", "result", "data"):
            value = response.get(key)
            if isinstance(value, str):
                return value
    raise HomeAssistantError("The selected LLM did not return text")


def _extract_json_object(text: str) -> dict[str, Any]:
    """Parse strict JSON, tolerating only an outer markdown/code wrapper."""
    value = text.strip()
    if value.startswith("```"):
        value = re.sub(r"^```(?:json)?\s*", "", value, flags=re.IGNORECASE)
        value = re.sub(r"\s*```$", "", value)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        start = value.find("{")
        end = value.rfind("}")
        if start < 0 or end <= start:
            raise ServiceValidationError(
                "LLM response does not contain a JSON object"
            )
        try:
            parsed = json.loads(value[start : end + 1])
        except json.JSONDecodeError as err:
            raise ServiceValidationError(
                f"LLM returned invalid JSON: {err}"
            ) from err
    if not isinstance(parsed, dict):
        raise ServiceValidationError("LLM response must be a JSON object")
    return parsed


def _validate_palette(raw: Any) -> list[tuple[int, int, int]]:
    if not isinstance(raw, list) or not 2 <= len(raw) <= LLM_STATIC_MAX_COLORS:
        raise ServiceValidationError(
            "LLM palette must contain 2 to 16 RGB hex colors"
        )
    palette: list[tuple[int, int, int]] = []
    for value in raw:
        if not isinstance(value, str):
            raise ServiceValidationError("Palette values must be RGB hex strings")
        color = value.strip().lstrip("#").upper()
        if not re.fullmatch(r"[0-9A-F]{6}", color):
            raise ServiceValidationError(
                f"Invalid RGB palette color {value!r}"
            )
        palette.append(
            (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))
        )
    return palette


def _coerce_palette(raw: Any) -> list[tuple[int, int, int]]:
    """Accept JSON arrays or compact comma/space separated palettes."""
    if isinstance(raw, str):
        value = raw.strip()
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            parsed = [
                item for item in re.split(r"[\\s,;|]+", value)
                if item
            ]
        raw = parsed
    return _validate_palette(raw)


def _coerce_rows(raw: Any) -> list[Any]:
    """Accept row arrays, JSON strings, or newline-separated structured text."""
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, str):
        raise ServiceValidationError("LLM rows must be text or a list")
    value = raw.strip()
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, list):
        return parsed
    lines=[]
    for line in value.splitlines():
        line=line.strip()
        if not line:
            continue
        line=re.sub(r"^(?:row\\s*)?\\d+\\s*[:.)-]\\s*","",line,flags=re.I)
        line=line.strip("`[] ")
        if line:
            lines.append(line)
    if len(lines)==1 and '|' in lines[0]:
        lines=[part.strip() for part in lines[0].split('|') if part.strip()]
    return lines


def _normalize_row(row: Any, palette_size: int) -> tuple[str, bool]:
    """Repair common LLM formatting errors without accepting arbitrary data."""
    repaired=False
    if isinstance(row,list):
        chars=[]
        for value in row:
            if isinstance(value,int):
                chars.append(format(max(0,min(15,value)),'X'))
            else:
                token=str(value).strip().upper().lstrip('#')
                chars.append(token[0] if token else '0')
        value=''.join(chars)
        repaired=True
    else:
        value=str(row).strip().upper()
        # Remove harmless formatting separators/quotes/spaces.
        cleaned=re.sub(r"[\\s,;_'\"`\\[\\]]+","",value)
        repaired = cleaned != value
        value=cleaned

    # Models commonly miss one/two cells. Pad with background or crop instead
    # of failing the whole request. The metadata reports that repair happened.
    if len(value)<CANVAS_SIZE:
        value=value.ljust(CANVAS_SIZE,'0')
        repaired=True
    elif len(value)>CANVAS_SIZE:
        value=value[:CANVAS_SIZE]
        repaired=True

    for char in value:
        if char not in _HEX_DIGITS:
            raise ServiceValidationError(
                f"LLM row contains invalid palette index {char!r}"
            )
        if int(char,16)>=palette_size:
            raise ServiceValidationError(
                f"LLM row references palette index {int(char,16)}, "
                f"but palette has only {palette_size} colors"
            )
    return value,repaired


def _rows_to_image(
    rows: Any,
    palette: list[tuple[int,int,int]],
) -> tuple[Image.Image, int]:
    rows=_coerce_rows(rows)
    repairs=0
    if len(rows)<CANVAS_SIZE:
        missing = CANVAS_SIZE - len(rows)
        rows=list(rows)+['0'*CANVAS_SIZE]*missing
        repairs += missing
    elif len(rows)>CANVAS_SIZE:
        rows=list(rows[:CANVAS_SIZE])
        repairs += 1

    image=Image.new('RGB',(CANVAS_SIZE,CANVAS_SIZE),(0,0,0))
    pixels=image.load()
    for y,row in enumerate(rows):
        normalized,repaired=_normalize_row(row,len(palette))
        if repaired:
            repairs += 1
        for x,char in enumerate(normalized):
            pixels[x,y]=palette[int(char,16)]
    return image,repairs

def _parse_llm_payload(
    payload: Any,
    *,
    animated: bool,
    expected_frame_count: int,
) -> tuple[list[Image.Image], dict[str, Any]]:
    """Parse structured AI Task data or legacy Conversation JSON."""
    if isinstance(payload,str):
        payload=_extract_json_object(payload)
    if not isinstance(payload,dict):
        raise ServiceValidationError("LLM response must be structured data")

    palette=_coerce_palette(payload.get('palette'))
    repairs=0
    frames=[]

    if animated:
        raw_frames=payload.get('frames')
        if isinstance(raw_frames,list):
            frame_values=[
                frame.get('rows') if isinstance(frame,dict) else frame
                for frame in raw_frames
            ]
        else:
            frame_values=[
                payload.get(f'frame_{index:02d}')
                for index in range(1,expected_frame_count+1)
            ]
            frame_values=[value for value in frame_values if value is not None]
        if not frame_values:
            raise ServiceValidationError('LLM returned no animation frames')
        # Repair a small frame-count miss by repeating/cropping the last frame.
        while len(frame_values)<expected_frame_count:
            frame_values.append(frame_values[-1])
            repairs += 1
        if len(frame_values)>expected_frame_count:
            frame_values=frame_values[:expected_frame_count]
            repairs += 1
        for frame_value in frame_values:
            image,frame_repairs=_rows_to_image(frame_value,palette)
            frames.append(image)
            repairs += frame_repairs
    else:
        rows=payload.get('rows')
        if rows is None:
            rows=payload.get('pixel_rows')
        image,row_repairs=_rows_to_image(rows,palette)
        frames=[image]
        repairs += row_repairs

    metadata={
        'title':str(payload.get('title') or ''),
        'description':str(payload.get('description') or ''),
        'palette':['#{:02X}{:02X}{:02X}'.format(*color) for color in palette],
        'frame_count':len(frames),
        'auto_repairs':repairs,
    }
    return frames,metadata


def _llm_structure(*, animated: bool, frame_count: int) -> dict[str,Any]:
    """HA AI Task structured-output schema for reliable pixel generation."""
    structure={
        'title':{
            'description':'Short title for the pixel artwork',
            'required':True,
            'selector':{'text':{}},
        },
        'description':{
            'description':'One short sentence describing the artwork',
            'required':False,
            'selector':{'text':{}},
        },
        'palette':{
            'description':(
                '2 to 16 RGB colors as six-digit hexadecimal values, '
                'comma separated, for example 000000,FF0000,FFFFFF'
            ),
            'required':True,
            'selector':{'text':{}},
        },
    }
    row_description=(
        'Exactly 28 lines. Each line contains exactly 28 hexadecimal palette '
        'indexes 0-F and no prose. Index 0 should be background.'
    )
    if animated:
        for index in range(1,frame_count+1):
            structure[f'frame_{index:02d}']={
                'description':f'Animation frame {index}. {row_description}',
                'required':True,
                'selector':{'text':{'multiline':True}},
            }
    else:
        structure['rows']={
            'description':row_description,
            'required':True,
            'selector':{'text':{'multiline':True}},
        }
    return structure

def _llm_instructions(
    prompt: str,
    *,
    animated: bool,
    frame_count: int,
    correction: str | None = None,
) -> str:
    """Build compact instructions optimized for structured or JSON LLM output."""
    base=f"""
Create recognizable low-resolution pixel art for a Govee H1270 ceiling lamp.
The logical canvas is exactly 28x28. The physical lamp is a round 616-pixel
mask, so keep the important subject centered, large, bold, high-contrast, and
away from the extreme corners. Avoid tiny text and fine details.

Use 2..16 palette colors. Palette entries are six-digit RGB hex values.
Pixel rows use one hexadecimal palette index per pixel (0-F). Index 0 should
normally be the dark/background color.

User request: {prompt.strip()}
""".strip()
    if animated:
        base += f"""

Generate exactly {frame_count} coherent animation frames using one shared
palette. Adjacent frames must change smoothly. Keep the subject recognizable
in every frame and use actual motion rather than random unrelated images.
"""
    else:
        base += "\nGenerate one static 28x28 composition."
    if correction:
        base += f"""

Your previous response needed correction: {correction}
Regenerate the complete artwork. Check every row and palette index carefully.
"""
    base += "\nReturn only the requested structured fields/data; no commentary."
    return base


COMPACT_SPRITE_SIZE = 7
COMPACT_SPRITE_PIXELS = COMPACT_SPRITE_SIZE * COMPACT_SPRITE_SIZE
COMPACT_LLM_MAX_COLORS = 8
COMPACT_MOTIONS = {
    "pulse",
    "bounce",
    "sway",
    "blink",
    "spin",
    "float",
    "rainbow",
}


def _compact_llm_structure(*, animated: bool) -> dict[str, Any]:
    """Very small AI Task schema that local LLMs can finish reliably."""
    structure: dict[str, Any] = {
        "palette": {
            "description": (
                "2 to 8 RGB colors as six-digit hex values separated by commas. "
                "Example: 000000,FFD700,FFFFFF"
            ),
            "required": True,
            "selector": {"text": {}},
        },
        "sprite": {
            "description": (
                "Exactly 49 hexadecimal palette indexes, no spaces or punctuation. "
                "They are a 7x7 sprite in row-major order. Center the visible subject "
                "around the middle cell (3,3), with balanced background margins."
            ),
            "required": True,
            "selector": {"text": {}},
        },
    }
    if animated:
        structure["motion"] = {
            "description": (
                "One word: pulse, bounce, sway, blink, spin, float or rainbow"
            ),
            "required": True,
            "selector": {"text": {}},
        }
    return structure


def _compact_llm_instructions(
    prompt: str,
    *,
    animated: bool,
    correction: str | None = None,
) -> str:
    """Prompt optimized for low-token local models such as Ollama."""
    text = f"""
Create a recognizable 7x7 pixel-art sprite for this request:

{prompt.strip()}

The Govee H1270 integration will upscale the 7x7 sprite to the real 28x28 lamp
canvas.

CENTERING IS IMPORTANT:
- center the visible subject horizontally and vertically in the 7x7 grid
- keep the subject's visual center near cell (3,3)
- leave balanced empty/background space on opposite sides whenever possible
- do not place the subject against one edge unless the user explicitly asks
- make the subject large, iconic and easy to recognize

Use 2 to 8 colors only.

palette:
- comma-separated six-digit RGB hex colors
- first color should normally be the background

sprite:
- exactly 49 hexadecimal palette indexes
- indexes are row-major for a 7x7 image
- no spaces, commas, brackets, quotes or line breaks inside sprite
- only use indexes that exist in the palette
""".strip()
    if animated:
        text += """

motion must be exactly one of:
pulse, bounce, sway, blink, spin, float, rainbow

Choose the motion that best matches the subject.
"""
    if correction:
        text += f"""

Previous attempt problem: {correction}
Return a complete corrected result.
"""
    text += "\nKeep the response extremely short. No explanation."
    return text


def _compact_plaintext_request(
    prompt: str,
    *,
    animated: bool,
    correction: str | None = None,
) -> str:
    """Fallback format requiring no JSON parser in the provider."""
    base = _compact_llm_instructions(
        prompt,
        animated=animated,
        correction=correction,
    )
    if animated:
        return (
            base
            + "\nReturn exactly one line:\n"
            "PALETTE=000000,FFD700,FFFFFF;"
            "SPRITE=0000000000000000000000000000000000000000000000000;"
            "MOTION=pulse"
        )
    return (
        base
        + "\nReturn exactly one line:\n"
        "PALETTE=000000,FFD700,FFFFFF;"
        "SPRITE=0000000000000000000000000000000000000000000000000"
    )


def _parse_compact_plaintext(text: str) -> dict[str, Any]:
    """Parse the provider-independent one-line compact fallback."""
    value = str(text).strip()
    # Tolerate markdown wrappers but not arbitrary prose.
    value = re.sub(r"^```(?:text|json)?\s*", "", value, flags=re.I)
    value = re.sub(r"\s*```$", "", value)

    result: dict[str, Any] = {}
    for key in ("PALETTE", "SPRITE", "MOTION"):
        match = re.search(
            rf"(?:^|[;\n])\s*{key}\s*=\s*([^;\n]+)",
            value,
            flags=re.I,
        )
        if match:
            result[key.lower()] = match.group(1).strip()

    # Last-resort extraction from JSON-ish provider output.
    if "palette" not in result:
        match = re.search(
            r'["\']?palette["\']?\s*[:=]\s*["\']?([^"\'}\n]+)',
            value,
            flags=re.I,
        )
        if match:
            result["palette"] = match.group(1).strip()
    if "sprite" not in result:
        match = re.search(
            r'["\']?sprite["\']?\s*[:=]\s*["\']?([0-9A-Fa-f\s,]+)',
            value,
            flags=re.I,
        )
        if match:
            result["sprite"] = match.group(1).strip()
    if "motion" not in result:
        match = re.search(
            r'["\']?motion["\']?\s*[:=]\s*["\']?([A-Za-z]+)',
            value,
            flags=re.I,
        )
        if match:
            result["motion"] = match.group(1).strip()
    return result


def _compact_palette(raw: Any) -> list[tuple[int, int, int]]:
    """Parse and normalize the tiny compact palette."""
    if isinstance(raw, list):
        items = raw
    else:
        value = str(raw or "").strip()
        items = [
            item for item in re.split(r"[\s,;|]+", value)
            if item
        ]

    normalized: list[str] = []
    for item in items:
        token = str(item).strip().lstrip("#").upper()
        if re.fullmatch(r"[0-9A-F]{6}", token):
            normalized.append(token)

    if len(normalized) < 2:
        raise ServiceValidationError(
            "compact LLM palette must contain at least 2 RGB colors"
        )
    normalized = normalized[:COMPACT_LLM_MAX_COLORS]

    return [
        (
            int(token[0:2], 16),
            int(token[2:4], 16),
            int(token[4:6], 16),
        )
        for token in normalized
    ]


def _compact_sprite_string(
    raw: Any,
    palette_size: int,
) -> tuple[str, int]:
    """Repair common local-LLM sprite formatting/truncation mistakes."""
    repairs = 0

    if isinstance(raw, list):
        value = "".join(str(item) for item in raw)
        repairs += 1
    else:
        value = str(raw or "")

    cleaned = re.sub(r"[^0-9A-Fa-f]", "", value).upper()
    if cleaned != value.strip().upper():
        repairs += 1

    # Compact mode is intentionally forgiving because a local model losing one
    # or two trailing characters should not kill the whole lamp request.
    if len(cleaned) < COMPACT_SPRITE_PIXELS:
        cleaned = cleaned.ljust(COMPACT_SPRITE_PIXELS, "0")
        repairs += 1
    elif len(cleaned) > COMPACT_SPRITE_PIXELS:
        cleaned = cleaned[:COMPACT_SPRITE_PIXELS]
        repairs += 1

    repaired_chars: list[str] = []
    for char in cleaned:
        index = int(char, 16)
        if index >= palette_size:
            repaired_chars.append("0")
            repairs += 1
        else:
            repaired_chars.append(char)
    return "".join(repaired_chars), repairs



def _center_compact_sprite(
    sprite: str,
    *,
    background_index: int = 0,
) -> tuple[str, tuple[int, int], int]:
    """Center the non-background 7x7 sprite bounding box locally.

    Ollama is asked to center the subject, but this deterministic post-process
    corrects small model placement errors before the sprite is upscaled.
    """
    size = COMPACT_SPRITE_SIZE
    background = format(background_index, "X")
    grid = [
        list(sprite[row * size : (row + 1) * size])
        for row in range(size)
    ]

    active: list[tuple[int, int]] = []
    for y in range(size):
        for x in range(size):
            if grid[y][x] != background:
                active.append((x, y))

    # Empty/all-background result has nothing to center.
    if not active:
        return sprite, (0, 0), 0

    min_x = min(x for x, _ in active)
    max_x = max(x for x, _ in active)
    min_y = min(y for _, y in active)
    max_y = max(y for _, y in active)

    box_width = max_x - min_x + 1
    box_height = max_y - min_y + 1

    target_min_x = (size - box_width) // 2
    target_min_y = (size - box_height) // 2

    dx = target_min_x - min_x
    dy = target_min_y - min_y

    if dx == 0 and dy == 0:
        return sprite, (0, 0), 0

    centered = [
        [background for _ in range(size)]
        for _ in range(size)
    ]
    moved = 0
    for x, y in active:
        nx = x + dx
        ny = y + dy
        if 0 <= nx < size and 0 <= ny < size:
            centered[ny][nx] = grid[y][x]
            moved += 1

    return (
        "".join("".join(row) for row in centered),
        (dx, dy),
        moved,
    )

def _compact_sprite_image(
    sprite: str,
    palette: list[tuple[int, int, int]],
) -> Image.Image:
    """Upscale the 7x7 semantic sprite exactly 4x to the 28x28 H1270 canvas."""
    small = Image.new(
        "RGB",
        (COMPACT_SPRITE_SIZE, COMPACT_SPRITE_SIZE),
        palette[0],
    )
    pixels = small.load()
    for index, char in enumerate(sprite):
        x = index % COMPACT_SPRITE_SIZE
        y = index // COMPACT_SPRITE_SIZE
        pixels[x, y] = palette[int(char, 16)]
    return small.resize(
        (CANVAS_SIZE, CANVAS_SIZE),
        Image.Resampling.NEAREST,
    )


def _compact_animated_frames(
    base: Image.Image,
    *,
    motion: str,
    frame_count: int,
) -> list[Image.Image]:
    """Generate animation locally so the LLM only has to describe one sprite."""
    motion = str(motion or "pulse").strip().lower()
    if motion not in COMPACT_MOTIONS:
        motion = "pulse"

    frame_count = max(2, min(LLM_ANIMATION_MAX_FRAMES, frame_count))
    background = base.getpixel((0, 0))
    frames: list[Image.Image] = []

    for index in range(frame_count):
        phase = index / frame_count
        frame = Image.new("RGB", (CANVAS_SIZE, CANVAS_SIZE), background)

        if motion == "pulse":
            scale = 0.78 + 0.22 * (
                0.5 + 0.5 * math.sin(phase * math.tau)
            )
            size = max(8, round(CANVAS_SIZE * scale))
            sprite = base.resize(
                (size, size),
                Image.Resampling.NEAREST,
            )
            offset = (CANVAS_SIZE - size) // 2
            frame.paste(sprite, (offset, offset))

        elif motion == "bounce":
            offset_y = round(
                3 * math.sin(phase * math.tau)
            )
            frame.paste(base, (0, offset_y))

        elif motion == "sway":
            offset_x = round(
                3 * math.sin(phase * math.tau)
            )
            frame.paste(base, (offset_x, 0))

        elif motion == "float":
            offset_x = round(
                2 * math.sin(phase * math.tau)
            )
            offset_y = round(
                2 * math.cos(phase * math.tau)
            )
            frame.paste(base, (offset_x, offset_y))

        elif motion == "blink":
            if index % 2 == 0:
                frame.paste(base, (0, 0))
            else:
                dimmed = base.point(
                    lambda value: round(value * 0.18)
                )
                frame.paste(dimmed, (0, 0))

        elif motion == "spin":
            angle = round(phase * 360)
            rotated = base.rotate(
                angle,
                resample=Image.Resampling.NEAREST,
                expand=False,
                fillcolor=background,
            )
            frame.paste(rotated, (0, 0))

        elif motion == "rainbow":
            hsv = base.convert("HSV")
            h, s, v = hsv.split()
            shift = round(255 * phase)
            h = h.point(lambda value, shift=shift: (value + shift) % 256)
            colored = Image.merge("HSV", (h, s, v)).convert("RGB")
            frame.paste(colored, (0, 0))

        else:
            frame.paste(base, (0, 0))

        frames.append(frame)

    return frames


def _parse_compact_llm_payload(
    payload: Any,
    *,
    animated: bool,
    frame_count: int,
) -> tuple[list[Image.Image], dict[str, Any]]:
    """Parse tiny structured/plain payload and render actual 28x28 artwork."""
    if isinstance(payload, str):
        payload = _parse_compact_plaintext(payload)
    if not isinstance(payload, dict):
        raise ServiceValidationError(
            "compact LLM response must contain palette and sprite"
        )

    palette = _compact_palette(payload.get("palette"))
    sprite, repairs = _compact_sprite_string(
        payload.get("sprite"),
        len(palette),
    )
    sprite, center_shift, centered_pixels = _center_compact_sprite(
        sprite,
        background_index=0,
    )
    base = _compact_sprite_image(sprite, palette)

    motion = str(payload.get("motion") or "pulse").strip().lower()
    if animated:
        frames = _compact_animated_frames(
            base,
            motion=motion,
            frame_count=frame_count,
        )
    else:
        frames = [base]
        motion = "static"

    return frames, {
        "generation_mode": "compact_sprite_7x7",
        "source_resolution": "7x7",
        "output_resolution": "28x28",
        "palette": [
            "#{:02X}{:02X}{:02X}".format(*color)
            for color in palette
        ],
        "sprite": sprite,
        "motion": motion,
        "frame_count": len(frames),
        "auto_repairs": repairs,
        "centered": True,
        "center_shift": {
            "x": center_shift[0],
            "y": center_shift[1],
        },
        "centered_pixels": centered_pixels,
    }

def list_llm_entities(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Return AI Task / conversation entities with usable feature flags."""
    entities: list[dict[str, Any]] = []
    for state in hass.states.async_all():
        domain = state.entity_id.split(".", 1)[0]
        if domain not in ("ai_task", "conversation"):
            continue
        name = str(state.attributes.get("friendly_name") or state.entity_id)
        try:
            supported_features = int(state.attributes.get("supported_features", 0) or 0)
        except (TypeError, ValueError):
            supported_features = 0
        entities.append(
            {
                "entity_id": state.entity_id,
                "name": name,
                "kind": domain,
                "supported_features": supported_features,
                "supports_generate_data": (
                    domain == "conversation"
                    or bool(supported_features & 1)
                    or supported_features == 0
                ),
                "supports_generate_image": (
                    domain == "ai_task" and bool(supported_features & 4)
                ),
            }
        )
    return sorted(entities, key=lambda item: (item["kind"], item["name"].lower()))



async def _async_call_text_llm(
    hass: HomeAssistant,
    *,
    llm_entity: str | None,
    prompt: str,
    animated: bool,
    frame_count: int,
    correction: str | None,
) -> tuple[Any, str, str]:
    """Use a tiny output protocol that Ollama/local models can finish."""
    selected = (llm_entity or "auto").strip()
    structure = _compact_llm_structure(animated=animated)
    structured_instructions = _compact_llm_instructions(
        prompt,
        animated=animated,
        correction=correction,
    )
    plain_instructions = _compact_plaintext_request(
        prompt,
        animated=animated,
        correction=correction,
    )

    async def call_ai_task_structured(
        entity_id: str | None,
    ) -> tuple[Any, str, str]:
        data: dict[str, Any] = {
            "task_name": "Govee H1270 compact pixel art",
            "instructions": structured_instructions,
            "structure": structure,
        }
        if entity_id:
            data["entity_id"] = entity_id
        response = await hass.services.async_call(
            "ai_task",
            "generate_data",
            data,
            blocking=True,
            return_response=True,
        )
        if not isinstance(response, dict) or "data" not in response:
            raise HomeAssistantError(
                "AI Task returned no structured compact data"
            )
        return (
            response["data"],
            entity_id or "preferred AI Task",
            "structured_compact",
        )

    async def call_ai_task_plain(
        entity_id: str | None,
    ) -> tuple[Any, str, str]:
        data: dict[str, Any] = {
            "task_name": "Govee H1270 compact pixel art",
            "instructions": plain_instructions,
        }
        if entity_id:
            data["entity_id"] = entity_id
        response = await hass.services.async_call(
            "ai_task",
            "generate_data",
            data,
            blocking=True,
            return_response=True,
        )
        text = _extract_text_response(response, "ai_task")
        return (
            text,
            entity_id or "preferred AI Task",
            "plaintext_compact",
        )

    async def ai_task_with_fallback(
        entity_id: str | None,
    ) -> tuple[Any, str, str]:
        try:
            return await call_ai_task_structured(entity_id)
        except Exception as err:
            _LOGGER.warning(
                "H1270 LLM structured compact call failed for %s: %r; "
                "retrying same AI Task without structured output",
                entity_id or "preferred AI Task",
                err,
            )
        return await call_ai_task_plain(entity_id)

    if selected in ("", "auto", "preferred"):
        if hass.services.has_service("ai_task", "generate_data"):
            try:
                return await ai_task_with_fallback(None)
            except Exception as err:
                _LOGGER.warning(
                    "H1270 preferred AI Task failed in structured and plain "
                    "compact modes: %r; trying conversation fallback",
                    err,
                )

        candidates = [
            item
            for item in list_llm_entities(hass)
            if item["kind"] == "conversation"
            and item["entity_id"] != "conversation.home_assistant"
        ]
        if not candidates:
            raise HomeAssistantError(
                "No working AI Task or LLM conversation entity is available"
            )
        selected = candidates[0]["entity_id"]

    if selected.startswith("ai_task."):
        if not hass.services.has_service("ai_task", "generate_data"):
            raise HomeAssistantError(
                "ai_task.generate_data is not available"
            )
        return await ai_task_with_fallback(selected)

    if selected.startswith("conversation."):
        if not hass.services.has_service("conversation", "process"):
            raise HomeAssistantError(
                "conversation.process is not available"
            )
        response = await hass.services.async_call(
            "conversation",
            "process",
            {
                "agent_id": selected,
                "text": plain_instructions,
            },
            blocking=True,
            return_response=True,
        )
        return (
            _extract_text_response(response, "conversation"),
            selected,
            "conversation_compact",
        )

    raise ServiceValidationError(
        "llm_entity must be an ai_task.* or conversation.* entity"
    )



async def async_generate_llm_art(
    hass: HomeAssistant,
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    prompt: str,
    llm_entity: str | None,
    target_zone: str,
    animated: bool = False,
    frame_count: int = 6,
) -> dict[str, Any]:
    """Generate robust local-LLM pixel art using a tiny 7x7 semantic program."""
    if target_zone not in SUPPORTED_TARGET_ZONES:
        raise ServiceValidationError(
            "target_zone must be main, background or both"
        )
    prompt = prompt.strip()
    if not prompt:
        raise ServiceValidationError("prompt is required")

    frame_count = max(
        2,
        min(LLM_ANIMATION_MAX_FRAMES, int(frame_count)),
    )
    correction: str | None = None
    last_error: Exception | None = None
    frames: list[Image.Image] | None = None
    metadata: dict[str, Any] | None = None
    provider = "unknown"
    provider_mode = "unknown"

    for attempt in range(1, 4):
        try:
            payload, provider, provider_mode = (
                await _async_call_text_llm(
                    hass,
                    llm_entity=llm_entity,
                    prompt=prompt,
                    animated=animated,
                    frame_count=frame_count,
                    correction=correction,
                )
            )
            frames, metadata = _parse_compact_llm_payload(
                payload,
                animated=animated,
                frame_count=frame_count,
            )
            metadata["attempts"] = attempt
            metadata["provider_mode"] = provider_mode
            break

        except Exception as err:
            last_error = err
            correction = str(err) or type(err).__name__
            _LOGGER.warning(
                "H1270 compact LLM generation failed attempt=%d/3 "
                "provider=%s mode=%s type=%s error=%r",
                attempt,
                provider,
                provider_mode,
                type(err).__name__,
                err,
            )

    if frames is None or metadata is None:
        raise ServiceValidationError(
            "LLM pixel generation failed after 3 attempts: "
            f"{last_error!r}"
        )

    generated = (
        _ensure_generated_root()
        / "llm"
        / uuid.uuid4().hex
    )

    if animated:
        await coordinator._hass.async_add_executor_job(
            _sync_save_png_sequence,
            frames,
            generated,
        )
        result = (
            await coordinator.async_h1270_upload_animation_directory(
                device,
                directory=str(generated),
                target_zone=target_zone,
            )
        )
    else:
        path = generated / "image.png"
        await coordinator._hass.async_add_executor_job(
            _sync_save_png,
            frames[0],
            path,
        )
        result = await coordinator.async_h1270_upload_static_file(
            device,
            path=str(path),
            aux_path=None,
            target_zone=target_zone,
        )

    result.update(
        {
            "source": "llm_compact_pixel_program",
            "llm_entity": provider,
            "prompt": prompt,
            "animated": animated,
            "generated_frame_count": len(frames),
            "generated_art": metadata,
        }
    )
    return result


def _parse_strip_colors(values: Any) -> tuple[tuple[int, int, int], ...]:
    if not isinstance(values, list) or len(values) != 12:
        raise ServiceValidationError(
            "strip_colors must contain exactly 12 RGB hex colors"
        )
    parsed: list[tuple[int, int, int]] = []
    for value in values:
        if not isinstance(value, str):
            raise ServiceValidationError("strip color must be a hex string")
        color = value.strip().lstrip("#")
        if not re.fullmatch(r"[0-9A-Fa-f]{6}", color):
            raise ServiceValidationError(f"invalid strip color {value!r}")
        parsed.append(
            (int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))
        )
    return tuple(parsed)


async def async_apply_strip_colors(
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    strip_colors: list[str],
    live_update: bool = False,
) -> dict[str, Any]:
    """Apply the Studio's physical 12-section strip drawing."""
    colors = _parse_strip_colors(strip_colors)
    result = await coordinator.async_h1270_set_background_segments(
        device, colors, schedule_refresh=not live_update
    )
    result["source"] = "studio_strip"
    result["live_update"] = live_update
    result["strip_colors"] = [
        "#{:02X}{:02X}{:02X}".format(*rgb) for rgb in colors
    ]
    return result

# ---------------------------------------------------------------------------
# H1270 deterministic bitmap text renderer.
#
# Pure-code fonts are intentional: the result does not depend on fonts
# installed in the Home Assistant container or browser.
# ---------------------------------------------------------------------------

# 5x7 glyphs. Each string is one 5-bit row.
FONT_5X7: dict[str, tuple[str, ...]] = {
    " ": ("00000","00000","00000","00000","00000","00000","00000"),
    "!": ("00100","00100","00100","00100","00100","00000","00100"),
    '"': ("01010","01010","01010","00000","00000","00000","00000"),
    "#": ("01010","11111","01010","01010","11111","01010","00000"),
    "$": ("00100","01111","10100","01110","00101","11110","00100"),
    "%": ("11001","11010","00100","01000","10110","00110","00000"),
    "&": ("01100","10010","10100","01000","10101","10010","01101"),
    "'": ("00100","00100","00010","00000","00000","00000","00000"),
    "(": ("00010","00100","01000","01000","01000","00100","00010"),
    ")": ("01000","00100","00010","00010","00010","00100","01000"),
    "*": ("00000","10101","01110","11111","01110","10101","00000"),
    "+": ("00000","00100","00100","11111","00100","00100","00000"),
    ",": ("00000","00000","00000","00000","00110","00100","01000"),
    "-": ("00000","00000","00000","11111","00000","00000","00000"),
    ".": ("00000","00000","00000","00000","00000","00110","00110"),
    "/": ("00001","00010","00100","01000","10000","00000","00000"),
    "0": ("01110","10001","10011","10101","11001","10001","01110"),
    "1": ("00100","01100","00100","00100","00100","00100","01110"),
    "2": ("01110","10001","00001","00010","00100","01000","11111"),
    "3": ("11110","00001","00001","01110","00001","00001","11110"),
    "4": ("00010","00110","01010","10010","11111","00010","00010"),
    "5": ("11111","10000","10000","11110","00001","00001","11110"),
    "6": ("01110","10000","10000","11110","10001","10001","01110"),
    "7": ("11111","00001","00010","00100","01000","01000","01000"),
    "8": ("01110","10001","10001","01110","10001","10001","01110"),
    "9": ("01110","10001","10001","01111","00001","00001","01110"),
    ":": ("00000","00110","00110","00000","00110","00110","00000"),
    ";": ("00000","00110","00110","00000","00110","00100","01000"),
    "<": ("00010","00100","01000","10000","01000","00100","00010"),
    "=": ("00000","00000","11111","00000","11111","00000","00000"),
    ">": ("01000","00100","00010","00001","00010","00100","01000"),
    "?": ("01110","10001","00001","00010","00100","00000","00100"),
    "@": ("01110","10001","10111","10101","10111","10000","01110"),
    "A": ("01110","10001","10001","11111","10001","10001","10001"),
    "B": ("11110","10001","10001","11110","10001","10001","11110"),
    "C": ("01110","10001","10000","10000","10000","10001","01110"),
    "D": ("11110","10001","10001","10001","10001","10001","11110"),
    "E": ("11111","10000","10000","11110","10000","10000","11111"),
    "F": ("11111","10000","10000","11110","10000","10000","10000"),
    "G": ("01110","10001","10000","10111","10001","10001","01110"),
    "H": ("10001","10001","10001","11111","10001","10001","10001"),
    "I": ("01110","00100","00100","00100","00100","00100","01110"),
    "J": ("00111","00010","00010","00010","10010","10010","01100"),
    "K": ("10001","10010","10100","11000","10100","10010","10001"),
    "L": ("10000","10000","10000","10000","10000","10000","11111"),
    "M": ("10001","11011","10101","10101","10001","10001","10001"),
    "N": ("10001","11001","10101","10011","10001","10001","10001"),
    "O": ("01110","10001","10001","10001","10001","10001","01110"),
    "P": ("11110","10001","10001","11110","10000","10000","10000"),
    "Q": ("01110","10001","10001","10001","10101","10010","01101"),
    "R": ("11110","10001","10001","11110","10100","10010","10001"),
    "S": ("01111","10000","10000","01110","00001","00001","11110"),
    "T": ("11111","00100","00100","00100","00100","00100","00100"),
    "U": ("10001","10001","10001","10001","10001","10001","01110"),
    "V": ("10001","10001","10001","10001","10001","01010","00100"),
    "W": ("10001","10001","10001","10101","10101","10101","01010"),
    "X": ("10001","10001","01010","00100","01010","10001","10001"),
    "Y": ("10001","10001","01010","00100","00100","00100","00100"),
    "Z": ("11111","00001","00010","00100","01000","10000","11111"),
    "[": ("01110","01000","01000","01000","01000","01000","01110"),
    "\\": ("10000","01000","00100","00010","00001","00000","00000"),
    "]": ("01110","00010","00010","00010","00010","00010","01110"),
    "^": ("00100","01010","10001","00000","00000","00000","00000"),
    "_": ("00000","00000","00000","00000","00000","00000","11111"),
}

# Greek uppercase glyphs mapped onto visually appropriate 5x7 forms.
# This gives useful Greek text without depending on system fonts.
GREEK_5X7_MAP = {
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I",
    "Κ": "K", "Μ": "M", "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T",
    "Υ": "Y", "Χ": "X",
}
FONT_5X7.update(
    {
        "Γ": ("11111","10000","10000","10000","10000","10000","10000"),
        "Δ": ("00100","01010","01010","10001","10001","10001","11111"),
        "Θ": ("01110","10001","10101","10101","10101","10001","01110"),
        "Λ": ("00100","01010","01010","10001","10001","10001","10001"),
        "Ξ": ("11111","00000","01110","00000","11111","00000","00000"),
        "Π": ("11111","10001","10001","10001","10001","10001","10001"),
        "Σ": ("11111","10000","01000","00100","01000","10000","11111"),
        "Φ": ("00100","01110","10101","10101","10101","01110","00100"),
        "Ψ": ("10101","10101","01110","00100","00100","00100","00100"),
        "Ω": ("01110","10001","10001","10001","10101","10101","11011"),
    }
)
for greek, latin in GREEK_5X7_MAP.items():
    FONT_5X7[greek] = FONT_5X7[latin]


def _font_3x5_from_5x7(glyph: tuple[str, ...]) -> tuple[str, ...]:
    """Compact deterministic 3x5 approximation."""
    rows = (0, 1, 3, 5, 6)
    cols = (0, 2, 4)
    return tuple(
        "".join(glyph[row][col] for col in cols)
        for row in rows
    )


def _normalize_text_char(char: str) -> str:
    char = char.upper()
    # Strip common Greek tonos forms into supported capitals.
    replacements = {
        "Ά":"Α","Έ":"Ε","Ή":"Η","Ί":"Ι","Ό":"Ο","Ύ":"Υ","Ώ":"Ω",
        "Ϊ":"Ι","Ϋ":"Υ",
    }
    return replacements.get(char, char)


def _text_glyph(
    char: str,
    font: str,
) -> tuple[str, ...]:
    normalized = _normalize_text_char(char)
    glyph = FONT_5X7.get(normalized, FONT_5X7["?"])
    if font == "compact_3x5":
        return _font_3x5_from_5x7(glyph)
    return glyph


def _parse_rgb_hex(value: str) -> tuple[int, int, int]:
    color = str(value).strip().lstrip("#")
    if not re.fullmatch(r"[0-9A-Fa-f]{6}", color):
        raise ServiceValidationError(f"Invalid RGB color {value!r}")
    return (
        int(color[0:2], 16),
        int(color[2:4], 16),
        int(color[4:6], 16),
    )


def _render_text_bitmap(
    text: str,
    *,
    font: str,
    scale: int,
    style: str,
    text_color: tuple[int, int, int],
    background_color: tuple[int, int, int],
    letter_spacing: int,
) -> Image.Image:
    """Render one unbounded deterministic text strip."""
    if font not in ("pixel_5x7", "compact_3x5"):
        raise ServiceValidationError("Unsupported H1270 text font")
    if style not in ("normal", "bold", "outline"):
        raise ServiceValidationError("Unsupported H1270 text style")
    scale = max(1, min(3, int(scale)))
    letter_spacing = max(0, min(3, int(letter_spacing)))

    glyphs = [_text_glyph(char, font) for char in text]
    glyph_width = 3 if font == "compact_3x5" else 5
    glyph_height = 5 if font == "compact_3x5" else 7
    advance = glyph_width * scale + letter_spacing
    width = max(1, advance * len(glyphs) - letter_spacing)
    height = glyph_height * scale

    # Extra transparent-ish logical padding for outline/bold expansion.
    canvas = Image.new("RGB", (width + 4, height + 4), background_color)
    pixels = canvas.load()

    def paint_pixel(px: int, py: int, color: tuple[int, int, int]) -> None:
        if 0 <= px < canvas.width and 0 <= py < canvas.height:
            pixels[px, py] = color

    lit_points: set[tuple[int, int]] = set()
    x_cursor = 2
    for glyph in glyphs:
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit != "1":
                    continue
                for sy in range(scale):
                    for sx in range(scale):
                        lit_points.add(
                            (
                                x_cursor + gx * scale + sx,
                                2 + gy * scale + sy,
                            )
                        )
        x_cursor += advance

    if style == "outline":
        outline = tuple(
            max(0, min(255, int(channel * 0.35)))
            for channel in text_color
        )
        for x, y in lit_points:
            for dx, dy in (
                (-1, 0), (1, 0), (0, -1), (0, 1),
                (-1, -1), (1, -1), (-1, 1), (1, 1),
            ):
                if (x + dx, y + dy) not in lit_points:
                    paint_pixel(x + dx, y + dy, outline)

    for x, y in lit_points:
        paint_pixel(x, y, text_color)
        if style == "bold":
            paint_pixel(x + 1, y, text_color)

    return canvas


def _compose_text_static(
    strip: Image.Image,
    *,
    alignment: str,
    background_color: tuple[int, int, int],
) -> Image.Image:
    canvas = Image.new("RGB", (28, 28), background_color)
    if alignment == "left":
        x = 0
    elif alignment == "right":
        x = 28 - strip.width
    else:
        x = (28 - strip.width) // 2
    y = (28 - strip.height) // 2
    canvas.paste(strip, (x, y))
    return canvas


def _compose_text_scroll(
    strip: Image.Image,
    *,
    direction: str,
    scroll_seconds: float,
    background_color: tuple[int,int,int],
) -> list[Image.Image]:
    """Create a slower scrolling animation using only proven frame semantics."""
    if direction not in ('left','right'):
        raise ServiceValidationError('scroll direction must be left or right')
    scroll_seconds=max(1.0,min(6.0,float(scroll_seconds)))

    start_x=28 if direction=='left' else -strip.width
    end_x=-strip.width if direction=='left' else 28

    # Captured animation metadata uses 0x64 (100 decimal) consistently. Rather
    # than modifying that not-yet-fully-proven timing field, keep its exact
    # semantics and slow text by supplying more intermediate frames.
    frame_count=max(10,min(60,round(scroll_seconds*10)))
    frames=[]
    y=(28-strip.height)//2
    for index in range(frame_count):
        progress=index/(frame_count-1)
        # Smooth edges of motion slightly but still cover the entire pass.
        x=round(start_x+(end_x-start_x)*progress)
        frame=Image.new('RGB',(28,28),background_color)
        frame.paste(strip,(x,y))
        frames.append(frame)
    return frames


async def async_apply_text(
    coordinator: GoveeLocalApiCoordinator,
    device: Any,
    *,
    text: str,
    target_zone: str,
    mode: str,
    font: str,
    scale: int,
    style: str,
    text_color: str,
    background_color: str,
    alignment: str,
    scroll_direction: str,
    scroll_speed: str,
    scroll_seconds: float | None,
    letter_spacing: int,
) -> dict[str, Any]:
    """Render deterministic H1270 text as static or scrolling content."""
    if target_zone not in SUPPORTED_TARGET_ZONES:
        raise ServiceValidationError(
            "target_zone must be main, background or both"
        )
    text = str(text)
    if not text:
        raise ServiceValidationError("text is required")
    if len(text) > 80:
        raise ServiceValidationError("H1270 text is limited to 80 characters")
    if mode not in ("static", "scroll"):
        raise ServiceValidationError("text mode must be static or scroll")
    if alignment not in ("left", "center", "right"):
        raise ServiceValidationError("alignment must be left, center or right")

    if scroll_seconds is None:
        scroll_seconds = {
            "slow": 6.0,
            "normal": 4.0,
            "fast": 2.0,
        }.get(scroll_speed, 4.0)
    scroll_seconds = max(1.0, min(6.0, float(scroll_seconds)))

    foreground = _parse_rgb_hex(text_color)
    background = _parse_rgb_hex(background_color)

    strip = _render_text_bitmap(
        text,
        font=font,
        scale=scale,
        style=style,
        text_color=foreground,
        background_color=background,
        letter_spacing=letter_spacing,
    )
    _LOGGER.info(
        "H1270 Studio text render mode=%s target=%s font=%s scale=%d "
        "style=%s chars=%d bitmap=%dx%d",
        mode,
        target_zone,
        font,
        scale,
        style,
        len(text),
        strip.width,
        strip.height,
    )

    output_root = (
        _ensure_generated_root()
        / "text"
        / uuid.uuid4().hex
    )

    if mode == "static":
        image = _compose_text_static(
            strip,
            alignment=alignment,
            background_color=background,
        )
        path = output_root / "text.png"
        await coordinator._hass.async_add_executor_job(
            _sync_save_png, image, path
        )
        result = await coordinator.async_h1270_upload_static_file(
            device,
            path=str(path),
            aux_path=None,
            target_zone=target_zone,
        )
        frame_count = 1
    else:
        frames = _compose_text_scroll(
            strip,
            direction=scroll_direction,
            scroll_seconds=scroll_seconds,
            background_color=background,
        )
        await coordinator._hass.async_add_executor_job(
            _sync_save_png_sequence, frames, output_root
        )
        result = await coordinator.async_h1270_upload_animation_directory(
            device,
            directory=str(output_root),
            target_zone=target_zone,
        )
        frame_count = len(frames)

    _LOGGER.info(
        "H1270 Studio text result mode=%s target=%s frames=%d "
        "success=%s error=%s",
        mode,
        target_zone,
        frame_count,
        result.get("success"),
        result.get("error"),
    )

    result.update(
        {
            "source": "studio_text",
            "text": text,
            "mode": mode,
            "font": font,
            "scale": scale,
            "style": style,
            "text_color": text_color,
            "background_color": background_color,
            "alignment": alignment,
            "scroll_direction": scroll_direction,
            "scroll_speed": scroll_speed,
            "scroll_seconds": scroll_seconds,
            "letter_spacing": letter_spacing,
            "frame_count": frame_count,
        }
    )
    return result

