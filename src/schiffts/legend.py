"""Colour → precipitation-rate band, from the MeteoSwiss web app legend."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Band:
    """A precipitation-rate band in mm/h. `max` is None for the open top band."""

    min: float
    max: float | None
    level: int  # 1 = lightest; used for bars and comparisons
    color: str  # the radar colour, also used to draw the band

    def label(self) -> str:
        return f"> {self.min:g} mm/h" if self.max is None else f"{self.min:g}–{self.max:g} mm/h"


BANDS = (
    Band(0.2, 1, 1, "9e849a"),
    Band(1, 2, 2, "2a00fa"),
    Band(2, 4, 3, "2a933b"),
    Band(4, 6, 4, "49ff36"),
    Band(6, 10, 5, "fcff2d"),
    Band(10, 20, 6, "faca1e"),
    Band(20, 40, 7, "f87c00"),
    Band(40, 60, 8, "f70c00"),
    Band(60, None, 9, "ac00db"),
)

DRY_BELOW = BANDS[0].min  # mm/h

# Radar (measurement) colours, then the INCA forecast colours. The forecast colours
# match the `legend` list in animation.json (seen 2026-12-09, up to 10–20 mm/h);
# its upper forecast bands have not been seen yet and fall back to nearest match.
COLORS: dict[str, Band] = {
    "9e849a": BANDS[0], "9a7e95": BANDS[0],
    "2a00fa": BANDS[1], "0001fc": BANDS[1],
    "2a933b": BANDS[2], "058c2d": BANDS[2],
    "49ff36": BANDS[3], "05ff05": BANDS[3],
    "fcff2d": BANDS[4], "feff01": BANDS[4],
    "faca1e": BANDS[5], "ffc703": BANDS[5],
    "f87c00": BANDS[6],
    "f70c00": BANDS[7],
    "ac00db": BANDS[8],
}

# Dry fills: frames paint these over rain to cut out dry holes. `ffffff` holes lie
# inside Switzerland, `333e48` holes anywhere on the map; neither is in the legend.
# `ffffff` is also what the site paints holes of the first area with.
DRY_COLORS = frozenset({"333e48", "ffffff"})


# Precipitation-type frames (snow_url, snowrain_url, freezingrain_url; forecast only)
# have one colour each plus the dry fills above. Coverage, not rate, is what counts.
TYPE_COLORS = {
    "c1dddc": "snow",
    "6beaff": "sleet",  # snowrain_url: snow and rain mixed
    "5aa2ff": "freezing rain",
}


def is_dry(color: str | None) -> bool:
    return color is None or color.lower().lstrip("#") in DRY_COLORS


def rgb(hex_color: str) -> tuple[int, int, int]:
    return tuple(int(hex_color[k:k + 2], 16) for k in (0, 2, 4))  # type: ignore[return-value]


def band_for(color: str) -> Band | None:
    """Band for a frame colour, or None for dry. Unknown colours map to the nearest
    legend colour (squared RGB distance)."""
    c = color.lower().lstrip("#")
    if c in DRY_COLORS:
        return None
    if c in COLORS:
        return COLORS[c]
    if len(c) != 6:
        raise ValueError(f"not a hex colour: {color!r}")
    try:
        target = rgb(c)
    except ValueError:
        raise ValueError(f"not a hex colour: {color!r}") from None
    return COLORS[min(COLORS, key=lambda k: sum((a - b) ** 2 for a, b in zip(rgb(k), target)))]
