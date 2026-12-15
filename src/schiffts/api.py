"""A small HTTP API (WSGI, stdlib only): the answer of `schiffts --json` for any point.

For private use: every /v1 request needs a secret token, because the data comes
from the MeteoSwiss website (see PLAN-api.md, "Data rights"). Run it with
`schiffts-api`, or with any WSGI server: `waitress-serve --call schiffts.api:create_app`.

    GET /v1/rain?lat=47.37&lon=8.54[&hours=2][&past=0.5]   the `--json` document, plus extras
    GET /v1/rain?place=Zürich                              the same, for a named place
    GET /v1/rain.txt?...                                   the summary line, as text
    GET /v1/esp?...                                        a few integers for a microcontroller
    GET /v1/weather?place=Zürich | ?lat=..&lon=..          current weather and 3 days, with icon links
    GET /v1/weather.esp?...                                the same as a few integers (icon IDs)
    GET /icons/weather/NAME.svg                            a weather icon (no token)
    GET /v1/status                                         state of the data
    GET /healthz                                           200 if the data is fresh (no token)

Token: `Authorization: Bearer TOKEN` or `?token=TOKEN`. The query string is never logged.
Errors: JSON {"error": {"code", "message"}} with the status codes listed in `ApiError` uses.
"""

from __future__ import annotations

import argparse
import hmac
import json
import logging
import math
import os
import sys
import threading
import time
from collections import OrderedDict
from http import HTTPStatus
from typing import Callable
from urllib.parse import parse_qs

from schiffts import __version__, config, icons, report, weather
from schiffts.forecast import summarize
from schiffts.geo import GeocodeError, Place, check_coordinates, geocode
from schiffts.source_web import OutOfAreaError, SourceError, WebSource
from schiffts.weather import Weather, WeatherError

log = logging.getLogger("schiffts.api")

REFRESH_EVERY = 30       # seconds between looks for a newer frame list
STALE_AFTER = 15 * 60    # data older than this is flagged `stale`
DOWN_AFTER = 30 * 60     # /healthz fails after this
MAX_QUERY = 512          # bytes
MAX_HOURS = 6.0          # frames stay in memory (2–9 MB each): 30 h would need over a gigabyte
RESULT_CACHE = 10_000    # entries
ATTRIBUTION = "Source: MeteoSwiss"
MIN_TOKEN = 16


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str, headers: dict | None = None):
        super().__init__(message)
        self.status, self.code, self.message, self.headers = status, code, message, headers or {}


class RateLimit:
    """Token bucket per client: `per_min` requests a minute, bursts of `burst`."""

    def __init__(self, per_min: float, burst: int, clock: Callable[[], float] = time.time):
        self.rate, self.burst, self.clock = per_min / 60, burst, clock
        self._buckets: dict[str, tuple[float, float]] = {}
        self._lock = threading.Lock()

    def take(self, client: str) -> float:
        """0 if allowed, else seconds to wait."""
        now = self.clock()
        with self._lock:
            tokens, then = self._buckets.get(client, (self.burst, now))
            tokens = min(self.burst, tokens + (now - then) * self.rate)
            if tokens >= 1:
                allowed, wait = True, 0.0
                tokens -= 1
            else:
                allowed, wait = False, (1 - tokens) / self.rate
            self._buckets[client] = (tokens, now)
            if len(self._buckets) > 10_000:  # forget clients that are back at a full bucket
                self._buckets = {c: v for c, v in self._buckets.items()
                                 if v[0] + (now - v[1]) * self.rate < self.burst}
        return 0.0 if allowed else wait


class App:
    """The WSGI application. `source` and `geocoder` can be replaced, e.g. in tests."""

    def __init__(self, token: str, source: WebSource | None = None,
                 geocoder: Callable[[str], Place] = geocode,
                 weather: Weather | None = None,
                 clock: Callable[[], float] = time.time,
                 max_hours: float = MAX_HOURS, per_min: float = 60, burst: int = 20):
        if len(token) < MIN_TOKEN:
            raise ValueError(f"the token must have at least {MIN_TOKEN} characters")
        self.token = token.encode()
        self.source = source or WebSource()
        self.geocoder, self.clock = geocoder, clock
        self.weather = weather or Weather(clock=clock)
        self.max_hours = max_hours
        self.limit = RateLimit(per_min, burst, clock)
        self._refresh_lock = threading.Lock()
        self._refreshed = -math.inf   # when we last looked for new data
        self.last_ok: float | None = None
        self.last_error: str | None = None
        self._results: dict = {}
        self._version: str | None = None  # data version the cached results belong to
        self._places: OrderedDict[str, Place] = OrderedDict()

    # data --------------------------------------------------------------------
    def ensure_fresh(self) -> None:
        """Look for a newer frame list at most every REFRESH_EVERY seconds.

        Only one request does it, and the others keep using the current data.
        Before the first load they wait for it."""
        if self.clock() - self._refreshed < REFRESH_EVERY:
            return
        if not self._refresh_lock.acquire(blocking=self.last_ok is None):
            return
        try:
            if self.clock() - self._refreshed < REFRESH_EVERY:
                return
            now = self.clock()
            self.source.warnings.clear()
            try:
                self.source.refresh()
            except SourceError as e:
                self.last_error = str(e)
                log.warning("refresh failed: %s", e)
            else:
                if self.source.version != self._version:
                    self._results = {}  # new data: cached answers are out of date
                    self._version = self.source.version
                self.last_ok, self.last_error = now, None
            self._refreshed = now
        finally:
            self._refresh_lock.release()

    @property
    def stale(self) -> bool:
        return self.last_ok is not None and self.clock() - self.last_ok > STALE_AFTER

    def place_for(self, query: str) -> Place:
        if query in self._places:
            self._places.move_to_end(query)
            return self._places[query]
        try:
            place = self.geocoder(query)
        except OutOfAreaError as e:
            raise ApiError(422, "outside_area", str(e)) from None
        except GeocodeError as e:
            raise ApiError(404, "place_not_found", str(e)) from None
        except SourceError as e:
            raise ApiError(503, "geocoder_unavailable", str(e)) from None
        self._places[query] = place
        if len(self._places) > 1000:
            self._places.popitem(last=False)
        return place

    def answer(self, place: Place, hours: float, past: float):
        """(summary, samples, generated) for a place; shared by requests in the same 1 km cell."""
        x, y = place.lv03_km()
        key = (int(x), int(y), hours, past)
        hit = self._results.get(key)
        if hit and self.clock() - hit[2] < REFRESH_EVERY:
            return hit
        try:
            samples = self.source.timeline(x, y, now=self.clock(), past_h=past, hours_h=hours)
        except OutOfAreaError as e:
            raise ApiError(422, "outside_area", str(e)) from None
        except SourceError as e:
            raise ApiError(503, "no_data", str(e)) from None
        generated = self.clock()
        result = (summarize(samples, hours), samples, generated)
        if len(self._results) >= RESULT_CACHE:
            self._results.clear()
        self._results[key] = result
        return result

    # request parsing -----------------------------------------------------------
    def check_token(self, environ, params) -> None:
        header = environ.get("HTTP_AUTHORIZATION", "")
        given = header[7:].strip() if header[:7].lower() == "bearer " else params.get("token", "")
        if not hmac.compare_digest(given.encode(), self.token):
            raise ApiError(401, "unauthorized", "missing or wrong token",
                           {"WWW-Authenticate": "Bearer"})

    def client(self, environ) -> str:
        addr = environ.get("REMOTE_ADDR", "")
        if addr in ("127.0.0.1", "::1"):  # behind our own reverse proxy: it appends the real client
            forwarded = environ.get("HTTP_X_FORWARDED_FOR", "")
            if forwarded:
                return forwarded.split(",")[-1].strip()
        return addr

    def request_place(self, params: dict[str, str]) -> tuple[Place, float, float]:
        """(place, hours, past) for the rain endpoints."""
        def number(name: str, default: float, check) -> float:
            if name not in params:
                return default
            try:
                value = float(params[name])
            except ValueError:
                raise ApiError(400, "bad_request", f"{name} is not a number") from None
            try:
                return check(value)
            except ValueError as e:
                raise ApiError(400, "bad_request", str(e)) from None

        hours = number("hours", config.DEFAULT_HOURS, config.check_hours)
        past = number("past", config.DEFAULT_PAST, config.check_past)
        if hours > self.max_hours:
            raise ApiError(400, "bad_request", f"hours must be at most {self.max_hours:g} on this server")
        return self.parse_place(params), hours, past

    def parse_place(self, params: dict[str, str]) -> Place:
        """The place named by `place` or by `lat` and `lon`."""
        if "place" in params:
            if "lat" in params or "lon" in params:
                raise ApiError(400, "bad_request", "use either place or lat/lon")
            query = params["place"].strip()
            if not query or len(query) > 100:
                raise ApiError(400, "bad_request", "place must have 1 to 100 characters")
            return self.place_for(query)
        if "lat" not in params or "lon" not in params:
            raise ApiError(400, "bad_request", "give place, or lat and lon")
        try:
            lat, lon = float(params["lat"]), float(params["lon"])
        except ValueError:
            raise ApiError(400, "bad_request", "lat and lon must be numbers") from None
        try:
            check_coordinates(lat, lon)  # also rejects nan and inf
        except OutOfAreaError as e:
            raise ApiError(422, "outside_area", str(e)) from None
        except ValueError as e:
            raise ApiError(400, "bad_request", str(e)) from None
        return Place.at(lat, lon, params.get("name", "")[:100])

    # endpoints ---------------------------------------------------------------
    def lookup(self, params):
        """(place, summary, samples, generated) for a request."""
        place, hours, past = self.request_place(params)
        self.ensure_fresh()
        return (place, *self.answer(place, hours, past))

    def rain(self, params):
        place, summary, samples, generated = self.lookup(params)
        x, y = place.lv03_km()
        doc = report.document(place, summary, samples, generated, list(self.source.warnings))
        doc.update(data_version=self.source.version,
                   source={"measurement": "meteoswiss-web", "forecast": "meteoswiss-web"},
                   attribution=ATTRIBUTION, cell={"x": int(x), "y": int(y)}, stale=self.stale)
        return doc

    def rain_text(self, params) -> str:
        return self.lookup(params)[1].text + "\n"

    def esp(self, params):
        _, summary, _, generated = self.lookup(params)
        return {**report.compact(summary, generated), "stale": int(self.stale)}

    def forecast(self, params):
        """(place, forecast, stale) for the weather endpoints."""
        place = self.parse_place(params)
        try:
            forecast, stale = self.weather.forecast(place.lat, place.lon)
        except WeatherError as e:
            log.warning("weather unavailable: %s", e)
            raise ApiError(503, "weather_unavailable", "no weather forecast available") from None
        return place, forecast, stale

    def weather_doc(self, params):
        place, f, stale = self.forecast(params)
        cur = f.current
        text, icon = weather.describe(cur.code, cur.night)
        return {
            "place": {"name": place.name, "lat": place.lat, "lon": place.lon},
            "current": {"valid_at": cur.valid_at.isoformat(), "code": cur.code, "condition": text,
                        "temperature_c": cur.temperature, "icon_url": icon_url(icon)},
            "daily": [{"date": d.date.isoformat(), "code": d.code,
                       "condition": weather.describe(d.code)[0], "low_c": d.low, "high_c": d.high,
                       "icon_url": icon_url(weather.describe(d.code)[1])} for d in f.days],
            "attribution": weather.ATTRIBUTION, "stale": stale,
        }

    def weather_esp(self, params):
        """Integers only. ic/di are icon IDs (see icons.NAMES): now, and per day.
        t temperature now; hi/lo per day, rounded to whole degrees."""
        _, f, stale = self.forecast(params)
        cur = f.current
        return {"ic": icons.icon_id(weather.describe(cur.code, cur.night)[1]),
                "t": round(cur.temperature),
                "di": [icons.icon_id(weather.describe(d.code)[1]) for d in f.days],
                "hi": [round(d.high) for d in f.days],
                "lo": [round(d.low) for d in f.days],
                "stale": int(stale)}

    def status(self) -> dict:
        self.ensure_fresh()
        now = self.clock()
        latest = None
        if self.last_ok is not None:
            try:
                latest = max((p.timestamp for p in self.source.pictures() if p.kind == "measurement"),
                             default=None)
            except SourceError:
                pass
        state = ("down" if self.last_ok is None else
                 "degraded" if self.stale or self.last_error else "ok")
        return {"status": state, "data_version": self.source.version,
                "latest_measurement": report.iso(latest) if latest else None,
                "last_refresh": report.iso(self.last_ok) if self.last_ok else None,
                "last_error": self.last_error, "warnings": list(self.source.warnings),
                "version": __version__, "checked_at": report.iso(now)}

    def healthy(self) -> bool:
        self.ensure_fresh()
        return self.last_ok is not None and self.clock() - self.last_ok <= DOWN_AFTER

    # WSGI --------------------------------------------------------------------
    def route(self, environ) -> tuple[int, str, bytes, dict]:
        path = environ.get("PATH_INFO", "")
        if environ.get("REQUEST_METHOD") not in ("GET", "HEAD"):
            raise ApiError(405, "method_not_allowed", "GET only", {"Allow": "GET, HEAD"})
        query = environ.get("QUERY_STRING", "")
        if len(query) > MAX_QUERY:
            raise ApiError(414, "bad_request", "query string too long")
        if path == "/healthz":
            ok = self.healthy()
            return (200 if ok else 503), "text/plain; charset=utf-8", (b"ok\n" if ok else b"no recent data\n"), {}
        if path.startswith("/icons/weather/"):
            return self.icon(path[len("/icons/weather/"):])
        if not path.startswith("/v1/"):
            raise ApiError(404, "not_found", f"no such path: {path[:50]}")
        params = {k: v[0] for k, v in parse_qs(query, keep_blank_values=True).items()}
        self.check_token(environ, params)
        wait = self.limit.take(self.client(environ))
        if wait:
            raise ApiError(429, "rate_limited", "too many requests",
                           {"Retry-After": str(math.ceil(wait))})
        if path == "/v1/rain":
            return 200, "application/json", dumps(self.rain(params), indent=2), {}
        if path == "/v1/rain.txt":
            return 200, "text/plain; charset=utf-8", self.rain_text(params).encode(), {}
        if path == "/v1/esp":
            return 200, "application/json", dumps(self.esp(params)), {}
        if path == "/v1/weather":
            return 200, "application/json", dumps(self.weather_doc(params), indent=2), {}
        if path == "/v1/weather.esp":
            return 200, "application/json", dumps(self.weather_esp(params)), {}
        if path == "/v1/status":
            return 200, "application/json", dumps(self.status(), indent=2), {"Cache-Control": "no-store"}
        raise ApiError(404, "not_found", f"no such path: {path[:50]}")

    @staticmethod
    def icon(filename: str) -> tuple[int, str, bytes, dict]:
        name = filename.removesuffix(".svg")
        if not filename.endswith(".svg") or name not in icons.NAMES:  # only known names
            raise ApiError(404, "not_found", "no such icon")
        return (200, "image/svg+xml", icons.svg(name).encode(),
                {"Cache-Control": "public, max-age=86400"})

    def __call__(self, environ, start_response):
        started = time.perf_counter()
        try:
            status, ctype, body, headers = self.route(environ)
        except ApiError as e:
            status, ctype, headers = e.status, "application/json", dict(e.headers)
            body = dumps({"error": {"code": e.code, "message": e.message}}, indent=2)
        except Exception:  # never leak internals
            log.exception("unexpected error")
            status, ctype, headers = 500, "application/json", {}
            body = dumps({"error": {"code": "internal", "message": "internal error"}}, indent=2)
        headers.setdefault("Cache-Control", "private, max-age=30" if status == 200 else "no-store")
        headers.update({"Content-Type": ctype, "Content-Length": str(len(body)),
                        "X-Content-Type-Options": "nosniff"})
        if environ.get("REQUEST_METHOD") == "HEAD":
            body = b""
        log.info("%s %s %d %.0f ms", environ.get("REQUEST_METHOD"), environ.get("PATH_INFO", "")[:60],
                 status, (time.perf_counter() - started) * 1000)
        start_response(f"{status} {HTTPStatus(status).phrase}", list(headers.items()))
        return [body]


def icon_url(name: str) -> str:
    return f"/icons/weather/{name}.svg"


def dumps(doc, indent: int | None = None) -> bytes:
    if indent is None:
        return json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode()
    return (json.dumps(doc, ensure_ascii=False, indent=indent) + "\n").encode()


# --- running ------------------------------------------------------------------
def create_app() -> App:
    """From the environment: SCHIFFTS_API_TOKEN (required), SCHIFFTS_API_MAX_HOURS."""
    token = os.environ.get("SCHIFFTS_API_TOKEN", "")
    if not token:
        raise SystemExit("schiffts-api: set SCHIFFTS_API_TOKEN (at least 16 characters, "
                         "for example `python3 -c 'import secrets; print(secrets.token_urlsafe(24))'`)")
    try:
        max_hours = float(os.environ.get("SCHIFFTS_API_MAX_HOURS", MAX_HOURS))
        return App(token, max_hours=config.check_hours(max_hours))
    except ValueError as e:
        raise SystemExit(f"schiffts-api: {e}") from None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="schiffts-api", description="HTTP API for schiffts (private use).")
    ap.add_argument("--host", default="127.0.0.1", help="address to listen on (default: 127.0.0.1; "
                    "put a TLS reverse proxy in front)")
    ap.add_argument("--port", type=int, default=8080)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    app = create_app()
    try:
        from waitress import serve
    except ImportError:
        from wsgiref.simple_server import WSGIRequestHandler, make_server

        class Quiet(WSGIRequestHandler):  # the default log line would contain the token
            def log_message(self, *args):
                pass

        print("schiffts-api: waitress is not installed (pip install 'schiffts[api]'); "
              "using the single-threaded development server", file=sys.stderr)
        server = make_server(args.host, args.port, app, handler_class=Quiet)
        print(f"listening on http://{args.host}:{args.port}", file=sys.stderr)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        return 0
    print(f"listening on http://{args.host}:{args.port}", file=sys.stderr)
    serve(app, host=args.host, port=args.port, threads=args.threads, ident="schiffts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
