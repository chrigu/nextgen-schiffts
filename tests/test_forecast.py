import unittest
from datetime import datetime, timezone

from schiffts.forecast import MIN_DRY_GAP, clean, find_spells, hhmm, summarize
from schiffts.legend import BANDS
from schiffts.source_web import Sample

# 2026-12-10 19:40 in Zürich (CET, UTC+1)
T0 = int(datetime(2026, 12, 10, 18, 40, tzinfo=timezone.utc).timestamp())
MIN = 60


def timeline(meas: str, fc: str, step: int = 5, types: dict[int, str] | None = None) -> list[Sample]:
    """Samples from strings: one character per frame, `step` minutes apart.

    '.' = dry, '1'–'9' = band level. Measurements end at T0, forecasts follow.
    `types` maps a forecast index to a precipitation type."""
    types = types or {}
    out = []
    for k, c in enumerate(meas):
        t = T0 - (len(meas) - 1 - k) * step * MIN
        out.append(Sample(t, "measurement", None if c == "." else BANDS[int(c) - 1]))
    for k, c in enumerate(fc):
        t = T0 + (k + 1) * step * MIN
        out.append(Sample(t, "forecast", None if c == "." else BANDS[int(c) - 1], types.get(k)))
    return out


def at(minutes: int) -> str:
    return hhmm(T0 + minutes * MIN)


class HhmmTest(unittest.TestCase):
    def test_zurich_time_winter_and_summer(self):
        self.assertEqual(hhmm(T0), "19:40")
        summer = int(datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc).timestamp())
        self.assertEqual(hhmm(summer), "14:00")


class CleanTest(unittest.TestCase):
    def test_measurements_win_and_sorted(self):
        s = timeline("..1", "..")
        overlap = Sample(T0, "forecast", None)
        early = Sample(T0 - 5 * MIN, "forecast", BANDS[3])
        out = clean([overlap, early] + list(reversed(s)))
        self.assertEqual([x.kind for x in out], ["measurement"] * 3 + ["forecast"] * 2)
        self.assertEqual(out[2].band, BANDS[0])
        self.assertEqual([x.timestamp for x in out], sorted(x.timestamp for x in out))

    def test_no_measurements_keeps_forecasts(self):
        self.assertEqual(len(clean(timeline("", "..1"))), 3)


class SpellsTest(unittest.TestCase):
    def test_short_dry_gap_is_bridged(self):
        # 5-min frames: one or two dry frames (5/10 min) are bridged, three (15 min) split
        self.assertEqual(MIN_DRY_GAP, 15 * MIN)
        self.assertEqual(len(find_spells(timeline("", "11.11..11"))), 1)
        self.assertEqual(len(find_spells(timeline("", "11...11"))), 2)

    def test_end_and_peak(self):
        (sp,) = find_spells(timeline("", "..123..."))
        self.assertEqual(sp.start, T0 + 15 * MIN)
        self.assertEqual(sp.end, T0 + 30 * MIN)
        self.assertEqual(sp.peak, BANDS[2])

    def test_open_end(self):
        (sp,) = find_spells(timeline("", "..11"))
        self.assertIsNone(sp.end)

    def test_dry_gap_at_the_end_is_not_bridged(self):
        (sp,) = find_spells(timeline("", "11."))
        self.assertEqual(sp.end, T0 + 15 * MIN)

    def test_types(self):
        (sp,) = find_spells(timeline("", "111", types={0: "snow", 1: "freezing rain", 2: "snow"}))
        self.assertEqual(sp.types, ("freezing rain", "snow"))
        self.assertFalse(sp.partly_typed)
        (sp,) = find_spells(timeline("", "111", types={1: "sleet"}))
        self.assertEqual(sp.types, ("sleet",))
        self.assertTrue(sp.partly_typed)


class SummaryTest(unittest.TestCase):
    def test_dry_throughout(self):
        s = summarize(timeline("......", "." * 24), hours=2)
        self.assertFalse(s.wet)
        self.assertEqual(s.text, "Dry. No rain expected in the next 2 h.")

    def test_dry_but_forecast_ends_early(self):
        s = summarize(timeline(".", "." * 12), hours=2)  # data reaches only 1 h
        self.assertEqual(s.text, f"Dry. No rain expected until {at(60)} (the forecast ends there).")

    def test_dry_then_rain(self):
        s = summarize(timeline("...", "....1221....."), hours=2)
        self.assertEqual(s.text, f"Dry. Rain expected from {at(25)} until {at(45)}, peak 1–2 mm/h.")
        self.assertEqual(len(s.spells), 1)

    def test_dry_then_rain_beyond_window(self):
        s = summarize(timeline(".", "..1111"), hours=0.5)
        self.assertEqual(s.text, f"Dry. Rain expected from {at(15)} until after {at(30)}, "
                                 "peak 0.2–1 mm/h.")

    def test_raining_now_stops(self):
        s = summarize(timeline("..12", "21...."), hours=2)
        self.assertTrue(s.wet)
        self.assertEqual(s.now, BANDS[1])
        self.assertEqual(s.as_of, T0)
        self.assertEqual(s.text, "It's raining (1–2 mm/h, as of 19:40). "
                                 f"Expected to stop at {at(15)}.")

    def test_raining_now_heavier_later_and_continues(self):
        s = summarize(timeline("1", "1234"), hours=0.33)
        self.assertEqual(s.text, "It's raining (0.2–1 mm/h, as of 19:40), peak 4–6 mm/h. "
                                 f"Expected to continue beyond {at(20)}.")

    def test_past_rain_is_ignored(self):
        s = summarize(timeline("333.", "......"), hours=0.5)
        self.assertFalse(s.wet)
        self.assertTrue(s.text.startswith("Dry. No rain expected"))

    def test_more_rain_later(self):
        s = summarize(timeline("1", "1.....2222....33..."), hours=2)
        self.assertEqual(s.text, f"It's raining (0.2–1 mm/h, as of 19:40). Expected to stop at {at(10)}. "
                                 f"More rain from {at(35)}, peak 2–4 mm/h.")
        self.assertEqual(len(s.spells), 3)

    def test_precipitation_type(self):
        s = summarize(timeline(".", "..22..", types={2: "snow", 3: "snow"}), hours=0.5)
        self.assertEqual(s.text, f"Dry. Rain expected from {at(15)} until {at(25)}, "
                                 "peak 1–2 mm/h (snow).")
        s = summarize(timeline("2", "22..", types={1: "sleet"}), hours=0.33)
        self.assertEqual(s.text, "It's raining (1–2 mm/h, as of 19:40). "
                                 f"Expected to stop at {at(15)} (partly sleet).")

    def test_no_measurement(self):
        s = summarize(timeline("", "1.."), hours=0.25)
        self.assertFalse(s.measured)
        self.assertEqual(s.as_of, T0 + 5 * MIN)
        self.assertEqual(s.text, f"It's raining (0.2–1 mm/h, as of {at(5)}, forecast). "
                                 f"Expected to stop at {at(10)}. No current radar measurement.")

    def test_overlapping_forecast_ignored(self):
        samples = timeline("..", "...") + [Sample(T0, "forecast", BANDS[4])]
        self.assertFalse(summarize(samples, hours=0.25).wet)

    def test_ten_minute_steps(self):
        # far-ahead forecasts come every 10 min: one dry frame (10 min) is bridged
        s = summarize(timeline("1", "1.1...", step=10), hours=1)
        self.assertEqual(s.text, f"It's raining (0.2–1 mm/h, as of 19:40). Expected to stop at {at(40)}.")

    def test_empty(self):
        with self.assertRaises(ValueError):
            summarize([], hours=2)


if __name__ == "__main__":
    unittest.main()
