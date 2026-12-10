"""Real frames captured on 2026-12-09 during rain (see tests/fixtures/).

Two kinds of check:
- Format canaries: every frame decodes, uses the known grid, and has no colour
  outside the known tables. If MeteoSwiss changes the format, new fixtures will
  fail here first.
- A regression snapshot of decoded values at a few towns, recorded when the
  decoder had been checked against the prototype and the site's renderer.
"""

import unittest

from framekit import frame_fixtures, load_fixture

from schiffts.decode import Frame
from schiffts.geo import RADAR_GRID
from schiffts.legend import COLORS, DRY_COLORS, TYPE_COLORS

TOWNS = {  # LV03 km
    "Zürich": (683.2, 247.9),
    "Bern": (600.7, 199.7),
    "Lugano": (717.6, 96.1),
    "Davos": (783.5, 186.9),
    "Genève": (500.0, 118.0),
}

# Rain bands (lower bound, mm/h) per town, None = dry.
RAIN_SNAPSHOT = {
    "radar_rzc.20261209_1330.json": {"Zürich": 0.2, "Bern": 0.2, "Lugano": None, "Davos": None, "Genève": None},
    "radar_rzc.20261209_1650.json": {"Zürich": None, "Bern": None, "Lugano": None, "Davos": 1, "Genève": None},
    "radar_rzc.20261209_1930.json": {"Zürich": None, "Bern": None, "Lugano": None, "Davos": 2, "Genève": None},
    "rate_20261209_1935.json": {"Zürich": None, "Bern": None, "Lugano": None, "Davos": 0.2, "Genève": 0.2},
    "rate_20261209_2150.json": {"Zürich": 0.2, "Bern": None, "Lugano": None, "Davos": 0.2, "Genève": 0.2},
    "rate_20261210_0720.json": {"Zürich": None, "Bern": None, "Lugano": None, "Davos": 1, "Genève": 0.2},
    "rate_20261210_2350.json": {"Zürich": 0.2, "Bern": 0.2, "Lugano": None, "Davos": 1, "Genève": 0.2},
}

TYPE_SNAPSHOT = {
    "type_snow_20261209_2135.json": {"Davos"},
    "type_snowrain_20261210_2330.json": set(),
    "type_freezingrain_20261209_2035.json": set(),
}


class FormatCanaryTest(unittest.TestCase):
    def test_fixtures_present(self):
        names = frame_fixtures()
        self.assertGreaterEqual(len(names), 10)
        self.assertEqual(set(RAIN_SNAPSHOT) | set(TYPE_SNAPSHOT), set(names))

    def test_frames_decode_with_known_grid(self):
        for name in frame_fixtures():
            with self.subTest(name):
                data = load_fixture(name)
                c = data["coords"]
                self.assertEqual((c["x_min"], c["x_max"], c["x_count"]), (255.5, 964.5, 710))
                self.assertEqual((c["y_min"], c["y_max"], c["y_count"]), (-159.5, 479.5, 640))
                f = Frame.from_json(data)
                self.assertEqual(f.mode, "B")
                self.assertGreater(len(f.shapes), 0)
                self.assertEqual(f.grid, RADAR_GRID)

    def test_no_unknown_colours(self):
        known = set(COLORS) | DRY_COLORS | set(TYPE_COLORS)
        for name in frame_fixtures():
            with self.subTest(name):
                colours = {a["color"].lower() for a in load_fixture(name)["areas"]}
                self.assertLessEqual(colours, known, f"unknown: {colours - known}")

    def test_type_frames_use_one_type_colour(self):
        for name in TYPE_SNAPSHOT:
            with self.subTest(name):
                colours = {a["color"].lower() for a in load_fixture(name)["areas"]}
                self.assertEqual(len(colours & set(TYPE_COLORS)), 1)
                self.assertFalse(colours & set(COLORS))

    def test_animation_json(self):
        anim = load_fixture("animation_20261209_2031.json")
        pics = anim["map_images"][0]["pictures"]
        kinds = {p["data_type"] for p in pics}
        self.assertEqual(kinds, {"measurement", "forecast"})
        for p in pics:
            self.assertIn("radar_url", p)
            self.assertIsInstance(p["timestamp"], int)
            if p["data_type"] == "forecast":
                for k in ("snow_url", "snowrain_url", "freezingrain_url"):
                    self.assertIn(k, p)
        legend_colours = {e["color"].lstrip("#").lower() for e in anim["legend"]}
        self.assertLessEqual(legend_colours, set(COLORS))


class SnapshotTest(unittest.TestCase):
    def test_rain_at_towns(self):
        for name, expected in RAIN_SNAPSHOT.items():
            f = Frame.from_json(load_fixture(name))
            for town, lower in expected.items():
                with self.subTest(frame=name, town=town):
                    band = f.band_at(*TOWNS[town])
                    self.assertEqual(band and band.min, lower)

    def test_type_coverage_at_towns(self):
        for name, covered in TYPE_SNAPSHOT.items():
            f = Frame.from_json(load_fixture(name))
            for town, xy in TOWNS.items():
                with self.subTest(frame=name, town=town):
                    self.assertEqual(f.covered_at(*xy), town in covered)


class RasterizeOnRealFramesTest(unittest.TestCase):
    def test_matches_color_at(self):
        x0, y_top, step, w, h = 480.0, 300.0, 3.1, 116, 74
        for name in ("radar_rzc.20261209_1930.json", "rate_20261210_2350.json"):
            f = Frame.from_json(load_fixture(name))
            raster = f.rasterize(x0, y_top, step, w, h)
            mismatches = [(r, c) for r in range(h) for c in range(w)
                          if raster[r][c] != f.color_at(x0 + (c + 0.5) * step, y_top - (r + 0.5) * step)]
            with self.subTest(name):
                self.assertEqual(mismatches, [])


if __name__ == "__main__":
    unittest.main()
