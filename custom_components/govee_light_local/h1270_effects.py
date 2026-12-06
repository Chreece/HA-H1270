"""Large deterministic local effect library for the Govee H1270."""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
import math
import random
from typing import Final

from PIL import Image, ImageDraw

WIDTH: Final = 28
HEIGHT: Final = 28
PHYSICAL_ROW_WIDTHS: Final = (
    8, 12, 16, 18, 20, 22, 24, 24, 26, 26,
    28, 28, 28, 28, 28, 28, 28, 28,
    26, 26, 24, 24, 22, 20, 18, 16, 12, 8,
)


@dataclass(frozen=True)
class H1270Effect:
    name: str
    category: str
    family: str
    colors: tuple[str, ...]
    animated: bool = True
    seed: int = 0
    icon: str | None = None
    solar_effect: str | None = None
    solar_duration_seconds: int | None = None


def _rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _mix(a, b, t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, float(t)))
    return tuple(
        max(0, min(255, round(x + (y - x) * t)))
        for x, y in zip(a, b, strict=True)
    )


def _scale(color, factor: float) -> tuple[int, int, int]:
    return tuple(
        max(0, min(255, round(channel * factor)))
        for channel in color
    )


def _physical(x: int, y: int) -> bool:
    width = PHYSICAL_ROW_WIDTHS[y]
    x0 = (WIDTH - width) // 2
    return x0 <= x < x0 + width


def _blank() -> Image.Image:
    return Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))


def _mask_outside(image: Image.Image) -> Image.Image:
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if not _physical(x, y):
                pixels[x, y] = (0, 0, 0)
    return image


def _quantize_animation(image: Image.Image) -> Image.Image:
    """Reduce RGB entropy while keeping an RGB PNG and visible gradients."""
    pixels = image.load()
    step = 24
    for y in range(HEIGHT):
        for x in range(WIDTH):
            r, g, b = pixels[x, y]
            pixels[x, y] = (
                min(255, round(r / step) * step),
                min(255, round(g / step) * step),
                min(255, round(b / step) * step),
            )
    return image


def _encode(image: Image.Image, *, static: bool) -> bytes:
    output = BytesIO()
    if static:
        image.save(output, format="PNG", compress_level=0, optimize=False)
    else:
        image = _quantize_animation(image)
        image.save(output, format="PNG", compress_level=9, optimize=True)
    return output.getvalue()


def _palette(spec: H1270Effect):
    return tuple(_rgb(color) for color in spec.colors)


def _gradient(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if not _physical(x, y):
                continue
            base_t = y / 27
            motion = 0.10 * math.sin(phase * math.tau + x / 4)
            t = max(0.0, min(1.0, base_t + motion))
            if len(colors) <= 2:
                color = _mix(colors[0], colors[-1], t)
            else:
                scaled = t * (len(colors) - 1)
                index = min(len(colors) - 2, int(scaled))
                color = _mix(colors[index], colors[index + 1], scaled - index)
            pixels[x, y] = color
    return image


def _breathe(spec, phase):
    colors = _palette(spec)
    level = 0.10 + 0.90 * (0.5 - 0.5 * math.cos(phase * math.tau))
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                radius = math.hypot(x - 13.5, y - 13.5) / 19
                color = _mix(colors[0], colors[-1], max(0, 1 - radius))
                pixels[x, y] = _scale(color, level)
    return image


def _pulse(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    ring = phase * 20
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                radius = math.hypot(x - 13.5, y - 13.5)
                strength = max(0.0, 1.0 - abs(radius - ring) / 4)
                pixels[x, y] = _mix(
                    _scale(colors[0], 0.06),
                    colors[-1],
                    strength,
                )
    return image


def _wave(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                value = 0.5 + 0.5 * math.sin(
                    x * 0.48 + y * 0.22 - phase * math.tau
                )
                pixels[x, y] = _mix(colors[0], colors[-1], value)
    return image


def _sweep(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    center = -8 + phase * 44
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                distance = abs((x + y * 0.35) - center)
                strength = max(0.0, 1.0 - distance / 6)
                pixels[x, y] = _mix(
                    _scale(colors[0], 0.05),
                    colors[-1],
                    strength,
                )
    return image


def _spiral(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                dx, dy = x - 13.5, y - 13.5
                angle = math.atan2(dy, dx)
                radius = math.hypot(dx, dy)
                value = 0.5 + 0.5 * math.sin(
                    angle * 3 + radius * 0.65 - phase * math.tau
                )
                pixels[x, y] = _mix(colors[0], colors[-1], value)
    return image


def _plasma(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if not _physical(x, y):
                continue
            v = (
                math.sin(x * 0.42 + phase * math.tau)
                + math.sin(y * 0.47 - phase * math.tau * 0.8)
                + math.sin((x + y) * 0.25 + phase * math.tau * 1.3)
            ) / 3
            t = 0.5 + 0.5 * v
            if len(colors) >= 3:
                color = (
                    _mix(colors[0], colors[1], t * 2)
                    if t < 0.5
                    else _mix(colors[1], colors[2], (t - 0.5) * 2)
                )
            else:
                color = _mix(colors[0], colors[-1], t)
            pixels[x, y] = color
    return image


def _sparkle(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    base = _scale(colors[0], 0.08)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                pixels[x, y] = base
    rng = random.Random(spec.seed + round(phase * 1000))
    for _ in range(34):
        x, y = rng.randrange(28), rng.randrange(28)
        if _physical(x, y):
            pixels[x, y] = colors[rng.randrange(len(colors))]
    return image


def _confetti(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    rng = random.Random(spec.seed + round(phase * 1000))
    for i in range(24):
        x = rng.randrange(28)
        y = (rng.randrange(28) + round(phase * 22) + i) % 28
        color = colors[i % len(colors)]
        draw.rectangle((x, y, min(27, x + 1), min(27, y + 1)), fill=color)
    return _mask_outside(image)


def _rain(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    rng = random.Random(spec.seed)
    for i in range(18):
        x = rng.randrange(28)
        y0 = (rng.randrange(28) + round(phase * 30) + i * 3) % 34 - 4
        draw.line(
            (x, y0, x - 1, y0 + 2 + i % 4),
            fill=colors[i % len(colors)],
        )
    return _mask_outside(image)


def _snow(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    rng = random.Random(spec.seed)
    for i in range(26):
        x = (rng.randrange(28) + round(math.sin(i) * phase * 6)) % 28
        y = (rng.randrange(28) + round(phase * 25) + i) % 30 - 1
        color = colors[i % len(colors)]
        draw.point((x, y), fill=color)
        if i % 5 == 0:
            draw.point((x + 1, y), fill=color)
    return _mask_outside(image)


def _flame(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    rng = random.Random(spec.seed + round(phase * 100))
    for y in range(HEIGHT):
        height = (27 - y) / 27
        for x in range(WIDTH):
            if not _physical(x, y):
                continue
            noise = 0.18 * rng.random() + 0.15 * math.sin(
                x * 0.9 + phase * math.tau + y * 0.4
            )
            t = max(0.0, min(1.0, height + noise))
            if len(colors) >= 3:
                color = (
                    _mix(colors[0], colors[1], t * 2)
                    if t < 0.5
                    else _mix(colors[1], colors[2], (t - 0.5) * 2)
                )
            else:
                color = _mix(colors[0], colors[-1], t)
            pixels[x, y] = color
    return image


def _aurora(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                curtain = 0.5 + 0.5 * math.sin(
                    x * 0.42 + phase * math.tau + math.sin(y * 0.4) * 1.7
                )
                fade = max(0.0, 1.0 - abs(y - 12) / 16)
                pixels[x, y] = _mix(
                    _scale(colors[0], 0.04),
                    colors[-1],
                    curtain * fade,
                )
    return image


def _ocean(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                wave = 0.5 + 0.5 * math.sin(
                    y * 0.75 + x * 0.18 - phase * math.tau
                )
                depth = y / 27
                pixels[x, y] = _mix(
                    colors[0],
                    colors[-1],
                    0.35 * wave + 0.65 * depth,
                )
    return image


def _lightning(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    background = _scale(colors[0], 0.08 if phase < 0.7 else 0.22)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                pixels[x, y] = background
    if phase > 0.55:
        draw = ImageDraw.Draw(image)
        rng = random.Random(spec.seed + int(phase * 20))
        x, y = 13, 1
        points = [(x, y)]
        while y < 26:
            x += rng.choice((-2, -1, 0, 1, 2))
            y += rng.choice((2, 3))
            points.append((max(1, min(26, x)), min(27, y)))
        draw.line(points, fill=colors[-1], width=1)
        if phase > 0.82:
            draw.line(
                [(p[0] + 1, p[1]) for p in points],
                fill=(255, 255, 255),
                width=1,
            )
    return _mask_outside(image)


def _stars(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    rng = random.Random(spec.seed)
    stars = [
        (rng.randrange(28), rng.randrange(28), rng.randrange(100))
        for _ in range(45)
    ]
    for x, y, twinkle in stars:
        if _physical(x, y):
            level = 0.25 + 0.75 * (
                0.5 + 0.5 * math.sin(phase * math.tau + twinkle)
            )
            pixels[x, y] = _scale(colors[twinkle % len(colors)], level)
    return image


def _comet(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    x = -4 + phase * 36
    y = 20 - phase * 14 + 2 * math.sin(phase * math.tau)
    for trail in range(10, 0, -1):
        draw.point(
            (round(x - trail * 1.3), round(y + trail * 0.45)),
            fill=_scale(colors[0], (10 - trail) / 12),
        )
    draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=colors[-1])
    return _mask_outside(image)


def _orbit(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    draw.ellipse((5, 9, 23, 19), outline=_scale(colors[0], 0.45), width=1)
    draw.ellipse((9, 9, 19, 19), fill=_scale(colors[0], 0.22))
    angle = phase * math.tau
    x = 14 + math.cos(angle) * 9
    y = 14 + math.sin(angle) * 5
    draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=colors[-1])
    return _mask_outside(image)


def _matrix(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    rng = random.Random(spec.seed)
    for x in range(1, 28, 3):
        offset = rng.randrange(28)
        head = (offset + round(phase * 32)) % 34 - 3
        for tail in range(8):
            draw.point(
                (x, head - tail),
                fill=_scale(colors[-1], max(0.04, 1 - tail / 8)),
            )
    return _mask_outside(image)


def _equalizer(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    for bar in range(7):
        height = 4 + round(
            17 * (
                0.5
                + 0.5 * math.sin(
                    phase * math.tau * (1 + (bar % 3) * 0.22) + bar * 1.1
                )
            )
        )
        x0 = 1 + bar * 4
        draw.rectangle(
            (x0, 26 - height, x0 + 2, 26),
            fill=colors[bar % len(colors)],
        )
    return _mask_outside(image)


def _fireworks(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    for idx, center in enumerate(((7, 9), (19, 8), (14, 18))):
        p = (phase + idx * 0.28) % 1
        radius = 1 + p * 9
        color = colors[idx % len(colors)]
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            draw.point(
                (
                    round(center[0] + math.cos(rad) * radius),
                    round(center[1] + math.sin(rad) * radius),
                ),
                fill=_scale(color, 1 - p * 0.45),
            )
    return _mask_outside(image)


def _checker(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    shift = round(phase * 8)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                index = ((x + shift) // 4 + (y + shift) // 4) % 2
                pixels[x, y] = colors[index % len(colors)]
    return image


def _tunnel(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if _physical(x, y):
                radius = math.hypot(x - 13.5, y - 13.5)
                bands = 0.5 + 0.5 * math.sin(
                    radius * 1.3 - phase * math.tau * 2
                )
                pixels[x, y] = _mix(colors[0], colors[-1], bands)
    return image


def _heart(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    scale = 0.84 + 0.16 * (
        0.5 + 0.5 * math.sin(phase * math.tau)
    )
    points = []
    for index in range(100):
        t = math.tau * index / 100
        x = 16 * math.sin(t) ** 3
        y = (
            13 * math.cos(t)
            - 5 * math.cos(2 * t)
            - 2 * math.cos(3 * t)
            - math.cos(4 * t)
        )
        points.append(
            (14 + x * 0.55 * scale, 14 - y * 0.55 * scale)
        )
    draw.polygon(points, fill=colors[-1])
    return _mask_outside(image)


def _leaves(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    rng = random.Random(spec.seed)
    for index in range(14):
        x0 = rng.randrange(28)
        y0 = rng.randrange(28)
        x = (
            x0
            + round(math.sin(index * 1.7 + phase * math.tau) * 3)
        ) % 28
        y = (y0 + round(phase * 24) + index * 2) % 31 - 2
        color = colors[index % len(colors)]
        draw.polygon(
            ((x, y), (x + 2, y + 1), (x + 1, y + 3), (x - 1, y + 2)),
            fill=color,
        )
    return _mask_outside(image)


def _bubbles(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    rng = random.Random(spec.seed)
    for index in range(14):
        x = rng.randrange(3, 25)
        y = 30 - (
            (rng.randrange(30) + phase * 26 + index * 2) % 34
        )
        radius = 1 + index % 3
        draw.ellipse(
            (x - radius, y - radius, x + radius, y + radius),
            outline=colors[index % len(colors)],
        )
    return _mask_outside(image)


def _fireflies(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    rng = random.Random(spec.seed)
    for index in range(20):
        x, y = rng.randrange(28), rng.randrange(28)
        if _physical(x, y):
            level = max(
                0.0,
                math.sin(phase * math.tau + index * 0.7),
            )
            if level > 0.2:
                pixels[x, y] = _scale(
                    colors[index % len(colors)], level
                )
    return image


def _snake(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    points = []
    for index in range(18):
        x = (round(phase * 32) + index) % 30 - 1
        y = 14 + round(math.sin((index + phase * 8) * 0.7) * 7)
        points.append((x, y))
    draw.line(points, fill=colors[-1], width=2)
    return _mask_outside(image)


def _pong(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    y1 = 5 + round((0.5 + 0.5 * math.sin(phase * math.tau)) * 15)
    y2 = 5 + round(
        (0.5 + 0.5 * math.sin(phase * math.tau + 2)) * 15
    )
    draw.rectangle((2, y1, 3, y1 + 6), fill=colors[0])
    draw.rectangle((24, y2, 25, y2 + 6), fill=colors[0])
    x = 4 + round(phase * 19)
    y = 7 + round(
        (0.5 + 0.5 * math.sin(phase * math.tau * 1.7)) * 14
    )
    draw.rectangle((x, y, x + 1, y + 1), fill=colors[-1])
    return _mask_outside(image)


def _block_fall(spec, phase):
    colors = _palette(spec)
    image = _blank()
    draw = ImageDraw.Draw(image)
    rng = random.Random(spec.seed)
    for index in range(11):
        x = (index * 5 + 3) % 25
        y = (
            rng.randrange(25)
            + round(phase * 22)
            + index * 3
        ) % 30 - 2
        draw.rectangle(
            (x, y, x + 2, y + 2),
            fill=colors[index % len(colors)],
        )
    return _mask_outside(image)


def _icon(spec, phase):
    colors = _palette(spec)
    foreground = colors[-1]
    background = colors[0]
    image = Image.new("RGB", (28, 28), _scale(background, 0.18))
    draw = ImageDraw.Draw(image)
    icon = spec.icon or "star"

    if icon == "house":
        draw.rectangle((6, 13, 21, 24), fill=foreground)
        draw.polygon(((4, 13), (14, 4), (24, 13)), fill=foreground)
        draw.rectangle((11, 18, 16, 24), fill=_scale(foreground, 0.4))
    elif icon == "heart":
        draw.ellipse((5, 6, 14, 15), fill=foreground)
        draw.ellipse((13, 6, 22, 15), fill=foreground)
        draw.polygon(((5, 11), (14, 25), (23, 11)), fill=foreground)
    elif icon == "cake":
        draw.rectangle((5, 14, 22, 23), fill=foreground)
        draw.rectangle((5, 12, 22, 15), fill=colors[1 % len(colors)])
        for x in (9, 14, 19):
            draw.rectangle((x, 8, x + 1, 12), fill=(255, 220, 120))
            draw.point((x, 7), fill=(255, 100, 0))
    elif icon == "tree":
        draw.polygon(((14, 3), (6, 22), (22, 22)), fill=foreground)
        draw.rectangle((12, 21, 15, 25), fill=(110, 60, 20))
        for x, y in ((10, 13), (17, 12), (13, 18), (18, 18), (9, 19)):
            draw.point((x, y), fill=colors[(x + y) % len(colors)])
    elif icon == "pumpkin":
        draw.ellipse((5, 7, 23, 23), fill=foreground)
        draw.rectangle((13, 4, 15, 8), fill=(50, 160, 50))
        draw.polygon(((9, 13), (12, 16), (7, 16)), fill=(0, 0, 0))
        draw.polygon(((19, 13), (21, 16), (16, 16)), fill=(0, 0, 0))
        draw.polygon(((9, 19), (14, 16), (19, 19), (14, 22)), fill=(0, 0, 0))
    elif icon == "flower":
        for box in ((10, 4, 16, 10), (15, 9, 21, 15), (10, 14, 16, 20), (5, 9, 11, 15)):
            draw.ellipse(box, fill=foreground)
        draw.ellipse((10, 9, 16, 15), fill=colors[1 % len(colors)])
        draw.line((13, 16, 13, 25), fill=(40, 180, 60), width=2)
    elif icon == "sun":
        draw.ellipse((8, 8, 20, 20), fill=foreground)
        for angle in range(0, 360, 30):
            rad = math.radians(angle)
            draw.line(
                (
                    14 + math.cos(rad) * 7,
                    14 + math.sin(rad) * 7,
                    14 + math.cos(rad) * 12,
                    14 + math.sin(rad) * 12,
                ),
                fill=foreground,
            )
    elif icon == "moon":
        draw.ellipse((6, 5, 22, 22), fill=foreground)
        draw.ellipse((11, 3, 24, 18), fill=_scale(background, 0.18))
    elif icon == "leaf":
        draw.polygon(((14, 3), (22, 10), (20, 19), (13, 25), (6, 18), (7, 9)), fill=foreground)
        draw.line((8, 22, 19, 6), fill=_scale(foreground, 0.45))
    elif icon == "snowflake":
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            draw.line(
                (
                    14, 14,
                    14 + math.cos(rad) * 10,
                    14 + math.sin(rad) * 10,
                ),
                fill=foreground,
            )
    elif icon == "ghost":
        draw.ellipse((7, 5, 21, 19), fill=foreground)
        draw.rectangle((7, 12, 21, 22), fill=foreground)
        draw.polygon(((7, 22), (10, 19), (13, 22), (16, 19), (19, 22), (21, 19)), fill=foreground)
        draw.point((11, 12), fill=(0, 0, 0))
        draw.point((17, 12), fill=(0, 0, 0))
    elif icon == "gift":
        draw.rectangle((6, 11, 22, 23), fill=foreground)
        draw.rectangle((5, 9, 23, 13), fill=colors[1 % len(colors)])
        draw.rectangle((13, 9, 15, 23), fill=colors[1 % len(colors)])
    elif icon == "smile":
        draw.ellipse((5, 5, 23, 23), fill=foreground)
        draw.ellipse((9, 10, 11, 12), fill=(0, 0, 0))
        draw.ellipse((17, 10, 19, 12), fill=(0, 0, 0))
        draw.arc((9, 11, 19, 20), 0, 180, fill=(0, 0, 0), width=1)
    elif icon == "doge":
        draw.polygon(((9, 8), (12, 3), (14, 8)), fill=foreground)
        draw.polygon(((14, 8), (18, 3), (21, 8)), fill=foreground)
        draw.ellipse((7, 7, 21, 22), fill=foreground)
        draw.ellipse((10, 14, 19, 22), fill=colors[1 % len(colors)])
        draw.point((12, 13), fill=(0, 0, 0))
        draw.point((17, 13), fill=(0, 0, 0))
        draw.point((14, 17), fill=(0, 0, 0))
    elif icon == "arrow":
        draw.line((4, 22, 12, 14, 18, 17, 24, 7), fill=foreground, width=2)
        draw.polygon(((24, 7), (18, 8), (22, 12)), fill=foreground)
    elif icon == "bolt":
        draw.polygon(((16, 2), (7, 16), (13, 16), (10, 26), (22, 11), (16, 11)), fill=foreground)
    elif icon == "star":
        points = []
        for index in range(10):
            radius = 11 if index % 2 == 0 else 5
            angle = -math.pi / 2 + index * math.pi / 5
            points.append(
                (14 + math.cos(angle) * radius, 14 + math.sin(angle) * radius)
            )
        draw.polygon(points, fill=foreground)
    elif icon == "portrait":
        skin = colors[1 % len(colors)]
        hair = foreground
        draw.ellipse((8, 7, 20, 21), fill=skin)
        draw.polygon(((6, 11), (8, 5), (12, 6), (15, 4), (20, 7), (22, 12), (19, 10), (17, 8), (11, 8)), fill=hair)
        draw.point((12, 13), fill=(0, 0, 0))
        draw.point((17, 13), fill=(0, 0, 0))
        draw.line((12, 18, 17, 18), fill=(130, 50, 50))
    else:
        draw.ellipse((8, 8, 20, 20), fill=foreground)
    return _mask_outside(image)


def _flag(spec, phase):
    colors = _palette(spec)
    image = _blank()
    pixels = image.load()
    for y in range(HEIGHT):
        stripe = min(
            len(colors) - 1,
            int(y / HEIGHT * len(colors)),
        )
        for x in range(WIDTH):
            if _physical(x, y):
                pixels[x, y] = colors[stripe]
    return image


FAMILY_RENDERERS = {
    "gradient": _gradient,
    "breathe": _breathe,
    "pulse": _pulse,
    "wave": _wave,
    "sweep": _sweep,
    "spiral": _spiral,
    "plasma": _plasma,
    "sparkle": _sparkle,
    "confetti": _confetti,
    "rain": _rain,
    "snow": _snow,
    "flame": _flame,
    "aurora": _aurora,
    "ocean": _ocean,
    "lightning": _lightning,
    "stars": _stars,
    "comet": _comet,
    "orbit": _orbit,
    "matrix": _matrix,
    "equalizer": _equalizer,
    "fireworks": _fireworks,
    "checker": _checker,
    "tunnel": _tunnel,
    "heart": _heart,
    "leaves": _leaves,
    "bubbles": _bubbles,
    "fireflies": _fireflies,
    "snake": _snake,
    "pong": _pong,
    "block_fall": _block_fall,
    "icon": _icon,
    "flag": _flag,
}

_EFFECTS: list[H1270Effect] = []


def _add(
    category: str,
    name: str,
    family: str,
    colors: tuple[str, ...],
    *,
    animated: bool = True,
    seed: int = 0,
    icon: str | None = None,
) -> None:
    _EFFECTS.append(
        H1270Effect(
            name=f"{category} · {name}",
            category=category,
            family=family,
            colors=colors,
            animated=animated,
            seed=seed,
            icon=icon,
        )
    )


for item in (
    ("Candle Glow","flame",("#180300","#FF5A00","#FFD080")),
    ("Fireplace","flame",("#100000","#E53800","#FFF0A0")),
    ("Embers","sparkle",("#080000","#FF2A00","#FFB000")),
    ("Cozy Gold","breathe",("#160700","#FFD060")),
    ("Warm Room","gradient",("#2A0800","#FFB050")),
    ("Soft Amber","breathe",("#120500","#FF8A30")),
    ("Night Lamp","breathe",("#000004","#4A65FF")),
    ("Moonlight","gradient",("#000010","#A8C7FF")),
    ("Twilight","gradient",("#090020","#FF6A50")),
    ("Golden Hour","gradient",("#281000","#FFD65A")),
    ("Cloud Drift","wave",("#101828","#C5D9FF")),
    ("Soft Lavender","breathe",("#080016","#C890FF")),
    ("Aquarium","ocean",("#001020","#00C8FF")),
    ("Reading Warm","gradient",("#220800","#FFE6A0")),
    ("Movie Ambience","breathe",("#020004","#7A20FF")),
    ("Dinner Glow","breathe",("#140300","#FF8A40")),
    ("Bedtime Blue","breathe",("#000006","#294BFF")),
    ("Home Heart","heart",("#000000","#FF406F")),
):
    _add("Home", *item)

for item in (
    ("Breathe Blue","breathe",("#000010","#4F9CFF")),
    ("Breathe Green","breathe",("#001006","#64FF90")),
    ("Breathe Violet","breathe",("#080010","#B065FF")),
    ("Meditation","pulse",("#000008","#78A7FF")),
    ("Zen Garden","wave",("#02120A","#A5FFD0")),
    ("Calm Ocean","ocean",("#001020","#42D8FF")),
    ("Spa","breathe",("#00100E","#68FFE0")),
    ("Deep Sleep","breathe",("#000002","#182B70")),
    ("Focus White","breathe",("#080808","#FFFFFF")),
    ("Focus Cool","gradient",("#080B12","#E6F5FF")),
    ("Focus Warm","gradient",("#120800","#FFF0C0")),
    ("Lavender Calm","wave",("#0B0614","#D6A6FF")),
    ("Slow Pulse","pulse",("#02030A","#6A8CFF")),
    ("Quiet Forest","wave",("#001007","#65B77B")),
):
    _add("Relax", *item)

for item in (
    ("Rainbow Wheel","spiral",("#FF0000","#00FFB0","#0060FF")),
    ("Rainbow Wave","wave",("#FF0040","#00FFD0","#7840FF")),
    ("Neon Chase","sweep",("#050005","#FF00D8")),
    ("Laser Blue","sweep",("#000008","#00C8FF")),
    ("Laser Green","sweep",("#001000","#55FF40")),
    ("Laser Pink","sweep",("#100005","#FF3DB7")),
    ("Disco Plasma","plasma",("#FF0090","#00D0FF","#B8FF00")),
    ("Club Strobe","pulse",("#000000","#FFFFFF")),
    ("Confetti","confetti",("#FF2D55","#FFD60A","#32D74B","#0A84FF","#BF5AF2")),
    ("Fireworks","fireworks",("#FF3156","#FFD60A","#5AC8FA","#BF5AF2")),
    ("Equalizer","equalizer",("#00F0FF","#FF00C8","#C8FF00")),
    ("Bass Pulse","pulse",("#080000","#FF2040")),
    ("Color Tunnel","tunnel",("#FF0050","#00E5FF")),
    ("Hypnosis","spiral",("#000000","#FFFFFF")),
    ("Neon Checker","checker",("#FF00C8","#00E5FF")),
    ("Acid","plasma",("#001000","#B9FF00","#FF00B8")),
    ("Vaporwave","wave",("#250040","#FF5AD9","#00E5FF")),
    ("Synthwave","gradient",("#10002D","#FF2DAA","#38B6FF")),
    ("Pink Blue Club","plasma",("#110020","#FF278D","#22C7FF")),
    ("RGB Gamer","plasma",("#FF0000","#00FF00","#0000FF")),
    ("Party Sparkle","sparkle",("#050005","#FF5AE0","#61FFFF","#FFF36A")),
    ("Dance Floor","checker",("#FF2D55","#0A84FF")),
):
    _add("Party", *item)

for item in (
    ("Ocean Waves","ocean",("#001332","#00A8E8")),
    ("Deep Sea","ocean",("#000512","#005A80")),
    ("Lagoon","ocean",("#00282B","#35FFD0")),
    ("Waterfall","rain",("#001522","#9FEAFF")),
    ("Rain","rain",("#071020","#5DA9FF")),
    ("Heavy Rain","rain",("#02040C","#B8D8FF")),
    ("Thunderstorm","lightning",("#030515","#E8F8FF")),
    ("Snowfall","snow",("#001020","#FFFFFF")),
    ("Blue Snow","snow",("#00122B","#A9E2FF")),
    ("Blizzard","snow",("#0C182A","#FFFFFF")),
    ("Aurora Green","aurora",("#001014","#4DFF9A")),
    ("Aurora Purple","aurora",("#060012","#C35BFF")),
    ("Forest Breeze","wave",("#001006","#5DDA72")),
    ("Fireflies","fireflies",("#000A02","#FFFF70","#73FF9B")),
    ("Lava","flame",("#120000","#FF2200","#FFD000")),
    ("Volcano","flame",("#080000","#C51500","#FFEA80")),
    ("Desert Heat","wave",("#2B1000","#FFB347")),
    ("Tropical Water","wave",("#00202B","#00FFD5")),
    ("Sunset Beach","gradient",("#09002A","#FF5B2E","#FFD46B")),
    ("Storm Clouds","wave",("#05070A","#67758C")),
    ("Rainbow After Rain","gradient",("#FF4050","#FFD640","#44E070","#44A0FF","#B04CFF")),
    ("Falling Leaves","leaves",("#1A0700","#FF8A00","#D94B18","#FFD45A")),
    ("Bubbles","bubbles",("#001024","#7AE5FF","#D0FAFF")),
):
    _add("Nature", *item)

_add("Season","Spring Bloom","icon",("#061505","#FF73C9","#FFE070"),animated=False,seed=1,icon="flower")
_add("Season","Spring Breeze","wave",("#071207","#8BFFA8"))
_add("Season","Cherry Blossom","sparkle",("#120814","#FF8FCB","#FFE1F2"),seed=3)
_add("Season","Summer Sun","icon",("#06213A","#FFD740"),animated=False,seed=2,icon="sun")
_add("Season","Summer Heat","wave",("#281000","#FF9A2E"))
_add("Season","Summer Sea","ocean",("#00334A","#00C8FF"))
_add("Season","Autumn Leaf","icon",("#180700","#F07818"),animated=False,seed=3,icon="leaf")
_add("Season","Autumn Leaves","leaves",("#160500","#E64A19","#FFA000","#FFD54F"),seed=5)
_add("Season","Autumn Gold","gradient",("#180900","#FFCC5C"))
_add("Season","Winter Snowflake","icon",("#00162B","#E9FAFF"),animated=False,seed=4,icon="snowflake")
_add("Season","Winter Frost","sparkle",("#001225","#D8F6FF","#FFFFFF"),seed=7)
_add("Season","Winter Night","stars",("#000016","#DCEBFF"),seed=10)

for name,family,colors,animated,icon in (
    ("Birthday Cake","icon",("#22002E","#FF73C9","#FFE17A"),False,"cake"),
    ("Birthday Confetti","confetti",("#FF3156","#FFD60A","#30D158","#64D2FF","#BF5AF2"),True,None),
    ("Birthday Sparkle","sparkle",("#12001A","#FF80D0","#FFE45E"),True,None),
    ("Anniversary Heart","heart",("#100005","#FF3864"),True,None),
    ("Wedding White","sparkle",("#080808","#FFFFFF","#FFF2C6"),True,None),
    ("Graduation Gold","sparkle",("#080600","#FFD54A","#FFFFFF"),True,None),
    ("Christmas Tree","icon",("#061006","#34C759","#FF3B30","#FFD60A"),False,"tree"),
    ("Christmas Twinkle","sparkle",("#061006","#34C759","#FF3B30","#FFD60A","#FFFFFF"),True,None),
    ("Candy Cane","checker",("#FFFFFF","#FF3040"),True,None),
    ("Christmas Snow","snow",("#071225","#FFFFFF","#72D5FF"),True,None),
    ("Halloween Pumpkin","icon",("#120018","#FF7A00"),False,"pumpkin"),
    ("Halloween Ghost","icon",("#100018","#FFFFFF"),False,"ghost"),
    ("Halloween Purple","plasma",("#100018","#A03CFF","#FF6A00"),True,None),
    ("Easter Eggs","confetti",("#FF88C8","#86D9FF","#FFF08A","#A8FF9A"),True,None),
    ("Valentine Heart","heart",("#120006","#FF315A"),True,None),
    ("Valentine Pink","breathe",("#120008","#FF5FA2"),True,None),
    ("New Year Fireworks","fireworks",("#FFD60A","#FFFFFF","#64D2FF","#BF5AF2"),True,None),
    ("New Year Gold","sparkle",("#0A0700","#FFD60A","#FFF4C2"),True,None),
    ("Carnival","confetti",("#FF2D55","#FF9F0A","#FFD60A","#30D158","#0A84FF","#BF5AF2"),True,None),
    ("Oktoberfest","checker",("#0A4BA8","#FFFFFF"),True,None),
    ("St Patrick","sparkle",("#001405","#32D74B","#FFD60A"),True,None),
    ("Hanukkah Blue","sparkle",("#001040","#4AA3FF","#FFFFFF"),True,None),
    ("Diwali Lights","sparkle",("#170400","#FF7B00","#FFD60A","#FF3B8D"),True,None),
    ("Gift","icon",("#160018","#FF3B78","#FFD60A"),False,"gift"),
):
    _add("Celebration",name,family,colors,animated=animated,icon=icon)

_add("Space","Starfield","stars",("#000005","#DDE7FF","#FFFFFF"),seed=1)
_add("Space","Shooting Stars","comet",("#000010","#FFFFFF"))
_add("Space","Blue Comet","comet",("#000012","#5AC8FA","#FFFFFF"))
_add("Space","Orbit","orbit",("#102040","#FFD760"))
_add("Space","Galaxy","spiral",("#10002A","#FF4FC3","#52B6FF"))
_add("Space","Nebula","plasma",("#080015","#922BFF","#00D2FF"))
_add("Space","Black Hole","tunnel",("#000000","#7E57C2"))
_add("Space","Supernova","pulse",("#100000","#FFF0A0"))
_add("Space","Solar Flare","flame",("#170000","#FF5A00","#FFFFA0"))
_add("Space","Moon","icon",("#001020","#E0EDFF"),animated=False,icon="moon")
_add("Space","Mars","pulse",("#120200","#E35D2F"))
_add("Space","Earth","ocean",("#001828","#36B37E","#4EA5FF"))
_add("Space","Saturn Rings","orbit",("#1A1005","#FFD68A"))
_add("Space","Deep Space","breathe",("#000001","#25205C"))
_add("Space","Cosmic Plasma","plasma",("#03000D","#8A2BE2","#00D9FF"))

for item in (
    ("Matrix Rain","matrix",("#001000","#27FF57")),
    ("Cyberpunk","plasma",("#080014","#FF00B8","#00E5FF")),
    ("Boss Battle","pulse",("#120000","#FF2038")),
    ("Level Up","sparkle",("#001006","#66FF66","#FFFFFF")),
    ("Low Health","pulse",("#080000","#FF0000")),
    ("Pixel Scan","sweep",("#000008","#00E5FF")),
    ("Retro Grid","checker",("#15001E","#00E5FF")),
    ("Block Fall","block_fall",("#FF3156","#FFD60A","#30D158","#0A84FF","#BF5AF2")),
    ("Snake","snake",("#001000","#55FF55")),
    ("Pong","pong",("#000000","#FFFFFF")),
    ("Arcade Neon","plasma",("#080010","#FF00D0","#00F0FF")),
    ("8-bit Rainbow","checker",("#FF3156","#0A84FF")),
    ("Power Core","pulse",("#001016","#00E5FF")),
    ("Scanner Red","sweep",("#100000","#FF3030")),
    ("Scanner Green","sweep",("#001000","#37FF66")),
):
    _add("Gaming", *item)

for name,family,colors,animated,icon in (
    ("Smile","icon",("#120B00","#FFD60A"),False,"smile"),
    ("Happy Pulse","pulse",("#100700","#FFD60A"),True,None),
    ("Heartbeat","heart",("#080003","#FF315A"),True,None),
    ("Love","icon",("#100005","#FF315A"),False,"heart"),
    ("Doge-ish","icon",("#101020","#E7B56A","#F4E3C3"),False,"doge"),
    ("Stonks","icon",("#001006","#4AFF80"),False,"arrow"),
    ("Deal With It","icon",("#121212","#FFFFFF"),False,"smile"),
    ("Lightning Bolt","icon",("#081020","#FFD60A"),False,"bolt"),
    ("Star","icon",("#081020","#FFD60A"),False,"star"),
    ("Checker Rush","checker",("#FFFFFF","#000000"),True,None),
    ("Spiral","spiral",("#000000","#FFFFFF"),True,None),
    ("Color Spiral","spiral",("#FF3156","#5AC8FA"),True,None),
    ("Plasma","plasma",("#100018","#FF00C8","#00E5FF"),True,None),
    ("Bubble Pop","bubbles",("#001020","#74E7FF","#FF7ACB"),True,None),
):
    _add("Fun",name,family,colors,animated=animated,icon=icon)

for name, colors in (
    ("Mona Lisa",("#25351F","#D9B887","#4A2B16")),
    ("Girl with a Pearl Earring",("#06202D","#E2B98A","#D6B447")),
    ("Einstein",("#0B1024","#D8B898","#F4F4F4")),
    ("Marilyn",("#26051F","#F0C9A0","#F9D75E")),
    ("Beethoven",("#120E0A","#C9A27F","#40372F")),
    ("Frida Kahlo",("#1D2810","#C69772","#281A13")),
    ("Van Gogh",("#132A3B","#D7A578","#D49B42")),
    ("Classic Portrait",("#19130D","#D2A47D","#54311E")),
):
    _add("Famous",name,"icon",colors,animated=False,icon="portrait")

_add("Flag","Greece","flag",("#0D5EAF","#FFFFFF"),animated=False)
_add("Flag","Germany","flag",("#000000","#DD0000","#FFCE00"),animated=False)
_add("Flag","European Union","flag",("#003399","#FFCC00","#003399"),animated=False)
_add("Flag","Rainbow","gradient",("#FF0000","#FF9F00","#FFD600","#30D158","#0A84FF","#BF5AF2"),animated=False)
_add("Flag","Blue & White","checker",("#0050A4","#FFFFFF"),animated=False)

COLOR_THEMES = {
    "Red":("#080000","#FF3030"),
    "Orange":("#100400","#FF8A2A"),
    "Gold":("#100A00","#FFD34E"),
    "Green":("#001006","#40FF72"),
    "Mint":("#00100D","#55FFD6"),
    "Cyan":("#001018","#38E7FF"),
    "Blue":("#000818","#4C8DFF"),
    "Indigo":("#080018","#6258FF"),
    "Purple":("#100018","#B650FF"),
    "Pink":("#100008","#FF5CA8"),
    "White":("#080808","#FFFFFF"),
    "Warm White":("#100A04","#FFF0C0"),
}
for index, (theme, colors) in enumerate(COLOR_THEMES.items()):
    _add("Color",f"{theme} Breathe","breathe",colors,seed=100+index)
    _add("Color",f"{theme} Pulse","pulse",colors,seed=200+index)
    _add("Color",f"{theme} Wave","wave",colors,seed=300+index)
    _add("Color",f"{theme} Sparkle","sparkle",colors,seed=400+index)

for minutes in (5, 15, 30, 45, 60):
    _EFFECTS.append(
        H1270Effect(
            name=f"Solar · Sunrise {minutes} min",
            category="Solar",
            family="solar",
            colors=("#000000","#FFFFFF"),
            animated=True,
            solar_effect="sunrise",
            solar_duration_seconds=minutes * 60,
        )
    )
    _EFFECTS.append(
        H1270Effect(
            name=f"Solar · Sunset {minutes} min",
            category="Solar",
            family="solar",
            colors=("#FFFFFF","#000000"),
            animated=True,
            solar_effect="sunset",
            solar_duration_seconds=minutes * 60,
        )
    )



# ---------------------------------------------------------------------------
# v13.1 expansion: many more motion/geometric/mood animation variants.
# ---------------------------------------------------------------------------
for index, (theme, colors) in enumerate(COLOR_THEMES.items()):
    _add("Motion", f"{theme} Sweep", "sweep", colors, seed=500+index)
    _add("Motion", f"{theme} Spiral", "spiral", colors, seed=520+index)
    _add("Motion", f"{theme} Tunnel", "tunnel", colors, seed=540+index)
    _add("Motion", f"{theme} Comet", "comet", colors, seed=560+index)
    _add("Motion", f"{theme} Equalizer", "equalizer", colors, seed=580+index)
    _add("Motion", f"{theme} Matrix", "matrix", colors, seed=600+index)
    _add("Motion", f"{theme} Aurora", "aurora", colors, seed=620+index)

for item in (
    ("Geometry","Blue Vortex","spiral",("#001020","#00C8FF")),
    ("Geometry","Purple Vortex","spiral",("#080010","#C000FF")),
    ("Geometry","Red Vortex","spiral",("#100000","#FF3030")),
    ("Geometry","Golden Vortex","spiral",("#100800","#FFD34E")),
    ("Geometry","Ice Tunnel","tunnel",("#001020","#C8F7FF")),
    ("Geometry","Lava Tunnel","tunnel",("#100000","#FF8A00")),
    ("Geometry","Neon Tunnel","tunnel",("#110018","#FF00D0")),
    ("Geometry","Green Tunnel","tunnel",("#001000","#45FF70")),
    ("Geometry","Cross Wave","wave",("#001020","#FFFFFF")),
    ("Geometry","Candy Wave","wave",("#180008","#FF77C8")),
    ("Geometry","Ice Wave","wave",("#001024","#83E8FF")),
    ("Geometry","Heat Wave","wave",("#180300","#FF8A30")),
    ("Geometry","Monochrome Pulse","pulse",("#000000","#FFFFFF")),
    ("Geometry","Blue Pulse Rings","pulse",("#000820","#3F8CFF")),
    ("Geometry","Pink Pulse Rings","pulse",("#100008","#FF4DA3")),
    ("Geometry","Green Pulse Rings","pulse",("#001006","#49FF70")),
    ("Mood","Romantic Glow","breathe",("#100006","#FF4F88")),
    ("Mood","Dream Blue","breathe",("#000412","#6E8DFF")),
    ("Mood","Dream Purple","breathe",("#08000F","#C376FF")),
    ("Mood","Energy Orange","pulse",("#120400","#FF8A20")),
    ("Mood","Energy Lime","pulse",("#051000","#B6FF30")),
    ("Mood","Calm Mint","wave",("#00100A","#71FFD5")),
    ("Mood","Calm Sky","wave",("#001020","#87C8FF")),
    ("Mood","Night Purple","stars",("#020008","#AD8CFF")),
    ("Mood","Night Gold","stars",("#080500","#FFE18A")),
    ("Festival","Festival Rainbow","confetti",("#FF3156","#FFD60A","#30D158","#0A84FF","#BF5AF2")),
    ("Festival","Festival Gold","sparkle",("#080500","#FFD60A","#FFFFFF")),
    ("Festival","Festival Neon","plasma",("#0B0012","#FF00D0","#00E5FF")),
    ("Festival","Festival Fireworks","fireworks",("#FF3156","#FFD60A","#64D2FF","#BF5AF2")),
    ("Festival","Festival Laser","sweep",("#05000A","#FF35D3")),
    ("Weather","Electric Storm","lightning",("#02040E","#D8F6FF")),
    ("Weather","Purple Storm","lightning",("#08000E","#D4A5FF")),
    ("Weather","Golden Rain","rain",("#100800","#FFD060")),
    ("Weather","Neon Rain","rain",("#001018","#00F0FF")),
    ("Weather","Pink Snow","snow",("#100008","#FFD0E8")),
    ("Weather","Aurora Snow","snow",("#00100A","#8CFFE0")),
    ("Space","Meteor Shower","comet",("#000008","#FFD67A")),
    ("Space","Ice Comet","comet",("#000818","#C8F8FF")),
    ("Space","Red Dwarf","pulse",("#080000","#FF5A30")),
    ("Space","Blue Giant","pulse",("#000818","#8ED7FF")),
    ("Gaming","Radioactive","plasma",("#001000","#AFFF00","#FFFF00")),
    ("Gaming","Mana Core","pulse",("#000820","#4D7DFF")),
    ("Gaming","Portal Purple","tunnel",("#080010","#B040FF")),
    ("Gaming","Portal Blue","tunnel",("#000818","#00B8FF")),
    ("Gaming","Loot Sparkle","sparkle",("#080500","#FFD60A","#FFFFFF")),
    ("Party","Laser Rainbow","sweep",("#FF0050","#00E5FF","#B5FF00")),
    ("Party","Rainbow Tunnel","tunnel",("#FF0050","#00E5FF")),
    ("Party","Rainbow Plasma 2","plasma",("#FF0040","#00FFD0","#6F40FF")),
    ("Party","Hyper Equalizer","equalizer",("#FF00C8","#00F0FF","#C8FF00")),
    ("Party","Midnight Club","plasma",("#020008","#6A2DFF","#FF2D95")),
    ("Nature","Northern Lights","aurora",("#001018","#62FF9F")),
    ("Nature","Southern Lights","aurora",("#080012","#FF63D8")),
    ("Nature","Coral Reef","ocean",("#001B24","#FF6F91")),
    ("Nature","Emerald Sea","ocean",("#00140F","#25D9A0")),
    ("Nature","Sunlit Water","ocean",("#002033","#A7F3FF")),
):
    _add(*item)

H1270_EFFECTS: Final = tuple(_EFFECTS)
H1270_EFFECT_BY_NAME: Final = {
    effect.name: effect for effect in H1270_EFFECTS
}
H1270_EFFECT_NAMES: Final = tuple(
    effect.name for effect in H1270_EFFECTS
)
H1270_EFFECT_CATEGORIES: Final = tuple(
    dict.fromkeys(effect.category for effect in H1270_EFFECTS)
)


def build_effect_frames(effect_name: str) -> tuple[bytes, ...]:
    spec = H1270_EFFECT_BY_NAME.get(effect_name)
    if spec is None:
        raise ValueError(f"Unknown H1270 effect {effect_name!r}")
    if spec.family == "solar":
        raise ValueError(
            "Solar effects are scheduled, not built as one animation"
        )

    renderer = FAMILY_RENDERERS[spec.family]
    if not spec.animated:
        return (
            _encode(
                _mask_outside(renderer(spec, 0.0)),
                static=True,
            ),
        )

    return tuple(
        _encode(
            _mask_outside(renderer(spec, index / 10)),
            static=False,
        )
        for index in range(10)
    )


def effect_metadata(effect_name: str) -> dict[str, object]:
    spec = H1270_EFFECT_BY_NAME[effect_name]
    return {
        "name": spec.name,
        "category": spec.category,
        "animated": spec.animated,
        "family": spec.family,
        "solar_effect": spec.solar_effect,
        "solar_duration_seconds": spec.solar_duration_seconds,
    }
