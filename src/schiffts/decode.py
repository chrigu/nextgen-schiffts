"""Decode MeteoSwiss radar/INCA frame JSON and look up the value at a point.

Frame format (internal website format, see PLAN.md "Frame format"):
- `coords`: LV03 grid in km (x_min, x_max, x_count, y_min, y_max, y_count).
- `areas[]`: {color, shapes[]}; a shape is a list of rings, ring 0 the outline,
  further rings holes.
- Ring {i, j, o, d, l}: chain code on a half-cell grid; see `decode_ring`.

Drawing follows the site's renderer (`Zc` in chunk 131 of the MeteoSwiss web app,
read 2026-12-09). Levels are drawn in ascending order, areas in file order within
a level, and the last polygon covering a point wins. There are two modes:
- Mode A, if any shape of the first area has more than one ring: whole shapes
  are drawn at the level of ring 0, with holes left transparent.
- Mode B, otherwise (every frame seen so far): each ring is filled on its own at
  its own level. Ring 0 takes the area's colour; further rings take the colour of
  the previous area in file order (`ffffff` for the first area).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from schiffts.legend import Band, band_for, is_dry

Point = tuple[float, float]


class DecodeError(Exception):
    """The frame JSON does not have the expected structure."""


@dataclass(frozen=True)
class Grid:
    x_min: float
    x_max: float
    x_count: int
    y_min: float
    y_max: float
    y_count: int

    @classmethod
    def from_coords(cls, c: dict) -> Grid:
        try:
            g = cls(float(c["x_min"]), float(c["x_max"]), int(c["x_count"]),
                    float(c["y_min"]), float(c["y_max"]), int(c["y_count"]))
        except (KeyError, TypeError, ValueError) as e:
            raise DecodeError(f"bad 'coords': {e}") from None
        if g.x_count < 2 or g.y_count < 2:
            raise DecodeError("bad 'coords': fewer than 2 cells")
        return g

    @property
    def sx(self) -> float:
        return (self.x_max - self.x_min) / (self.x_count - 1)

    @property
    def sy(self) -> float:
        return (self.y_max - self.y_min) / (self.y_count - 1)

    def contains(self, x: float, y: float) -> bool:
        return self.x_min <= x <= self.x_max and self.y_min <= y <= self.y_max


def decode_ring(ring: dict, grid: Grid) -> list[Point]:
    """Chain-coded ring → vertices (x_km, y_km) in LV03.

    Start at (i, j) on a half-cell grid. Each digit of `o` gives one vertex with
    sub-cell offset u = digit/10 + 0.05. `d` holds the steps as character pairs
    (di, dj) with ord(c) - 77, so 'M' is 0. If i is even the vertex lies on a
    vertical cell edge, otherwise on a horizontal one.
    """
    try:
        i, j, o, d = int(ring["i"]), int(ring["j"]), str(ring["o"]), str(ring["d"])
    except (KeyError, TypeError, ValueError) as e:
        raise DecodeError(f"bad ring: {e}") from None
    sx, sy = grid.sx, grid.sy
    pts: list[Point] = []
    for a, digit in enumerate(o):
        if not digit.isdigit():
            raise DecodeError(f"bad ring offset {digit!r}")
        u = int(digit) / 10 + 0.05
        if i % 2 == 0:
            pts.append((grid.x_min + sx * (i / 2), grid.y_min + sy * ((j - 1) / 2 + u)))
        else:
            pts.append((grid.x_min + sx * ((i - 1) / 2 + u), grid.y_min + sy * (j / 2)))
        if 2 * a + 1 < len(d):
            i += ord(d[2 * a]) - 77
            j += ord(d[2 * a + 1]) - 77
    return pts


class Ring:
    """Decoded polygon ring with a bounding box for a cheap pre-check."""

    __slots__ = ("pts", "x0", "y0", "x1", "y1")

    def __init__(self, pts: list[Point]):
        self.pts = pts
        if pts:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            self.x0, self.x1, self.y0, self.y1 = min(xs), max(xs), min(ys), max(ys)
        else:
            self.x0 = self.y0 = float("inf")
            self.x1 = self.y1 = float("-inf")

    def contains(self, x: float, y: float) -> bool:
        if not (self.x0 <= x <= self.x1 and self.y0 <= y <= self.y1):
            return False
        return point_in_ring(x, y, self.pts)


def point_in_ring(x: float, y: float, ring: list[Point]) -> bool:
    """Even-odd ray casting."""
    inside = False
    n = len(ring)
    for k in range(n):
        x1, y1 = ring[k]
        x2, y2 = ring[(k + 1) % n]
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


@dataclass
class Shape:
    level: int
    color: str
    outline: Ring
    holes: list[Ring]

    def contains(self, x: float, y: float) -> bool:
        return self.outline.contains(x, y) and not any(h.contains(x, y) for h in self.holes)


class Frame:
    """A decoded frame: polygons in drawing order. Decode once, query many points."""

    def __init__(self, grid: Grid, shapes: list[Shape], mode: str):
        self.grid = grid
        self.shapes = shapes
        self.mode = mode  # "A" or "B", see module docstring

    @classmethod
    def from_json(cls, data: dict) -> Frame:
        if not isinstance(data, dict) or "coords" not in data:
            raise DecodeError("frame has no 'coords'")
        grid = Grid.from_coords(data["coords"])
        areas = data.get("areas") or []
        try:
            for area in areas:
                band_for(str(area["color"]))  # validate early: raises on a non-hex colour
            mode = "A" if areas and any(len(s) > 1 for s in areas[0]["shapes"]) else "B"
            items: list[tuple[tuple[int, ...], Shape]] = []
            prev_color = "ffffff"
            for ai, area in enumerate(areas):
                color = str(area["color"]).lower()
                for si, rings in enumerate(area["shapes"]):
                    if not rings:
                        continue
                    if mode == "A":
                        level = int(rings[0]["l"])
                        shape = Shape(level, color, Ring(decode_ring(rings[0], grid)),
                                      [Ring(decode_ring(r, grid)) for r in rings[1:]])
                        items.append(((level, ai, si), shape))
                    else:
                        for ri, ring in enumerate(rings):
                            level = int(ring["l"])
                            shape = Shape(level, color if ri == 0 else prev_color,
                                          Ring(decode_ring(ring, grid)), [])
                            items.append(((level, ai, si, ri), shape))
                prev_color = color
        except (KeyError, TypeError, ValueError) as e:
            raise DecodeError(f"bad area: {e}") from None
        items.sort(key=lambda t: t[0])
        return cls(grid, [t[1] for t in items], mode)

    def color_at(self, x: float, y: float) -> str | None:
        """Colour of the last shape covering (x, y), or None if nothing covers it."""
        for shape in reversed(self.shapes):
            if shape.contains(x, y):
                return shape.color
        return None

    def rasterize(self, x0: float, y_top: float, step: float, w: int, h: int) -> list[list[str | None]]:
        """Colour of each pixel of a w × h raster (north up), or None where nothing is drawn.

        Pixel (col, row) is sampled at its centre, x = x0 + (col + .5)·step and
        y = y_top - (row + .5)·step, with the same edge rule as `point_in_ring`, so a
        pixel gets the same colour as `color_at` at its centre. Uses a scanline
        fill per polygon (even-odd over all its rings): far faster than `color_at`
        per pixel.
        """
        out: list[list[str | None]] = [[None] * w for _ in range(h)]
        x1v, y0v = x0 + w * step, y_top - h * step
        for shape in self.shapes:
            o = shape.outline
            if o.x1 < x0 or o.x0 > x1v or o.y1 < y0v or o.y0 > y_top:
                continue
            crossings: dict[int, list[float]] = {}
            for ring in (o, *shape.holes):
                pts = ring.pts
                n = len(pts)
                for k in range(n):
                    xa, ya = pts[k]
                    xb, yb = pts[(k + 1) % n]
                    if ya == yb:
                        continue
                    lo, hi = (ya, yb) if ya < yb else (yb, ya)
                    # candidate rows (one extra each side), then the exact test of
                    # point_in_ring, so float rounding can't make them disagree
                    r_min = max(0, math.floor((y_top - hi) / step - 0.5))
                    r_max = min(h - 1, math.floor((y_top - lo) / step - 0.5) + 1)
                    for r in range(r_min, r_max + 1):
                        yr = y_top - (r + 0.5) * step
                        if (ya > yr) != (yb > yr):
                            crossings.setdefault(r, []).append(xa + (yr - ya) * (xb - xa) / (yb - ya))
            color = shape.color
            for r, xs in crossings.items():
                xs.sort()
                row = out[r]
                for a, b in zip(xs[::2], xs[1::2]):
                    # pixel centres with a <= x_c < b (inside: odd count of crossings > x_c)
                    c_min = max(0, math.ceil((a - x0) / step - 0.5) - 1)
                    c_max = min(w - 1, math.ceil((b - x0) / step - 0.5))
                    for c in range(c_min, c_max + 1):
                        if a <= x0 + (c + 0.5) * step < b:
                            row[c] = color
        return out

    def covered_at(self, x: float, y: float) -> bool:
        """For precipitation-type frames: is the point covered by a non-dry colour?
        Raises ValueError if the point is outside the frame's grid."""
        if not self.grid.contains(x, y):
            raise ValueError(f"point ({x:.1f}, {y:.1f}) km is outside the radar grid")
        return not is_dry(self.color_at(x, y))

    def band_at(self, x: float, y: float) -> Band | None:
        """Precipitation band at LV03 (x_km, y_km), or None if dry.
        Raises ValueError if the point is outside the frame's grid."""
        if not self.grid.contains(x, y):
            raise ValueError(f"point ({x:.1f}, {y:.1f}) km is outside the radar grid")
        color = self.color_at(x, y)
        return None if color is None else band_for(color)
