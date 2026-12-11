"""Data from the MeteoSwiss website (internal, unofficial format; see PLAN.md).

1. /product/output/versions.json → version of "precipitation/animation" (changes
   every few minutes; the server says max-age=60).
2. .../version__<v>/en/animation.json → the frame list (immutable: versioned path).
3. Frame JSONs: radar measurements and INCA forecasts (immutable: timestamped or
   versioned paths; the server says max-age=86400).

Everything is cached on disk in ~/.cache/schiffts (or $SCHIFFTS_CACHE_DIR):
versions.json for 60 s, everything else until it is pruned after 2 days.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from schiffts import __version__
from schiffts.decode import DecodeError, Frame
from schiffts.legend import Band

BASE = "https://www.meteoschweiz.admin.ch"
VERSIONS_PATH = "/product/output/versions.json"
ANIMATION_PATH = "/product/output/precipitation/animation/version__{v}/en/animation.json"
USER_AGENT = f"schiffts/{__version__}"
TIMEOUT = 15
RETRIES = 2
VERSIONS_TTL = 60
PRUNE_AGE = 2 * 24 * 3600
WORKERS = 8

# Order in which precipitation types are reported if several frames cover a point:
# the most hazardous first.
TYPE_ORDER = (("freezing rain", "freezingrain_url"), ("snow", "snow_url"), ("sleet", "snowrain_url"))


class SourceError(Exception):
    """The data could not be fetched or did not have the expected format."""


class OutOfAreaError(SourceError):
    """The point lies outside the radar grid."""


@dataclass(frozen=True)
class Picture:
    timestamp: int  # Unix seconds (UTC)
    kind: str       # "measurement" | "forecast"
    rain_url: str
    snow_url: str | None = None
    snowrain_url: str | None = None
    freezingrain_url: str | None = None


@dataclass(frozen=True)
class Sample:
    """Precipitation at one point and time: the common interface for data sources."""

    timestamp: int
    kind: str                 # "measurement" | "forecast"
    band: Band | None         # None = dry (below 0.2 mm/h)
    ptype: str | None = None  # "snow" | "sleet" | "freezing rain"; forecast frames only


# --- HTTP ---------------------------------------------------------------------
def http_get(url: str, service: str = "MeteoSwiss") -> bytes:
    """GET with a timeout and retries for network errors and 5xx. Raises SourceError.

    `service` names the server in error messages."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(RETRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == RETRIES:
                raise SourceError(f"{service} returned HTTP {e.code} for {url}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == RETRIES:
                reason = getattr(e, "reason", e)
                raise SourceError(f"could not reach {service} ({reason})") from None
        time.sleep(1 + attempt)
    raise AssertionError("unreachable")


# --- selection ----------------------------------------------------------------
def select_window(pictures: list[Picture], now: float, past_h: float, hours_h: float) -> list[Picture]:
    """Pictures to fetch for a window, sorted by time.

    Measurements from now - past to now; the latest measurement is always
    included, whatever `past_h` is. Forecasts only after the latest measurement
    (measurements win where they overlap), up to now + hours.
    """
    meas = sorted((p for p in pictures if p.kind == "measurement"), key=lambda p: p.timestamp)
    fc = sorted((p for p in pictures if p.kind == "forecast"), key=lambda p: p.timestamp)
    if not meas and not fc:
        return []
    last = meas[-1].timestamp if meas else now
    chosen = [p for p in meas if p.timestamp >= now - past_h * 3600] or meas[-1:]
    chosen += [p for p in fc if last < p.timestamp <= now + hours_h * 3600]
    return chosen


def fixture_name(path: str) -> str:
    """File name for a frame in tests/fixtures: the URL's file name, with
    `type_` in front for precipitation-type frames (snow_…, snowrain_…, freezingrain_…)."""
    name = path.rsplit("/", 1)[-1]
    return f"type_{name}" if "/precipitation/type/" in path else name


# --- source -------------------------------------------------------------------
def default_cache_dir() -> Path:
    env = os.environ.get("SCHIFFTS_CACHE_DIR")
    return Path(env) if env else Path.home() / ".cache" / "schiffts"


class WebSource:
    """MeteoSwiss website data with an on-disk cache.

    `fetch` (url → bytes) and `clock` can be replaced, e.g. in tests.
    `cache_dir=None` uses the default; pass `False` to disable the cache.
    `dump_dir` saves animation.json and every frame used, named like the test
    fixtures (see `fixture_name`).
    """

    def __init__(self, cache_dir: Path | None | bool = None,
                 fetch: Callable[[str], bytes] = http_get,
                 clock: Callable[[], float] = time.time,
                 dump_dir: Path | None = None):
        self.cache_dir = default_cache_dir() if cache_dir is None else (cache_dir or None)
        self.dump_dir = dump_dir
        self.fetch = fetch
        self.clock = clock
        self.warnings: list[str] = []
        self._animation: dict | None = None
        self.version: str | None = None  # of the frame list loaded
        self._frames: dict[str, Frame] = {}  # decoded frames, for this source's lifetime
        if self.cache_dir:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                self.prune()
            except OSError as e:
                self.warnings.append(f"cache disabled: {e}")
                self.cache_dir = None

    # cache -------------------------------------------------------------------
    def _cache_path(self, path: str) -> Path:
        assert self.cache_dir
        digest = hashlib.sha1(path.encode()).hexdigest()[:12]
        name = path.rsplit("/", 1)[-1] or "index"
        return self.cache_dir / f"{digest}-{name}"

    def prune(self) -> None:
        """Delete cache files older than PRUNE_AGE."""
        if not self.cache_dir:
            return
        limit = self.clock() - PRUNE_AGE
        for f in self.cache_dir.iterdir():
            try:
                if f.is_file() and f.stat().st_mtime < limit:
                    f.unlink()
            except OSError:
                pass

    def get_json(self, path: str, ttl: float | None = None):
        """JSON at a site path (or full URL). `ttl` None = immutable, cache until pruned.
        If a fetch with a TTL fails, a stale cached copy is used, with a warning."""
        cached = self._cache_path(path) if self.cache_dir else None
        stale = None
        if cached and cached.is_file():
            try:
                age = self.clock() - cached.stat().st_mtime
                data = json.loads(cached.read_bytes())
                if ttl is None or age < ttl:
                    return data
                stale = data
            except (OSError, ValueError):
                pass  # unreadable cache entry: fetch again
        url = path if path.startswith("http") else BASE + path
        try:
            raw = self.fetch(url)
        except SourceError as e:
            if stale is not None:
                self.warnings.append(f"{e}; using cached data")
                return stale
            raise
        try:
            data = json.loads(raw)
        except ValueError:
            raise SourceError(f"unexpected response from MeteoSwiss for {url} (not JSON)") from None
        if cached:
            try:
                tmp = cached.with_name(f"{cached.name}.{os.getpid()}.{threading.get_ident()}.tmp")
                tmp.write_bytes(raw)
                os.replace(tmp, cached)
                os.utime(cached, (self.clock(), self.clock()))
            except OSError:
                pass  # caching is best effort
        return data

    def _dump(self, name: str, data) -> None:
        if not self.dump_dir:
            return
        try:
            self.dump_dir.mkdir(parents=True, exist_ok=True)
            (self.dump_dir / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            raise SourceError(f"cannot write {self.dump_dir / name}: {e}") from None

    # frame list --------------------------------------------------------------
    def _load_animation(self) -> dict:
        versions = self.get_json(VERSIONS_PATH, ttl=VERSIONS_TTL)
        try:
            version = versions["precipitation/animation"]
        except (KeyError, TypeError):
            raise SourceError("unexpected format of versions.json (no precipitation/animation)") from None
        if not isinstance(version, str) or not version.replace("_", "").isalnum():
            raise SourceError(f"unexpected precipitation/animation version {version!r}")
        animation = self.get_json(ANIMATION_PATH.format(v=version))
        self._dump(f"animation_{version}.json", animation)
        self.version = version
        return animation

    def animation(self) -> dict:
        """The current animation.json (frame list, legend, cities)."""
        if self._animation is None:
            self._animation = self._load_animation()
        return self._animation

    def refresh(self) -> None:
        """Look for a newer frame list; for long-running processes (the API).

        Frames decoded earlier stay in memory only while the new list still
        names them, so memory does not grow. On error nothing changes."""
        animation = self._load_animation()
        self._animation = animation
        listed = {u for p in self.pictures()
                  for u in (p.rain_url, p.snow_url, p.snowrain_url, p.freezingrain_url) if u}
        self._frames = {u: f for u, f in list(self._frames.items()) if u in listed}

    def pictures(self) -> list[Picture]:
        try:
            raw = self.animation()["map_images"][0]["pictures"]
            pics = [Picture(timestamp=int(p["timestamp"]), kind=str(p["data_type"]),
                            rain_url=str(p["radar_url"]), snow_url=p.get("snow_url"),
                            snowrain_url=p.get("snowrain_url"),
                            freezingrain_url=p.get("freezingrain_url"))
                    for p in raw]
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise SourceError(f"unexpected format of animation.json ({e!r})") from None
        unknown = {p.kind for p in pics} - {"measurement", "forecast"}
        if unknown:
            raise SourceError(f"unexpected frame kinds in animation.json: {sorted(unknown)}")
        return sorted(pics, key=lambda p: p.timestamp)

    def cities(self) -> list[dict]:
        return self.animation().get("cities") or []

    # frames ------------------------------------------------------------------
    def frame(self, path: str) -> Frame:
        if path in self._frames:
            return self._frames[path]
        data = self.get_json(path)
        try:
            frame = Frame.from_json(data)
        except DecodeError as e:
            raise SourceError(f"unexpected frame format in {path}: {e}") from None
        self._dump(fixture_name(path), data)
        self._frames[path] = frame
        return frame

    def frames(self, paths: list[str]) -> list[Frame]:
        """Several frames, fetched in parallel, in the given order."""
        if len(paths) <= 1:
            return [self.frame(p) for p in paths]
        with ThreadPoolExecutor(min(WORKERS, len(paths))) as ex:
            return list(ex.map(self.frame, paths))

    def timeline(self, x: float, y: float, now: float | None = None,
                 past_h: float = 0.5, hours_h: float = 2, types: bool = True) -> list[Sample]:
        """Precipitation at LV03 (x_km, y_km) for the window, one sample per frame.

        Type frames are only fetched for wet forecast samples."""
        now = self.clock() if now is None else now
        pics = select_window(self.pictures(), now, past_h, hours_h)
        if not pics:
            raise SourceError("MeteoSwiss returned no frames")
        frames = self.frames([p.rain_url for p in pics])
        if not frames[0].grid.contains(x, y):
            raise OutOfAreaError(f"the place ({x:.1f}, {y:.1f} km LV03) is outside the radar area")
        bands = [f.band_at(x, y) for f in frames]
        ptypes: list[str | None] = [None] * len(pics)
        if types:
            wanted = [(k, name, getattr(p, attr)) for k, (p, b) in enumerate(zip(pics, bands))
                      if p.kind == "forecast" and b is not None
                      for name, attr in TYPE_ORDER if getattr(p, attr)]
            covered = self.frames([u for _, _, u in wanted])
            for (k, name, _), f in zip(wanted, covered):
                if ptypes[k] is None and f.covered_at(x, y):
                    ptypes[k] = name  # TYPE_ORDER: the first covering type wins
        return [Sample(p.timestamp, p.kind, b, t) for p, b, t in zip(pics, bands, ptypes)]
