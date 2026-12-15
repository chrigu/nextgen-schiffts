"""The weather provider: parsing, mapping, cache, staleness. Offline, with a fake fetch."""

import json
import unittest
from datetime import datetime, timezone

from schiffts import icons, weather
from schiffts.forecast import TZ
from schiffts.source_web import SourceError
from schiffts.weather import Weather, WeatherError

NOON = datetime(2026, 12, 14, 12, 0, tzinfo=TZ).timestamp()


def answer(today="2026-12-14", code=3, is_day=1, days=("2026-12-14", "2026-12-15", "2026-12-16")):
    return json.dumps({
        "current": {"time": f"{today}T12:00", "temperature_2m": 6.9, "weather_code": code, "is_day": is_day},
        "daily": {"time": list(days), "weather_code": [3, 61, 71][:len(days)],
                  "temperature_2m_max": [9.7, 8.0, 2.5][:len(days)],
                  "temperature_2m_min": [4.0, 3.1, -1.2][:len(days)]},
    }).encode()


class Fetch:
    def __init__(self, body=None):
        self.body, self.urls, self.error = body or answer(), [], None

    def __call__(self, url, service):
        self.urls.append(url)
        if self.error:
            raise self.error
        return self.body


class Clock:
    def __init__(self, t=NOON):
        self.t = t

    def __call__(self):
        return self.t


class MappingTest(unittest.TestCase):
    def test_every_code_maps_to_a_known_icon(self):
        for code in weather._CODES:
            for night in (False, True):
                self.assertIn(weather.describe(code, night)[1], icons.NAMES, code)

    def test_night_variants_only_for_clear_and_partly_cloudy(self):
        self.assertEqual(weather.describe(0, True)[1], "clear-night")
        self.assertEqual(weather.describe(2, True)[1], "partly-cloudy-night")
        self.assertEqual(weather.describe(63, True)[1], "rain")
        self.assertEqual(weather.describe(0)[1], "clear-day")

    def test_unknown_code_gets_a_generic_icon(self):
        self.assertEqual(weather.describe(123), ("Unknown", icons.FALLBACK))


class ParseTest(unittest.TestCase):
    def test_parses_current_and_days(self):
        f = weather.parse(answer(is_day=0), NOON)
        self.assertTrue(f.current.night)
        self.assertEqual((f.current.code, f.current.temperature), (3, 6.9))
        self.assertEqual(f.current.valid_at.utcoffset().total_seconds(), 3600)
        self.assertEqual([(d.date.day, d.low, d.high) for d in f.days], [(14, 4.0, 9.7), (15, 3.1, 8.0), (16, -1.2, 2.5)])

    def test_rejects_malformed_answers(self):
        good = json.loads(answer())
        broken = []
        for mutate in (lambda d: d.pop("current"), lambda d: d["current"].pop("is_day"),
                       lambda d: d["current"].update(temperature_2m=None),
                       lambda d: d["current"].update(temperature_2m="warm"),
                       lambda d: d["current"].update(weather_code=True),
                       lambda d: d["daily"].update(time=[]),
                       lambda d: d["daily"].update(time=d["daily"]["time"][:2]),
                       lambda d: d["daily"].update(time=["tomorrow"] * 3)):
            doc = json.loads(json.dumps(good))
            mutate(doc)
            broken.append(json.dumps(doc).encode())
        broken += [b"not json", b"[]", b"null"]
        for raw in broken:
            with self.assertRaises(WeatherError, msg=raw[:60]):
                weather.parse(raw, NOON)


class CacheTest(unittest.TestCase):
    def setUp(self):
        self.fetch, self.clock = Fetch(), Clock()
        self.w = Weather(self.fetch, self.clock)

    def test_sends_only_rounded_coordinates(self):
        self.w.forecast(47.37691, 8.54172)
        url = self.fetch.urls[0]
        self.assertIn("latitude=47.38", url)
        self.assertIn("longitude=8.54", url)
        self.assertIn("timezone=Europe%2FZurich", url)
        self.assertNotIn("token", url)

    def test_served_from_cache_within_ttl_and_shared_by_nearby_points(self):
        self.w.forecast(47.3769, 8.5417)
        self.clock.t += weather.TTL - 1
        _, stale = self.w.forecast(47.3790, 8.5390)
        self.assertEqual((len(self.fetch.urls), stale), (1, False))
        self.clock.t += 2
        self.w.forecast(47.3769, 8.5417)
        self.assertEqual(len(self.fetch.urls), 2)

    def test_failure_serves_a_recent_forecast_as_stale(self):
        self.w.forecast(47.3769, 8.5417)
        self.fetch.error = SourceError("down")
        self.clock.t += weather.TTL + 1
        f, stale = self.w.forecast(47.3769, 8.5417)
        self.assertTrue(stale)
        self.assertEqual(f.fetched, NOON)

    def test_failure_after_an_hour_or_without_cache_is_an_error(self):
        self.fetch.error = SourceError("down")
        with self.assertRaises(WeatherError):
            self.w.forecast(47.3769, 8.5417)
        self.fetch.error = None
        self.w.forecast(47.3769, 8.5417)
        self.fetch.error = SourceError("down")
        self.clock.t += weather.MAX_STALE + 1
        with self.assertRaises(WeatherError):
            self.w.forecast(47.3769, 8.5417)

    def test_yesterdays_days_are_not_reused_after_swiss_midnight(self):
        self.clock.t = datetime(2026, 12, 14, 23, 55, tzinfo=TZ).timestamp()
        self.w.forecast(47.3769, 8.5417)
        self.clock.t = datetime(2026, 12, 15, 0, 5, tzinfo=TZ).timestamp()
        self.fetch.body = answer(today="2026-12-15", days=("2026-12-15", "2026-12-16", "2026-12-17"))
        f, stale = self.w.forecast(47.3769, 8.5417)  # within TTL, but a new day
        self.assertEqual((len(self.fetch.urls), stale, f.days[0].date.day), (2, False, 15))
        self.fetch.error = SourceError("down")
        self.clock.t = datetime(2026, 12, 16, 0, 5, tzinfo=TZ).timestamp()
        with self.assertRaises(WeatherError):  # the old list must not come back as stale
            self.w.forecast(47.3769, 8.5417)

    def test_a_forecast_for_the_wrong_day_is_refused(self):
        self.fetch.body = answer(today="2026-12-13", days=("2026-12-13", "2026-12-14", "2026-12-15"))
        with self.assertRaises(WeatherError):
            self.w.forecast(47.3769, 8.5417)

    def test_winter_and_summer_time_use_zurich_dates(self):
        # 23:30 UTC on 14 Dec is already 15 Dec in Zurich (CET); in summer (CEST) 22:30 UTC is.
        for utc, today in ((datetime(2026, 12, 14, 23, 30, tzinfo=timezone.utc), "2026-12-15"),
                           (datetime(2026, 7, 14, 22, 30, tzinfo=timezone.utc), "2026-07-15"),
                           (datetime(2026, 7, 14, 21, 30, tzinfo=timezone.utc), "2026-07-14")):
            fetch = Fetch(answer(today=today, days=(today, "2030-01-01", "2030-01-02")))
            w = Weather(fetch, Clock(utc.timestamp()))
            w.forecast(47.3769, 8.5417)  # no error: the first day matches today in Zurich

    def test_cache_is_bounded(self):
        w = Weather(self.fetch, self.clock)
        for k in range(weather.CACHE_SIZE + 5):
            w.forecast(46 + k / 100 % 3, 6 + k // 300 * 0.5)
        self.assertLessEqual(len(w._cache), weather.CACHE_SIZE)


if __name__ == "__main__":
    unittest.main()
