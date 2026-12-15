"""The HTTP API: the WSGI app called directly, with a fake source and geocoder (no network)."""

import io
import logging
import json
import tempfile
import unittest
from pathlib import Path

from test_forecast import MIN, T0, timeline
from test_source_web import LAST_MEAS, Clock, FakeSite
from test_weather import NOON, Fetch, answer

from schiffts import api, icons
from schiffts.geo import GeocodeError, Place
from schiffts.source_web import OutOfAreaError, SourceError, WebSource
from schiffts.weather import Weather

logging.disable(logging.WARNING)  # the app logs every request

TOKEN = "t" * 24
BERN = Place("Bern (BE)", 46.9546, 7.4207)


class FakeSource:
    version = "v1"

    def __init__(self):
        self.samples = timeline("...", "....1221.....")
        self.warnings: list[str] = []
        self.calls = 0
        self.fail_refresh: SourceError | None = None
        self.fail_timeline: SourceError | None = None

    def refresh(self):
        if self.fail_refresh:
            raise self.fail_refresh

    def timeline(self, x, y, now=None, past_h=0.5, hours_h=2, types=True):
        self.calls += 1
        if self.fail_timeline:
            raise self.fail_timeline
        return list(self.samples)

    def pictures(self):
        return []


def geocoder(query):
    if query == "Bern":
        return BERN
    if query == "Wien":
        raise OutOfAreaError("Wien is outside the MeteoSwiss radar area")
    raise GeocodeError(f"no place found for {query!r}")


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.now = T0 + 3 * MIN
        self.source = FakeSource()
        self.app = api.App(TOKEN, self.source, geocoder, clock=lambda: self.now, per_min=60, burst=20)

    def get(self, path, query="", method="GET", headers=None, token=True, addr="203.0.113.7"):
        if token and "token=" not in query:
            query = f"token={TOKEN}&{query}" if query else f"token={TOKEN}"
        environ = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
                   "REMOTE_ADDR": addr, "wsgi.input": io.BytesIO()}
        environ.update(headers or {})
        out = {}

        def start(status, hdrs):
            out["status"], out["headers"] = int(status.split()[0]), dict(hdrs)

        body = b"".join(self.app(environ, start))
        return out["status"], out["headers"], body

    def json(self, *a, **k):
        status, headers, body = self.get(*a, **k)
        return status, json.loads(body)


class RainTest(ApiTestCase):
    def test_json_by_coordinates(self):
        status, doc = self.json("/v1/rain", "lat=46.9546&lon=7.4207")
        self.assertEqual(status, 200)
        self.assertEqual(doc["summary"], "Dry. Rain expected from 20:05 until 20:25, peak 1–2 mm/h.")
        self.assertEqual(doc["place"]["name"], "46.9546, 7.4207")
        self.assertEqual(doc["attribution"], "Source: MeteoSwiss")
        self.assertEqual(doc["data_version"], "v1")
        self.assertFalse(doc["stale"])
        self.assertEqual(set(doc["cell"]), {"x", "y"})
        self.assertEqual(len(doc["frames"]), len(self.source.samples))

    def test_same_document_as_cli_json(self):
        from schiffts import cli
        _, doc = self.json("/v1/rain", "place=Bern")
        cli_doc = json.loads(cli.render_json(BERN, api.summarize(self.source.samples, 2),
                                             self.source.samples, doc_time(doc), []))
        for key in cli_doc:
            self.assertEqual(doc[key], cli_doc[key], key)

    def test_place_is_geocoded_once(self):
        calls = []
        self.app.geocoder = lambda q: calls.append(q) or BERN
        self.json("/v1/rain", "place=Bern")
        self.json("/v1/rain", "place=Bern")
        self.assertEqual(calls, ["Bern"])

    def test_text(self):
        status, headers, body = self.get("/v1/rain.txt", "place=Bern")
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/plain"))
        self.assertEqual(body.decode(), "Dry. Rain expected from 20:05 until 20:25, peak 1–2 mm/h.\n")

    def test_results_shared_within_a_cell_and_refreshed(self):
        self.json("/v1/rain", "lat=46.9546&lon=7.4207")
        self.json("/v1/rain", "lat=46.9547&lon=7.4208")  # same 1 km cell
        self.assertEqual(self.source.calls, 1)
        self.now += api.REFRESH_EVERY + 1
        self.json("/v1/rain", "lat=46.9546&lon=7.4207")
        self.assertEqual(self.source.calls, 2)

    def test_hours_and_past_are_passed_on(self):
        seen = []
        original = self.source.timeline
        self.source.timeline = lambda *a, **k: seen.append(k) or original(*a, **k)
        self.json("/v1/rain", "place=Bern&hours=4&past=1")
        self.assertEqual((seen[0]["hours_h"], seen[0]["past_h"]), (4, 1))

    def test_head_has_no_body(self):
        status, headers, body = self.get("/v1/rain.txt", "place=Bern", method="HEAD")
        self.assertEqual((status, body), (200, b""))
        self.assertGreater(int(headers["Content-Length"]), 0)


def doc_time(doc) -> float:
    from datetime import datetime
    return datetime.fromisoformat(doc["generated_at"]).timestamp()


class EspTest(ApiTestCase):
    def esp(self, meas, fc, types=None):
        self.source.samples = timeline(meas, fc, types=types)
        status, headers, body = self.get("/v1/esp", "place=Bern")
        self.assertEqual(status, 200)
        self.assertNotIn(b" ", body)  # compact
        return json.loads(body)

    def test_dry_with_rain_coming(self):
        d = self.esp("...", "....1221.....")  # now 19:43; rain from 20:05
        self.assertEqual((d["wet"], d["lvl"], d["out"], d["in"], d["peak"], d["ty"]), (0, 0, -1, 22, 2, 0))

    def test_wet_now(self):
        d = self.esp("..2", "22....", types={0: "snow"})
        self.assertEqual((d["wet"], d["lvl"], d["in"], d["peak"], d["ty"]), (1, 2, -1, 2, 2))
        self.assertEqual(d["out"], 12)  # stops 19:55, now 19:43

    def test_dry_all_along(self):
        d = self.esp("...", ".......")
        self.assertEqual((d["wet"], d["in"], d["out"], d["peak"]), (0, -1, -1, 0))

    def test_stale_flag(self):
        self.assertEqual(self.esp("...", "..")["stale"], 0)


class WeatherTest(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.fetch = Fetch()
        self.app.weather = Weather(self.fetch, lambda: NOON)

    def test_weather_document(self):
        status, doc = self.json("/v1/weather", "place=Bern")
        self.assertEqual(status, 200)
        self.assertEqual(doc["place"]["name"], "Bern (BE)")
        self.assertEqual(doc["current"]["condition"], "Overcast")
        self.assertEqual(doc["current"]["icon_url"], "/icons/weather/overcast.svg")
        self.assertEqual(doc["current"]["temperature_c"], 6.9)
        self.assertEqual([d["date"] for d in doc["daily"]], ["2026-12-14", "2026-12-15", "2026-12-16"])
        self.assertEqual(doc["daily"][1]["icon_url"], "/icons/weather/rain.svg")
        self.assertEqual((doc["daily"][2]["low_c"], doc["daily"][2]["high_c"]), (-1.2, 2.5))
        self.assertIn("Open-Meteo", doc["attribution"])
        self.assertFalse(doc["stale"])

    def test_coordinates_and_night_icon(self):
        self.fetch.body = answer(code=0, is_day=0)
        status, doc = self.json("/v1/weather", "lat=46.95&lon=7.44")
        self.assertEqual(status, 200)
        self.assertEqual(doc["current"]["icon_url"], "/icons/weather/clear-night.svg")
        self.assertIn("latitude=46.95", self.fetch.urls[0])

    def test_every_icon_url_is_served(self):
        _, doc = self.json("/v1/weather", "place=Bern")
        for url in [doc["current"]["icon_url"]] + [d["icon_url"] for d in doc["daily"]]:
            status, headers, body = self.get(url, token=False)
            self.assertEqual((status, headers["Content-Type"]), (200, "image/svg+xml"))
            self.assertTrue(body.startswith(b"<svg"))

    def test_esp_document_is_integers_with_icon_ids(self):
        status, doc = self.json("/v1/weather.esp", "place=Bern")
        self.assertEqual(status, 200)
        self.assertEqual(doc, {"ic": icons.icon_id("overcast"), "t": 7,
                               "di": [icons.icon_id(n) for n in ("overcast", "rain", "snow")],
                               "hi": [10, 8, 2], "lo": [4, 3, -1], "stale": 0})

    def test_stale_flag(self):
        self.json("/v1/weather", "place=Bern")
        self.fetch.error = SourceError("down")
        self.app.weather.clock = lambda: NOON + 20 * 60
        _, doc = self.json("/v1/weather.esp", "place=Bern")
        self.assertEqual(doc["stale"], 1)

    def test_provider_failure_is_503(self):
        self.fetch.error = SourceError("down")
        status, doc = self.json("/v1/weather", "place=Bern")
        self.assertEqual((status, doc["error"]["code"]), (503, "weather_unavailable"))
        self.assertNotIn("down", json.dumps(doc))

    def test_bad_requests_reuse_the_place_rules(self):
        self.assertEqual(self.json("/v1/weather", "place=Bern&lat=46.9&lon=7.4")[0], 400)
        self.assertEqual(self.json("/v1/weather", "lat=46.9")[0], 400)
        self.assertEqual(self.json("/v1/weather", "lat=abc&lon=7.4")[0], 400)
        self.assertEqual(self.json("/v1/weather", "place=Nowhere")[1]["error"]["code"], "place_not_found")
        self.assertEqual(self.json("/v1/weather", "place=Wien")[0], 422)
        self.assertEqual(self.fetch.urls, [])

    def test_needs_a_token_but_icons_do_not(self):
        self.assertEqual(self.get("/v1/weather", "place=Bern", token=False)[0], 401)
        self.assertEqual(self.get("/icons/weather/rain.svg", token=False)[0], 200)

    def test_icon_route_serves_only_known_names(self):
        status, headers, _ = self.get("/icons/weather/rain.svg", method="HEAD", token=False)
        self.assertEqual((status, headers["Cache-Control"]), (200, "public, max-age=86400"))
        for path in ("/icons/weather/", "/icons/weather/rain", "/icons/weather/rain.png",
                     "/icons/weather/../../etc/passwd", "/icons/weather/%2e%2e/x.svg",
                     "/icons/weather/nope.svg", "/icons/weather/rain.svg/x"):
            self.assertEqual(self.get(path, token=False)[0], 404, path)

    def test_rain_endpoints_are_unchanged_and_do_not_need_weather(self):
        self.fetch.error = SourceError("down")
        self.assertEqual(self.json("/v1/rain", "place=Bern")[0], 200)
        self.assertEqual(self.json("/v1/esp", "place=Bern")[0], 200)
        self.assertEqual(self.get("/healthz", token=False)[0], 200)
        self.assertEqual(self.fetch.urls, [])


class ErrorTest(ApiTestCase):
    def assertError(self, status, code, *args, **kw):
        got, doc = self.json(*args, **kw)
        self.assertEqual((got, doc["error"]["code"]), (status, code), doc)
        return doc["error"]["message"]

    def test_token(self):
        self.assertError(401, "unauthorized", "/v1/rain", "place=Bern", token=False)
        self.assertError(401, "unauthorized", "/v1/rain", "place=Bern&token=nope")
        _, headers, _ = self.get("/v1/rain", "place=Bern", token=False)
        self.assertEqual(headers["WWW-Authenticate"], "Bearer")

    def test_bearer_header(self):
        status, _, _ = self.get("/v1/rain.txt", "place=Bern", token=False,
                                headers={"HTTP_AUTHORIZATION": f"Bearer {TOKEN}"})
        self.assertEqual(status, 200)

    def test_short_token_refused(self):
        with self.assertRaises(ValueError):
            api.App("short", self.source)

    def test_bad_parameters(self):
        for q in ("", "lat=47", "lon=8", "lat=abc&lon=8", "lat=95&lon=8", "lat=nan&lon=8",
                  "place=Bern&lat=47&lon=8", "place=", "place=Bern&hours=0", "place=Bern&hours=x",
                  "place=Bern&hours=7", "place=Bern&past=7", "place=Bern&past=-1"):
            with self.subTest(q):
                self.assertError(400, "bad_request", "/v1/rain", q)

    def test_hours_limit_is_configurable(self):
        self.app.max_hours = 30
        self.assertEqual(self.json("/v1/rain", "place=Bern&hours=30")[0], 200)

    def test_place_not_found(self):
        self.assertIn("xyz", self.assertError(404, "place_not_found", "/v1/rain", "place=xyz"))

    def test_outside_area(self):
        self.assertError(422, "outside_area", "/v1/rain", "place=Wien")
        self.assertError(422, "outside_area", "/v1/rain", "lat=48.2&lon=16.4")

    def test_geocoder_down(self):
        def down(q):
            raise SourceError("could not reach geo.admin.ch")
        self.app.geocoder = down
        self.assertError(503, "geocoder_unavailable", "/v1/rain", "place=Bern")

    def test_no_data(self):
        self.source.fail_timeline = SourceError("could not reach MeteoSwiss (down)")
        self.assertIn("MeteoSwiss", self.assertError(503, "no_data", "/v1/rain", "place=Bern"))

    def test_method_and_paths(self):
        self.assertError(405, "method_not_allowed", "/v1/rain", "place=Bern", method="POST")
        self.assertError(404, "not_found", "/nope", "")
        self.assertError(404, "not_found", "/v1/nope", "")

    def test_long_query(self):
        self.assertEqual(self.get("/v1/rain", "place=" + "a" * 600)[0], 414)

    def test_internal_errors_do_not_leak(self):
        self.source.timeline = lambda *a, **k: 1 / 0
        with self.assertLogs("schiffts.api", "ERROR"):
            status, doc = self.json("/v1/rain", "place=Bern")
        self.assertEqual((status, doc["error"]["message"]), (500, "internal error"))

    def test_rate_limit(self):
        codes = [self.get("/v1/rain.txt", "place=Bern")[0] for _ in range(22)]
        self.assertEqual(codes[:20], [200] * 20)
        self.assertEqual(codes[20:], [429, 429])
        _, headers, _ = self.get("/v1/rain.txt", "place=Bern")
        self.assertGreaterEqual(int(headers["Retry-After"]), 1)
        self.assertEqual(self.get("/v1/rain.txt", "place=Bern", addr="198.51.100.2")[0], 200)  # other client
        self.now += 60
        self.assertEqual(self.get("/v1/rain.txt", "place=Bern")[0], 200)

    def test_rate_limit_uses_forwarded_client_only_from_the_proxy(self):
        fwd = {"HTTP_X_FORWARDED_FOR": "198.51.100.9"}
        self.assertEqual(self.app.client({"REMOTE_ADDR": "127.0.0.1", **fwd}), "198.51.100.9")
        self.assertEqual(self.app.client({"REMOTE_ADDR": "203.0.113.7", **fwd}), "203.0.113.7")


class StatusTest(ApiTestCase):
    def test_ok(self):
        status, doc = self.json("/v1/status")
        self.assertEqual((status, doc["status"], doc["data_version"]), (200, "ok", "v1"))
        self.assertEqual(self.get("/healthz", token=False)[:1], (200,))

    def test_status_needs_token_but_healthz_does_not(self):
        self.assertEqual(self.get("/v1/status", token=False)[0], 401)
        self.assertEqual(self.get("/healthz", token=False)[0], 200)

    def test_down_before_first_load(self):
        self.source.fail_refresh = SourceError("could not reach MeteoSwiss (down)")
        status, doc = self.json("/v1/status")
        self.assertEqual(doc["status"], "down")
        self.assertIn("could not reach", doc["last_error"])
        self.assertEqual(self.get("/healthz", token=False)[0], 503)

    def test_degraded_keeps_serving_then_stale_then_down(self):
        self.assertEqual(self.json("/v1/rain", "place=Bern")[0], 200)
        self.source.fail_refresh = SourceError("could not reach MeteoSwiss (down)")
        self.now += api.REFRESH_EVERY + 1
        status, doc = self.json("/v1/rain", "place=Bern")
        self.assertEqual((status, doc["stale"]), (200, False))
        self.assertEqual(self.json("/v1/status")[1]["status"], "degraded")
        self.now += api.STALE_AFTER
        self.assertTrue(self.json("/v1/rain", "place=Bern")[1]["stale"])
        self.assertEqual(self.get("/healthz", token=False)[0], 200)
        self.now += api.DOWN_AFTER
        self.assertEqual(self.get("/healthz", token=False)[0], 503)

    def test_new_data_version_clears_results(self):
        self.json("/v1/rain", "place=Bern")
        self.source.version = "v2"
        self.now += api.REFRESH_EVERY + 1
        self.json("/v1/rain", "place=Bern")
        self.assertEqual(self.source.calls, 2)


class RealSourceTest(unittest.TestCase):
    """The app with a WebSource on the fake MeteoSwiss site."""

    def test_refresh_follows_versions_and_frees_frames(self):
        with tempfile.TemporaryDirectory() as tmp:
            site, clock = FakeSite(), Clock()
            source = WebSource(Path(tmp), fetch=site, clock=clock)
            app = api.App(TOKEN, source, geocoder, clock=clock)
            environ = {"REQUEST_METHOD": "GET", "PATH_INFO": "/v1/rain.txt", "REMOTE_ADDR": "1.2.3.4",
                       "QUERY_STRING": f"token={TOKEN}&lat=47.37&lon=8.54&hours=1"}
            out = []
            body = b"".join(app(environ, lambda s, h: out.append(s)))
            self.assertTrue(out[0].startswith("200"), body)
            self.assertEqual(source.version, "20261209_2031")
            held = len(source._frames)
            self.assertGreater(held, 0)
            # a newer frame list that names fewer frames: the others are dropped
            site.version = "20261209_2036"
            pics = json.loads(json.dumps(source.animation()))
            pics["map_images"][0]["pictures"] = pics["map_images"][0]["pictures"][:3]
            site.override["/en/animation.json"] = json.dumps(pics).encode()
            clock.t += 120
            source.refresh()
            self.assertEqual(source.version, "20261209_2036")
            self.assertLess(len(source._frames), held)

    def test_refresh_error_changes_nothing(self):
        site, clock = FakeSite(), Clock()
        source = WebSource(False, fetch=site, clock=clock)  # no disk cache: errors are not masked
        source.refresh()
        before = source.animation()
        site.fail = {"versions.json"}
        clock.t += 120
        with self.assertRaises(SourceError):
            source.refresh()
        self.assertIs(source.animation(), before)


if __name__ == "__main__":
    unittest.main()
