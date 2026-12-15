"""General weather forecast (current conditions and three days) from Open-Meteo.

Separate from the rain nowcast: different source, own cache, own failure mode. Only
rounded coordinates are sent to the provider, never place names or schiffts tokens.
Open-Meteo's free API is for non-commercial use and needs attribution
(https://open-meteo.com/en/terms).
"""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Callable

from schiffts import icons
from schiffts.forecast import TZ
from schiffts.source_web import SourceError, http_get

URL = "https://api.open-meteo.com/v1/forecast"
SERVICE = "Open-Meteo"
ATTRIBUTION = "Weather data by Open-Meteo.com"
TTL = 15 * 60          # seconds a fetched forecast is served without asking again
MAX_STALE = 60 * 60    # seconds after the fetch up to which an old forecast is served on failure
CACHE_SIZE = 1000      # places (about 1 km apart)
DAYS = 3

# WMO weather interpretation codes → (condition, icon). Open-Meteo documents this set.
_CODES: dict[int, tuple[str, str]] = {
    0: ("Clear sky", "clear-day"), 1: ("Mainly clear", "clear-day"),
    2: ("Partly cloudy", "partly-cloudy-day"), 3: ("Overcast", "overcast"),
    45: ("Fog", "fog"), 48: ("Rime fog", "fog"),
    51: ("Light drizzle", "drizzle"), 53: ("Drizzle", "drizzle"), 55: ("Heavy drizzle", "drizzle"),
    56: ("Light freezing drizzle", "sleet"), 57: ("Freezing drizzle", "sleet"),
    61: ("Light rain", "rain"), 63: ("Rain", "rain"), 65: ("Heavy rain", "rain"),
    66: ("Light freezing rain", "sleet"), 67: ("Freezing rain", "sleet"),
    71: ("Light snow", "snow"), 73: ("Snow", "snow"), 75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Light showers", "showers"), 81: ("Showers", "showers"), 82: ("Heavy showers", "showers"),
    85: ("Light snow showers", "snow"), 86: ("Snow showers", "snow"),
    95: ("Thunderstorm", "thunderstorm"), 96: ("Thunderstorm with hail", "thunderstorm"),
    99: ("Thunderstorm with heavy hail", "thunderstorm"),
}
_NIGHT = {"clear-day": "clear-night", "partly-cloudy-day": "partly-cloudy-night"}


class WeatherError(SourceError):
    """No usable forecast could be fetched."""


def describe(code: int, night: bool = False) -> tuple[str, str]:
    """(condition text, icon name) for a WMO code; unknown codes get a generic cloud."""
    condition, icon = _CODES.get(code, ("Unknown", icons.FALLBACK))
    return condition, (_NIGHT.get(icon, icon) if night else icon)


@dataclass(frozen=True)
class Current:
    valid_at: datetime
    code: int
    temperature: float
    night: bool


@dataclass(frozen=True)
class Day:
    date: date
    code: int
    low: float
    high: float


@dataclass(frozen=True)
class Forecast:
    fetched: float
    current: Current
    days: tuple[Day, ...]


def _number(v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or abs(v) > 1000:
        raise ValueError(f"not a usable number: {v!r}")
    return float(v)


def parse(raw: bytes, fetched: float) -> Forecast:
    """Open-Meteo's answer → Forecast. Raises WeatherError if it is not what we asked for."""
    try:
        doc = json.loads(raw)
        cur, daily = doc["current"], doc["daily"]
        current = Current(
            valid_at=datetime.fromisoformat(cur["time"]).replace(tzinfo=TZ),
            code=int(_number(cur["weather_code"])),
            temperature=_number(cur["temperature_2m"]),
            night=not _number(cur["is_day"]),
        )
        days = tuple(
            Day(date.fromisoformat(d), int(_number(c)), _number(lo), _number(hi))
            for d, c, lo, hi in zip(daily["time"], daily["weather_code"],
                                    daily["temperature_2m_min"], daily["temperature_2m_max"],
                                    strict=True))
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise WeatherError(f"unexpected answer from {SERVICE}: {e!r}") from None
    if not days:
        raise WeatherError(f"{SERVICE} sent no daily forecast")
    return Forecast(fetched, current, days[:DAYS])


class Weather:
    """Forecasts by place, cached per rounded coordinates. `get` and `clock` can be replaced."""

    def __init__(self, get: Callable[[str, str], bytes] = http_get,
                 clock: Callable[[], float] = time.time):
        self.get, self.clock = get, clock
        self._cache: OrderedDict[tuple[float, float], Forecast] = OrderedDict()
        self._lock = threading.Lock()

    def forecast(self, lat: float, lon: float) -> tuple[Forecast, bool]:
        """(forecast, stale). Serves the cache for TTL seconds; if the provider fails, an
        older forecast for at most MAX_STALE seconds (stale=True), and never one that
        starts before today in Switzerland."""
        key = (round(lat, 2), round(lon, 2))
        now = self.clock()
        with self._lock:
            hit = self._cache.get(key)
        if hit and now - hit.fetched < TTL and self._current(hit, now):
            return hit, False
        query = urllib.parse.urlencode({
            "latitude": f"{key[0]:.2f}", "longitude": f"{key[1]:.2f}",
            "current": "temperature_2m,weather_code,is_day",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min",
            "timezone": "Europe/Zurich", "forecast_days": DAYS})
        try:
            fresh = parse(self.get(f"{URL}?{query}", SERVICE), now)
            if not self._current(fresh, now):
                raise WeatherError(f"{SERVICE} sent a forecast that does not start today")
        except SourceError as e:
            if hit and now - hit.fetched <= MAX_STALE and self._current(hit, now):
                return hit, True
            raise e if isinstance(e, WeatherError) else WeatherError(str(e)) from None
        with self._lock:
            self._cache[key] = fresh
            self._cache.move_to_end(key)
            while len(self._cache) > CACHE_SIZE:
                self._cache.popitem(last=False)
        return fresh, False

    @staticmethod
    def _current(f: Forecast, now: float) -> bool:
        """Does the first day of `f` equal today in Switzerland?"""
        return f.days[0].date == datetime.fromtimestamp(now, TZ).date()
