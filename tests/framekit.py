"""Helpers to build synthetic frames in the MeteoSwiss chain-code format.

Grid: x and y from 0 to 100 km with 1 km cells, so vertex coordinates are easy to
read. A vertex with even i lies at x = i/2, y = (j-1)/2 + u (u = digit/10 + 0.05).
"""

from __future__ import annotations

import json
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"

COORDS = {"system": "LV95", "x_min": 0.0, "x_max": 100.0, "x_count": 101,
          "y_min": 0.0, "y_max": 100.0, "y_count": 101}


def ring(vertices: list[tuple[int, int, int]], level: int) -> dict:
    """Ring from (i, j, digit) vertices: `d` holds the steps between them."""
    i0, j0, _ = vertices[0]
    d = []
    for (ia, ja, _), (ib, jb, _) in zip(vertices, vertices[1:]):
        d.append(chr(77 + ib - ia) + chr(77 + jb - ja))
    return {"i": i0, "j": j0, "o": "".join(str(v[2]) for v in vertices), "d": "".join(d), "l": level}


def _walk(a: int, b: int) -> list[int]:
    """a → b (exclusive of b) in steps of at most 20: a step is one character
    (ord - 77), so steps below -77 can't be encoded at all."""
    step = 20 if b > a else -20
    return list(range(a, b, step))


def rect(x0: int, x1: int, y0: int, y1: int, level: int) -> dict:
    """Axis-aligned rectangle ring covering x0..x1 and y0+0.05..y1+0.05 (km).
    Long edges get collinear intermediate vertices."""
    i0, i1, j0, j1 = 2 * x0, 2 * x1, 2 * y0 + 1, 2 * y1 + 1
    pts = ([(i, j0) for i in _walk(i0, i1)] + [(i1, j) for j in _walk(j0, j1)]
           + [(i, j1) for i in _walk(i1, i0)] + [(i0, j) for j in _walk(j1, j0)])
    return ring([(i, j, 0) for i, j in pts], level)


def frame(*areas: tuple[str, list[list[dict]]]) -> dict:
    """Frame JSON from (colour, shapes) pairs; a shape is a list of rings."""
    return {"coords": dict(COORDS), "areas": [{"color": c, "shapes": s} for c, s in areas]}


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def frame_fixtures() -> list[str]:
    return sorted(p.name for p in FIXTURES.glob("*.json") if not p.name.startswith("animation"))
