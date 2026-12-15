"""Weather icons, drawn once as simple shapes and rendered two ways:

- SVG for the web (`GET /icons/weather/<name>.svg`)
- 1-bit bitmaps for an e-paper display (`python -m schiffts.icons > weather_icons.h`)

The icons are original artwork: black shapes on white, thick strokes, no gradients, so
they stay legible at 48 px and 1 bit. Everything is stdlib; no image library is needed.

Shapes are drawn in order on a 100 x 100 canvas (later shapes cover earlier ones), and
the colour is 1 = black, 0 = white. White shapes make outlines and cut-outs.
"""

from __future__ import annotations

import math
import sys
from functools import lru_cache

# Order is the icon ID used by /v1/weather.esp and the firmware header. Only append.
NAMES = (
    "clear-day", "clear-night", "partly-cloudy-day", "partly-cloudy-night", "overcast",
    "fog", "drizzle", "rain", "showers", "sleet", "snow", "thunderstorm",
)
FALLBACK = "overcast"
SIZES = (96, 48)

Shape = tuple  # (kind, colour, *numbers)


def circle(x, y, r, c=1) -> Shape:
    return ("circle", c, x, y, r)


def rect(x0, y0, x1, y1, c=1) -> Shape:
    return ("rect", c, x0, y0, x1, y1)


def line(x0, y0, x1, y1, w, c=1) -> Shape:
    return ("line", c, x0, y0, x1, y1, w)


def poly(*points, c=1) -> Shape:
    return ("poly", c, points)


def cloud(dx=0.0, dy=0.0) -> list[Shape]:
    """A cloud with a white fill and a black outline, drawn over whatever is behind it."""
    parts = [(32, 60, 14), (50, 48, 19), (68, 58, 15)]
    out = [circle(x + dx, y + dy, r + 4) for x, y, r in parts]
    out.append(rect(32 + dx, 56 + dy, 68 + dx, 78 + dy))
    out += [circle(x + dx, y + dy, r, 0) for x, y, r in parts]
    out.append(rect(32 + dx, 60 + dy, 68 + dx, 74 + dy, 0))
    return out


def sun(x, y, r, ray_in, ray_out, w=6) -> list[Shape]:
    out = [circle(x, y, r)]
    for k in range(8):
        a = k * math.pi / 4
        out.append(line(x + ray_in * math.cos(a), y + ray_in * math.sin(a),
                        x + ray_out * math.cos(a), y + ray_out * math.sin(a), w))
    return out


def moon(x, y, r) -> list[Shape]:
    return [circle(x, y, r), circle(x + r * 0.55, y - r * 0.4, r * 0.85, 0)]


def drops(xs, y0, y1, w=5) -> list[Shape]:
    return [line(x, y0, x - 5, y1, w) for x in xs]


def flakes(points, r=5) -> list[Shape]:
    return [circle(x, y, r) for x, y in points]


def _build() -> dict[str, list[Shape]]:
    up = -12  # clouds with precipitation below sit higher
    return {
        "clear-day": sun(50, 50, 18, 28, 42),
        "clear-night": moon(48, 52, 30),
        "partly-cloudy-day": sun(32, 34, 12, 19, 28) + cloud(8, 6),
        "partly-cloudy-night": moon(34, 36, 17) + cloud(8, 6),
        "overcast": cloud(0, -4),
        "fog": [line(x0, y, x1, y, 7) for x0, x1, y in
                ((24, 82, 24), (16, 76, 42), (24, 84, 60), (18, 74, 78))],
        "drizzle": cloud(0, up) + drops((38, 54, 70), 72, 80, 4) + drops((46, 62), 86, 93, 4),
        "rain": cloud(0, up) + drops((34, 50, 66), 70, 84) + drops((42, 58, 74), 88, 98),
        "showers": sun(30, 28, 10, 16, 24, 5) + cloud(10, up + 4)
        + drops((44, 60, 76), 74, 88),
        "sleet": cloud(0, up) + drops((34, 66), 70, 86) + flakes(((52, 78), (44, 93), (62, 93))),
        "snow": cloud(0, up) + flakes(((34, 76), (50, 84), (66, 76), (42, 94), (58, 94))),
        "thunderstorm": cloud(0, up) + [
            poly((56, 56), (36, 82), (48, 82), (40, 100), (66, 72), (53, 72), (62, 56))],
    }


SHAPES = _build()


def icon_id(name: str) -> int:
    return NAMES.index(name)


# --- SVG ------------------------------------------------------------------------
def _n(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def svg(name: str) -> str:
    colour = {1: "#000", 0: "#fff"}
    out = []
    for kind, c, *a in SHAPES[name]:
        fill = colour[c]
        if kind == "circle":
            out.append(f'<circle cx="{_n(a[0])}" cy="{_n(a[1])}" r="{_n(a[2])}" fill="{fill}"/>')
        elif kind == "rect":
            out.append(f'<rect x="{_n(a[0])}" y="{_n(a[1])}" width="{_n(a[2] - a[0])}" '
                       f'height="{_n(a[3] - a[1])}" fill="{fill}"/>')
        elif kind == "line":
            out.append(f'<line x1="{_n(a[0])}" y1="{_n(a[1])}" x2="{_n(a[2])}" y2="{_n(a[3])}" '
                       f'stroke="{fill}" stroke-width="{_n(a[4])}" stroke-linecap="round"/>')
        else:
            pts = " ".join(f"{_n(x)},{_n(y)}" for x, y in a[0])
            out.append(f'<polygon points="{pts}" fill="{fill}" stroke="{fill}" '
                       f'stroke-width="2" stroke-linejoin="round"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100" role="img">'
            f'<rect width="100" height="100" fill="#fff"/>{"".join(out)}</svg>\n')


# --- bitmaps --------------------------------------------------------------------
def _inside(shape: Shape, px: float, py: float) -> bool:
    kind, _, *a = shape
    if kind == "circle":
        return (px - a[0]) ** 2 + (py - a[1]) ** 2 <= a[2] ** 2
    if kind == "rect":
        return a[0] <= px <= a[2] and a[1] <= py <= a[3]
    if kind == "line":
        x0, y0, x1, y1, w = a
        dx, dy = x1 - x0, y1 - y0
        t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / (dx * dx + dy * dy or 1)))
        return (px - x0 - t * dx) ** 2 + (py - y0 - t * dy) ** 2 <= (w / 2) ** 2
    pts, hit, j = a[0], False, len(a[0]) - 1  # polygon, ray casting
    for i, (xi, yi) in enumerate(pts):
        xj, yj = pts[j]
        if (yi > py) != (yj > py) and px < (xj - xi) * (py - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def _bounds(shape: Shape) -> tuple[float, float, float, float]:
    kind, _, *a = shape
    if kind == "circle":
        return a[0] - a[2], a[1] - a[2], a[0] + a[2], a[1] + a[2]
    if kind == "rect":
        return a[0], a[1], a[2], a[3]
    if kind == "line":
        h = a[4] / 2
        return min(a[0], a[2]) - h, min(a[1], a[3]) - h, max(a[0], a[2]) + h, max(a[1], a[3]) + h
    xs, ys = zip(*a[0])
    return min(xs), min(ys), max(xs), max(ys)


@lru_cache(maxsize=None)
def bitmap(name: str, size: int, oversample: int = 4) -> bytes:
    """`size` x `size` pixels, one bit each, rows padded to whole bytes, most significant
    bit first, 1 = black: the layout of Adafruit_GFX drawBitmap."""
    n = size * oversample
    step = 100 / n
    grid = bytearray(n * n)
    for shape in SHAPES[name]:
        colour = shape[1]
        x0, y0, x1, y1 = _bounds(shape)
        for j in range(max(0, int(y0 / step) - 1), min(n, int(y1 / step) + 2)):
            py = (j + 0.5) * step
            for i in range(max(0, int(x0 / step) - 1), min(n, int(x1 / step) + 2)):
                if _inside(shape, (i + 0.5) * step, py):
                    grid[j * n + i] = colour
    row_bytes = (size + 7) // 8
    out = bytearray(row_bytes * size)
    for y in range(size):
        for x in range(size):
            black = sum(grid[(y * oversample + v) * n + x * oversample + u]
                        for v in range(oversample) for u in range(oversample))
            if black * 2 > oversample * oversample:
                out[y * row_bytes + x // 8] |= 0x80 >> (x % 8)
    return bytes(out)


def ascii_art(name: str, size: int = 48) -> str:
    rows, row_bytes = [], (size + 7) // 8
    data = bitmap(name, size)
    for y in range(size):
        rows.append("".join("#" if data[y * row_bytes + x // 8] & (0x80 >> (x % 8)) else "."
                            for x in range(size)))
    return "\n".join(rows)


def c_header() -> str:
    """The icons as C arrays in flash, for deploy/weather_icons.h."""
    lines = ["// Generated by `python -m schiffts.icons`; do not edit.",
             "// 1 bit per pixel, rows padded to whole bytes, MSB first, 1 = black",
             "// (Adafruit_GFX / GxEPD2 drawBitmap layout). Index = `ic` / `di` from /v1/weather.esp.",
             "#pragma once", "#include <pgmspace.h>", "",
             f"#define WEATHER_ICON_COUNT {len(NAMES)}"]
    for k, name in enumerate(NAMES):
        lines.append(f"#define WEATHER_ICON_{name.upper().replace('-', '_')} {k}")
    for size in SIZES:
        size_bytes = (size + 7) // 8 * size
        lines += ["", f"#define WEATHER_ICON_{size} {size}",
                  f"const uint8_t weather_icons_{size}[WEATHER_ICON_COUNT][{size_bytes}] PROGMEM = {{"]
        for name in NAMES:
            data = bitmap(name, size)
            lines.append(f"  {{  // {name}")
            for k in range(0, len(data), 16):
                lines.append("    " + ", ".join(f"0x{b:02x}" for b in data[k:k + 16]) + ",")
            lines.append("  },")
        lines.append("};")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    sys.stdout.write(c_header())
