import unittest

from schiffts.geo import wgs84_to_lv03_km


class Wgs84ToLv03Test(unittest.TestCase):
    def test_swisstopo_reference_point(self):
        # swisstopo's worked example: 46°02'38.87" N, 8°43'49.79" E → 699 999.76 / 99 999.97 m
        lat = 46 + 2 / 60 + 38.87 / 3600
        lon = 8 + 43 / 60 + 49.79 / 3600
        x, y = wgs84_to_lv03_km(lat, lon)
        self.assertAlmostEqual(x, 699.99976, delta=0.002)
        self.assertAlmostEqual(y, 99.99997, delta=0.002)

    def test_bern_old_observatory(self):
        # LV03 origin (600 000 / 200 000) is the old Bern observatory, ≈ 46.95108 N, 7.43864 E
        x, y = wgs84_to_lv03_km(46.95108, 7.43864)
        self.assertAlmostEqual(x, 600.0, delta=0.01)
        self.assertAlmostEqual(y, 200.0, delta=0.01)


if __name__ == "__main__":
    unittest.main()
