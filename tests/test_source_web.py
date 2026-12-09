"""source_web against a fake MeteoSwiss site built from the fixtures (no network)."""

import json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from framekit import FIXTURES

from schiffts import source_web
from schiffts.source_web import (OutOfAreaError, Picture, SourceError, WebSource, http_get,
                                 select_window)

ANIMATION = json.loads((FIXTURES / "animation_20261209_2031.json").read_text())
LAST_MEAS = max(p["timestamp"] for p in ANIMATION["map_images"][0]["pictures"]
                if p["data_type"] == "measurement")
DAVOS, ZURICH, LUGANO = (783.5, 186.9), (683.2, 247.9), (717.6, 96.1)


class FakeSite:
    """Serves versions.json, animation.json and one fixture per frame kind; counts requests."""

    def __init__(self):
        self.calls: list[str] = []
        self.fail: set[str] = set()       # substrings of URLs that fail
        self.override: dict[str, bytes] = {}
        self.version = "20261209_2031"

    def __call__(self, url: str) -> bytes:
        self.calls.append(url)
        for key, body in self.override.items():
            if key in url:
                return body
        if any(f in url for f in self.fail):
            raise SourceError("could not reach MeteoSwiss (fake)")
        if url.endswith("/versions.json"):
            return json.dumps({"precipitation/animation": self.version}).encode()
        if url.endswith("/en/animation.json"):
            assert f"version__{self.version}/" in url
            return json.dumps(ANIMATION).encode()
        for marker, name in (("/radar_rzc.", "radar_rzc.20261209_1930.json"),
                             ("/rate_", "rate_20261210_2350.json"),
                             ("/snow_", "type_snow_20261209_2135.json"),
                             ("/snowrain_", "type_snowrain_20261210_2330.json"),
                             ("/freezingrain_", "type_freezingrain_20261209_2035.json")):
            if marker in url:
                return (FIXTURES / name).read_bytes()
        raise SourceError(f"HTTP 404 (fake) for {url}")

    def count(self, part: str) -> int:
        return sum(part in u for u in self.calls)


class Clock:
    def __init__(self, t: float = LAST_MEAS + 60):
        self.t = t

    def __call__(self) -> float:
        return self.t


class SourceTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Path(self.tmp.name)
        self.site = FakeSite()
        self.clock = Clock()

    def source(self, cache=True) -> WebSource:
        return WebSource(self.cache if cache else False, fetch=self.site, clock=self.clock)


class PicturesTest(SourceTestCase):
    def test_pictures(self):
        pics = self.source().pictures()
        self.assertEqual(len(pics), len(ANIMATION["map_images"][0]["pictures"]))
        self.assertEqual([p.timestamp for p in pics], sorted(p.timestamp for p in pics))
        self.assertEqual({p.kind for p in pics}, {"measurement", "forecast"})
        fc = next(p for p in pics if p.kind == "forecast")
        self.assertTrue(fc.snow_url and fc.snowrain_url and fc.freezingrain_url)
        meas = next(p for p in pics if p.kind == "measurement")
        self.assertIsNone(meas.snow_url)
        self.assertTrue(self.source().cities())

    def test_uses_english_frame_list(self):
        self.source().pictures()
        self.assertEqual(self.site.count("/en/animation.json"), 1)


class TimelineTest(SourceTestCase):
    def test_davos(self):
        samples = self.source().timeline(*DAVOS, past_h=0.5, hours_h=2)
        ts = [s.timestamp for s in samples]
        self.assertEqual(ts, sorted(ts))
        meas = [s for s in samples if s.kind == "measurement"]
        fc = [s for s in samples if s.kind == "forecast"]
        self.assertTrue(meas and fc)
        self.assertEqual(meas[-1].timestamp, LAST_MEAS)
        self.assertTrue(all(s.band.min == 2 and s.ptype is None for s in meas))  # radar fixture
        self.assertTrue(all(s.band.min == 1 and s.ptype == "snow" for s in fc))  # rate + snow fixtures

    def test_rain_without_type(self):
        samples = self.source().timeline(*ZURICH, past_h=0, hours_h=1)
        fc = [s for s in samples if s.kind == "forecast"]
        self.assertTrue(all(s.band.min == 0.2 and s.ptype is None for s in fc))

    def test_type_frames_only_for_wet_forecasts(self):
        samples = self.source().timeline(*LUGANO, past_h=0.5, hours_h=2)
        self.assertTrue(all(s.band is None for s in samples))
        self.assertEqual(self.site.count("/type/"), 0)

    def test_types_off(self):
        samples = self.source().timeline(*DAVOS, hours_h=1, types=False)
        self.assertTrue(all(s.ptype is None for s in samples))
        self.assertEqual(self.site.count("/type/"), 0)

    def test_only_window_frames_fetched(self):
        samples = self.source().timeline(*DAVOS, past_h=0.5, hours_h=1)
        frame_calls = self.site.count("/radar_rzc.") + self.site.count("/rate_")
        self.assertEqual(frame_calls, len(samples))
        self.assertLess(len(samples), 30)

    def test_decoded_frames_reused_within_a_source(self):
        src = self.source(cache=False)
        src.timeline(*DAVOS, hours_h=1)
        n = len(self.site.calls)
        src.timeline(*ZURICH, hours_h=1)
        self.assertEqual(self.site.count("/rate_") + self.site.count("/radar_rzc."),
                         sum(1 for u in self.site.calls[:n] if "/rate_" in u or "/radar_rzc." in u))

    def test_outside_area(self):
        with self.assertRaises(OutOfAreaError):
            self.source().timeline(0.0, 0.0)
        self.assertTrue(issubclass(OutOfAreaError, SourceError))


class CacheTest(SourceTestCase):
    def test_frames_are_cached_forever(self):
        self.source().timeline(*DAVOS, hours_h=1)
        first = len(self.site.calls)
        self.clock.t += 6 * 3600
        self.source().timeline(*DAVOS, now=LAST_MEAS + 60, hours_h=1)
        # only versions.json is fetched again (TTL expired); same version → no animation fetch
        self.assertEqual(self.site.calls[first:], [source_web.BASE + source_web.VERSIONS_PATH])

    def test_versions_ttl(self):
        self.source().pictures()
        self.source().pictures()
        self.assertEqual(self.site.count("/versions.json"), 1)
        self.clock.t += source_web.VERSIONS_TTL + 1
        self.source().pictures()
        self.assertEqual(self.site.count("/versions.json"), 2)

    def test_new_version_fetches_new_frame_list(self):
        self.source().pictures()
        self.clock.t += source_web.VERSIONS_TTL + 1
        self.site.version = "20261209_2036"
        self.source().pictures()
        self.assertEqual(self.site.count("/en/animation.json"), 2)

    def test_stale_versions_used_when_offline(self):
        self.source().pictures()
        self.clock.t += source_web.VERSIONS_TTL + 1
        self.site.fail.add("/versions.json")
        src = self.source()
        self.assertTrue(src.pictures())
        self.assertEqual(len(src.warnings), 1)
        self.assertIn("using cached data", src.warnings[0])

    def test_offline_without_cache_fails(self):
        self.site.fail.add("/versions.json")
        with self.assertRaises(SourceError):
            self.source(cache=False).pictures()

    def test_no_cache_mode_writes_nothing(self):
        self.source(cache=False).timeline(*DAVOS, hours_h=1)
        self.assertEqual(list(self.cache.iterdir()), [])

    def test_prune(self):
        old = self.cache / "old-frame.json"
        new = self.cache / "new-frame.json"
        for f in (old, new):
            f.write_text("{}")
        os.utime(old, (self.clock.t - 3 * 86400,) * 2)
        os.utime(new, (self.clock.t - 3600,) * 2)
        self.source()
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())

    def test_corrupt_cache_entry_is_refetched(self):
        src = self.source()
        src.pictures()
        for f in self.cache.iterdir():
            if f.name.endswith("animation.json"):
                f.write_text("not json")
        self.source().pictures()
        self.assertEqual(self.site.count("/en/animation.json"), 2)

    def test_env_cache_dir(self):
        with mock.patch.dict(os.environ, {"SCHIFFTS_CACHE_DIR": str(self.cache / "env")}):
            self.assertEqual(source_web.default_cache_dir(), self.cache / "env")


class FormatErrorTest(SourceTestCase):
    def assertSourceError(self, fn):
        with self.assertRaises(SourceError):
            fn()

    def test_not_json(self):
        self.site.override["/versions.json"] = b"<html>"
        self.assertSourceError(self.source().pictures)

    def test_versions_without_key(self):
        self.site.override["/versions.json"] = b'{"other": "x"}'
        self.assertSourceError(self.source().pictures)

    def test_suspicious_version(self):
        self.site.override["/versions.json"] = b'{"precipitation/animation": "../../etc"}'
        self.assertSourceError(self.source().pictures)

    def test_animation_without_pictures(self):
        self.site.override["/en/animation.json"] = b'{"map_images": []}'
        self.assertSourceError(self.source().pictures)

    def test_unknown_frame_kind(self):
        anim = json.loads(json.dumps(ANIMATION))
        anim["map_images"][0]["pictures"][0]["data_type"] = "nowcast"
        self.site.override["/en/animation.json"] = json.dumps(anim).encode()
        self.assertSourceError(self.source().pictures)

    def test_bad_frame(self):
        self.site.override["/rate_"] = b'{"areas": []}'
        self.assertSourceError(lambda: self.source().timeline(*DAVOS, hours_h=1))


class SelectWindowTest(unittest.TestCase):
    PICS = [Picture(int(p["timestamp"]), p["data_type"], p["radar_url"])
            for p in ANIMATION["map_images"][0]["pictures"]]

    def test_window_and_merge(self):
        now = LAST_MEAS + 300
        sel = select_window(self.PICS, now, past_h=1, hours_h=2)
        ts = [p.timestamp for p in sel]
        self.assertEqual(ts, sorted(ts))
        meas = [p for p in sel if p.kind == "measurement"]
        fc = [p for p in sel if p.kind == "forecast"]
        self.assertTrue(all(now - 3600 <= p.timestamp <= LAST_MEAS for p in meas))
        self.assertEqual(meas[-1].timestamp, LAST_MEAS)
        self.assertTrue(fc)
        self.assertTrue(all(LAST_MEAS < p.timestamp <= now + 7200 for p in fc))

    def test_latest_measurement_always_included(self):
        sel = select_window(self.PICS, LAST_MEAS + 60, past_h=0, hours_h=0)
        self.assertEqual([p.timestamp for p in sel], [LAST_MEAS])

    def test_stale_measurement_is_followed_by_forecasts_up_to_now(self):
        now = LAST_MEAS + 3 * 3600
        sel = select_window(self.PICS, now, past_h=0, hours_h=0)
        self.assertEqual(sel[0].timestamp, LAST_MEAS)
        self.assertTrue(sel[1:])
        self.assertTrue(all(p.kind == "forecast" and LAST_MEAS < p.timestamp <= now for p in sel[1:]))

    def test_empty(self):
        self.assertEqual(select_window([], 0, 1, 1), [])


class HttpGetTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(source_web.time, "sleep")
        patcher.start()
        self.addCleanup(patcher.stop)

    @staticmethod
    def response(body: bytes):
        r = mock.MagicMock()
        r.__enter__.return_value.read.return_value = body
        return r

    def test_retries_network_errors(self):
        side = [urllib.error.URLError("down"), TimeoutError(), self.response(b"ok")]
        with mock.patch("urllib.request.urlopen", side_effect=side) as m:
            self.assertEqual(http_get("https://example.invalid/x"), b"ok")
        self.assertEqual(m.call_count, 3)

    def test_gives_up_after_retries(self):
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")) as m:
            with self.assertRaises(SourceError) as cm:
                http_get("https://example.invalid/x")
        self.assertEqual(m.call_count, source_web.RETRIES + 1)
        self.assertIn("could not reach MeteoSwiss", str(cm.exception))

    def test_no_retry_on_404(self):
        err = urllib.error.HTTPError("https://example.invalid/x", 404, "Not Found", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=err) as m:
            with self.assertRaises(SourceError) as cm:
                http_get("https://example.invalid/x")
        self.assertEqual(m.call_count, 1)
        self.assertIn("HTTP 404", str(cm.exception))

    def test_retry_on_503(self):
        err = urllib.error.HTTPError("https://example.invalid/x", 503, "Unavailable", {}, None)
        with mock.patch("urllib.request.urlopen", side_effect=[err, self.response(b"ok")]) as m:
            self.assertEqual(http_get("https://example.invalid/x"), b"ok")
        self.assertEqual(m.call_count, 2)

    def test_sends_user_agent_and_timeout(self):
        with mock.patch("urllib.request.urlopen", return_value=self.response(b"ok")) as m:
            http_get("https://example.invalid/x")
        req = m.call_args.args[0]
        self.assertTrue(req.get_header("User-agent").startswith("schiffts/"))
        self.assertEqual(m.call_args.kwargs["timeout"], source_web.TIMEOUT)


if __name__ == "__main__":
    unittest.main()
