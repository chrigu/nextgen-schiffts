import unittest

from schiffts.legend import BANDS, COLORS, DRY_COLORS, TYPE_COLORS, band_for, is_dry


class BandForTest(unittest.TestCase):
    def test_radar_colours(self):
        self.assertEqual(band_for("9e849a"), BANDS[0])
        self.assertEqual(band_for("2a00fa"), BANDS[1])
        self.assertEqual(band_for("ac00db"), BANDS[8])

    def test_forecast_colours_match_radar_bands(self):
        pairs = {"9a7e95": "9e849a", "0001fc": "2a00fa", "058c2d": "2a933b",
                 "05ff05": "49ff36", "feff01": "fcff2d", "ffc703": "faca1e"}
        for forecast, radar in pairs.items():
            self.assertEqual(band_for(forecast), band_for(radar), forecast)

    def test_case_and_hash_are_ignored(self):
        self.assertEqual(band_for("#2A00FA"), BANDS[1])

    def test_dry_colours(self):
        self.assertIsNone(band_for("333e48"))
        # White is a dry hole; nearest match would wrongly give 6–10 mm/h.
        self.assertIsNone(band_for("ffffff"))
        self.assertIsNone(band_for("FFFFFF"))

    def test_unknown_colour_maps_to_nearest_band(self):
        self.assertEqual(band_for("2b01f9"), BANDS[1])
        self.assertEqual(band_for("ad01da"), BANDS[8])

    def test_invalid_colour_raises(self):
        for bad in ("zzzzzz", "abc", ""):
            with self.assertRaises(ValueError, msg=bad):
                band_for(bad)

    def test_tables_do_not_overlap(self):
        self.assertFalse(set(COLORS) & DRY_COLORS)
        self.assertFalse(set(TYPE_COLORS) & (set(COLORS) | DRY_COLORS))


class IsDryTest(unittest.TestCase):
    def test_is_dry(self):
        self.assertTrue(is_dry(None))
        self.assertTrue(is_dry("333e48"))
        self.assertTrue(is_dry("#FFFFFF"))
        self.assertFalse(is_dry("9e849a"))
        self.assertFalse(is_dry("c1dddc"))  # snow


class BandTest(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(BANDS[0].label(), "0.2–1 mm/h")
        self.assertEqual(BANDS[8].label(), "> 60 mm/h")

    def test_levels_ascend(self):
        self.assertEqual([b.level for b in BANDS], list(range(1, 10)))
        for lo, hi in zip(BANDS, BANDS[1:]):
            self.assertEqual(lo.max, hi.min)


if __name__ == "__main__":
    unittest.main()
