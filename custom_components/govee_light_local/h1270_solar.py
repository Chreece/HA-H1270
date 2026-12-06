"""Smooth deterministic H1270 sunrise/sunset visual generator."""

from __future__ import annotations

from io import BytesIO
import math

from PIL import Image

CANVAS_SIZE = 28
PHYSICAL_ROW_WIDTHS = (
    8, 12, 16, 18, 20, 22, 24, 24, 26, 26,
    28, 28, 28, 28, 28, 28, 28, 28,
    26, 26, 24, 24, 22, 20, 18, 16, 12, 8,
)


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


def _smoothstep(value: float) -> float:
    value = _clamp(value)
    return value * value * (3.0 - 2.0 * value)


def _mix(a, b, t: float) -> tuple[int, int, int]:
    t = _clamp(t)
    return tuple(
        max(0, min(255, round(x + (y - x) * t)))
        for x, y in zip(a, b, strict=True)
    )


def _scale(color, factor: float) -> tuple[int, int, int]:
    factor = max(0.0, factor)
    return tuple(
        max(0, min(255, round(channel * factor)))
        for channel in color
    )


def _physical_pixel(x: int, y: int) -> bool:
    width = PHYSICAL_ROW_WIDTHS[y]
    x0 = (CANVAS_SIZE - width) // 2
    return x0 <= x < x0 + width


def _sky_stops(progress: float):
    """Five-stage wake-light sky palette."""
    stops = (
        (0.00, (0, 0, 2), (2, 0, 5)),
        (0.15, (2, 3, 18), (50, 4, 18)),
        (0.34, (18, 8, 45), (180, 32, 16)),
        (0.58, (58, 45, 92), (255, 112, 22)),
        (0.78, (105, 125, 170), (255, 190, 72)),
        (1.00, (205, 220, 230), (255, 239, 195)),
    )
    for index in range(len(stops)-1):
        p0, top0, bottom0 = stops[index]
        p1, top1, bottom1 = stops[index+1]
        if progress <= p1:
            local = _smoothstep((progress-p0)/(p1-p0))
            return _mix(top0, top1, local), _mix(bottom0, bottom1, local)
    return stops[-1][1], stops[-1][2]


def _sky_color(progress: float, y: int) -> tuple[int, int, int]:
    top, horizon = _sky_stops(progress)
    vertical = (y / 27.0) ** 1.45
    return _mix(top, horizon, vertical)


def _sunrise_frame(progress: float) -> Image.Image:
    progress = _clamp(progress)
    image = Image.new('RGB',(28,28),(0,0,0))
    pixels = image.load()

    # Perceptual brightness: very dim first third, then a gradual wake ramp.
    brightness = 0.006 + 0.994 * (progress ** 1.85)

    # Horizon glow starts before the disc itself appears.
    glow_progress = _smoothstep((progress - 0.06) / 0.52)

    # The disc rises continuously from below the physical canvas to upper-mid.
    move = _smoothstep((progress - 0.10) / 0.78)
    sun_x = 13.5 + 0.7 * math.sin(progress * math.pi)
    sun_y = 31.5 - 21.0 * move
    sun_radius = 2.0 + 3.5 * _smoothstep((progress - 0.12) / 0.62)

    for y in range(28):
        for x in range(28):
            if not _physical_pixel(x,y):
                continue

            base = _sky_color(progress,y)
            dx = x - sun_x
            dy = y - sun_y
            distance = math.sqrt(dx*dx + dy*dy)

            # Broad warm halo around the sun and along the horizon.
            halo = _clamp(1.0 - distance / max(1.0, sun_radius * 3.5))
            horizon = math.exp(-((y - 20.0) ** 2) / 24.0) * glow_progress
            warm = _mix((255,55,5),(255,214,105),progress)
            color = _mix(base,warm,_clamp(halo*0.48 + horizon*0.20))

            # Anti-aliased disc edge looks smoother on the low-resolution matrix.
            coverage = _clamp(sun_radius + 0.65 - distance)
            if coverage > 0:
                sun_color = _mix((255,70,4),(255,252,220),progress)
                color = _mix(color,sun_color,coverage)

            # Very subtle remaining stars at the beginning of sunrise.
            if progress < 0.20 and ((x*17 + y*31) % 53 == 0):
                star = (100,118,170)
                color = _mix(color,star,(0.20-progress)*2.2)

            pixels[x,y] = _scale(color,brightness)

    return image


def _encode_png_uncompressed(image: Image.Image) -> bytes:
    output = BytesIO()
    image.convert('RGB').save(
        output,
        format='PNG',
        compress_level=0,
        optimize=False,
    )
    return output.getvalue()


def build_solar_frames(effect: str, frame_count: int = 30) -> tuple[bytes,...]:
    """Return smooth physical-mask-aware sunrise/sunset keyframes."""
    if effect not in ('sunrise','sunset'):
        raise ValueError('solar effect must be sunrise or sunset')
    frame_count = max(6,min(60,int(frame_count)))
    frames=[]
    for index in range(frame_count):
        progress = index/(frame_count-1)
        if effect == 'sunset':
            progress = 1.0-progress
        frames.append(_encode_png_uncompressed(_sunrise_frame(progress)))
    return tuple(frames)
