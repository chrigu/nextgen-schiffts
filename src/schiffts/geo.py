"""Places: geocoding (geo.admin.ch SearchServer), WGS84 → LV03, and the radar-area check."""

from __future__ import annotations

import html
import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import Callable

from schiffts.decode import Grid
from schiffts.source_web import OutOfAreaError, SourceError, http_get

SEARCH_URL = "https://api3.geo.admin.ch/rest/services/api/SearchServer"
SEARCH_SERVICE = "geo.admin.ch"

# The grid of every MeteoSwiss frame seen so far (LV03 km); test_fixtures checks it.
# Used to reject a place before anything is downloaded. The data source checks
# again against the grid of the frames it actually gets.
RADAR_GRID = Grid(255.5, 964.5, 710, -159.5, 479.5, 640)

# A WGS84 box well around RADAR_GRID (its corners are at about 43.6–49.4 N,
# 2.7–12.5 E). The LV03 formula is only meant for points near Switzerland, so
# points far outside this box are rejected before it is applied.
_WGS84_BOX = (42.0, 51.0, 1.0, 14.0)  # lat_min, lat_max, lon_min, lon_max


class GeocodeError(SourceError):
    """A place name could not be resolved to coordinates."""


@dataclass(frozen=True)
class Place:
    name: str
    lat: float
    lon: float

    @classmethod
    def at(cls, lat: float, lon: float, name: str | None = None) -> Place:
        """A place from coordinates, named by them unless `name` is given."""
        return cls(name or f"{lat:.4f}, {lon:.4f}", lat, lon)

    def lv03_km(self) -> tuple[float, float]:
        return wgs84_to_lv03_km(self.lat, self.lon)


def wgs84_to_lv03_km(lat: float, lon: float) -> tuple[float, float]:
    """WGS84 → LV03 (east_km, north_km), swisstopo approximate formula (~1 m accuracy)."""
    p = (lat * 3600 - 169028.66) / 10000
    l = (lon * 3600 - 26782.5) / 10000
    e = 600072.37 + 211455.93 * l - 10938.51 * l * p - 0.36 * l * p**2 - 44.54 * l**3
    n = (200147.07 + 308807.95 * p + 3745.25 * l**2 + 76.63 * p**2
         - 194.56 * l**2 * p + 119.79 * p**3)
    return e / 1000, n / 1000


def check_coordinates(lat: float, lon: float) -> tuple[float, float]:
    """Validate WGS84 coordinates and return LV03 km. Raises ValueError for
    impossible values and OutOfAreaError outside the radar area."""
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError(f"invalid coordinates: lat {lat}, lon {lon}")
    where = f"{lat:.4f}, {lon:.4f}"
    lat_min, lat_max, lon_min, lon_max = _WGS84_BOX
    if not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max):
        raise OutOfAreaError(f"{where} is outside the MeteoSwiss radar area")
    x, y = wgs84_to_lv03_km(lat, lon)
    if not RADAR_GRID.contains(x, y):
        raise OutOfAreaError(f"{where} is outside the MeteoSwiss radar area")
    return x, y


def clean_label(label: str) -> str:
    """Plain text from a SearchServer label: drops the <i>category</i> prefix and tags.

    '<i>Ort</i> <b>Uetliberg</b> (ZH) - Stallikon' → 'Uetliberg (ZH) - Stallikon'"""
    label = re.sub(r"<i>.*?</i>", "", label)
    label = re.sub(r"<[^>]+>", "", label)
    return " ".join(html.unescape(label).split())


def geocode(query: str, get: Callable[[str, str], bytes] = http_get) -> Place:
    """The first SearchServer result for `query` (a town, postcode, address or
    landmark), checked against the radar area.

    Raises GeocodeError if nothing matches. The SearchServer answers queries it
    cannot match with fuzzy guesses (flag "fuzzy"); those count as no match,
    and the error lists them as suggestions."""
    query = query.strip()
    if not query:
        raise GeocodeError("empty place name")
    params = urllib.parse.urlencode(
        {"searchText": query, "type": "locations", "sr": "4326", "limit": "5"})
    try:
        data = json.loads(get(f"{SEARCH_URL}?{params}", SEARCH_SERVICE))
        results = data.get("results") or []
        fuzzy = bool(data.get("fuzzy"))
        attrs = [r["attrs"] for r in results]
        places = [Place(clean_label(a["label"]), float(a["lat"]), float(a["lon"])) for a in attrs]
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise GeocodeError(f"unexpected answer from {SEARCH_SERVICE}: {e!r}") from None
    if fuzzy or not places:
        msg = f"no place found for {query!r}"
        if places:
            msg += "; did you mean: " + ", ".join(p.name for p in places[:3]) + "?"
        raise GeocodeError(msg)
    place = places[0]
    try:
        check_coordinates(place.lat, place.lon)
    except OutOfAreaError:
        raise OutOfAreaError(f"{place.name} is outside the MeteoSwiss radar area") from None
    return place
