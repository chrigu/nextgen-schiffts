import json
import unittest
import urllib.parse

from schiffts.geo import (RADAR_GRID, GeocodeError, Place, check_coordinates, clean_label,
                          geocode, wgs84_to_lv03_km)
from schiffts.source_web import OutOfAreaError, SourceError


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


class CheckCoordinatesTest(unittest.TestCase):
    def test_inside(self):
        x, y = check_coordinates(47.3769, 8.5417)
        self.assertTrue(RADAR_GRID.contains(x, y))

    def test_invalid(self):
        for lat, lon in ((91, 8), (47, 181), (float("nan"), 8)):
            with self.assertRaises(ValueError):
                check_coordinates(lat, lon)

    def test_outside(self):
        # Paris, Vienna, the far side of the world, and a point inside the
        # WGS84 pre-check box but west of the grid (Lyon area, x < 255.5 km).
        for lat, lon in ((48.86, 2.35), (48.21, 16.37), (-46.9, -171.6), (45.0, 3.0)):
            with self.assertRaises(OutOfAreaError, msg=(lat, lon)):
                check_coordinates(lat, lon)

    def test_place_lv03(self):
        self.assertEqual(Place("Bern", 46.95108, 7.43864).lv03_km(),
                         wgs84_to_lv03_km(46.95108, 7.43864))


class CleanLabelTest(unittest.TestCase):
    def test_labels(self):
        cases = {
            "<b>Zürich (ZH)</b>": "Zürich (ZH)",
            "<i>Ort</i> <b>Uetliberg</b> (ZH) - Stallikon": "Uetliberg (ZH) - Stallikon",
            "Bahnhofstrasse 1 <b>8001 Zürich</b>": "Bahnhofstrasse 1 8001 Zürich",
            "<b>Caf&eacute; &amp; Bar</b>": "Café & Bar",
        }
        for raw, want in cases.items():
            self.assertEqual(clean_label(raw), want)


class FakeSearch:
    """Stands in for http_get; answers with a canned SearchServer response."""

    def __init__(self, response):
        self.response = response
        self.urls = []

    def __call__(self, url, service):
        self.urls.append(url)
        self.service = service
        if isinstance(self.response, Exception):
            raise self.response
        if isinstance(self.response, bytes):
            return self.response
        return json.dumps(self.response).encode()


def result(label, lat, lon, origin="gg25"):
    return {"attrs": {"label": label, "lat": lat, "lon": lon, "origin": origin}}


class GeocodeTest(unittest.TestCase):
    def test_first_result(self):
        fake = FakeSearch({"results": [result("<b>Bern (BE)</b>", 46.9546, 7.4207),
                                       result("<b>Bern</b>", 46.82, 7.62, "kantone")]})
        self.assertEqual(geocode("Bern", get=fake), Place("Bern (BE)", 46.9546, 7.4207))
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(fake.urls[0]).query)
        self.assertEqual(query["searchText"], ["Bern"])
        self.assertEqual(query["type"], ["locations"])
        self.assertEqual(query["sr"], ["4326"])
        self.assertEqual(fake.service, "geo.admin.ch")

    def test_no_results(self):
        with self.assertRaisesRegex(GeocodeError, "no place found for 'Atlantis'"):
            geocode("Atlantis", get=FakeSearch({"results": []}))

    def test_fuzzy_is_no_match_with_suggestions(self):
        fake = FakeSearch({"fuzzy": "true", "results": [result("<b>Seuzach (ZH)</b>", 47.53, 8.72),
                                                        result("<b>Sissach (BL)</b>", 47.47, 7.81)]})
        with self.assertRaises(GeocodeError) as cm:
            geocode("xyzzyqq", get=fake)
        self.assertIn("did you mean: Seuzach (ZH), Sissach (BL)?", str(cm.exception))

    def test_empty_query(self):
        fake = FakeSearch({"results": []})
        with self.assertRaises(GeocodeError):
            geocode("   ", get=fake)
        self.assertEqual(fake.urls, [])

    def test_bad_answers(self):
        for body in (b"<html>", b"[]", {"results": [{"attrs": {"label": "x"}}]},
                     {"results": [result("x", "north", 8)]}):
            with self.assertRaisesRegex(GeocodeError, "unexpected answer", msg=body):
                geocode("x", get=FakeSearch(body))

    def test_network_error_passes_through(self):
        with self.assertRaisesRegex(SourceError, "could not reach geo.admin.ch"):
            geocode("Bern", get=FakeSearch(SourceError("could not reach geo.admin.ch (down)")))

    def test_outside_radar_area(self):
        fake = FakeSearch({"results": [result("<b>Somewhere</b>", 48.21, 16.37)]})
        with self.assertRaisesRegex(OutOfAreaError, "Somewhere is outside"):
            geocode("Somewhere", get=fake)


if __name__ == "__main__":
    unittest.main()
