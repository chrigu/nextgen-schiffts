"""Decoder rules, checked on synthetic frames built from the documented format."""

import unittest

from framekit import frame, rect, ring

from schiffts.decode import DecodeError, Frame, Grid, decode_ring, point_in_ring
from schiffts.legend import BANDS

LIGHT, MEDIUM, HEAVY = "9e849a", "2a00fa", "2a933b"


class DecodeRingTest(unittest.TestCase):
    def test_vertices_follow_the_formula(self):
        grid = Grid.from_coords({"x_min": 10, "x_max": 20, "x_count": 11,
                                 "y_min": -5, "y_max": 5, "y_count": 11})
        # i=2 (even): x = 10 + 1·1, y = -5 + 1·(0/2 + 0.55)
        # step (+1, +1) → i=3 (odd): x = 10 + (1 + 0.05), y = -5 + 2/2
        # step (-2, 0)  → i=1 (odd): x = 10 + (0 + 0.95), y = -5 + 1
        pts = decode_ring({"i": 2, "j": 1, "o": "509", "d": "NNKM", "l": 0}, grid)
        expected = [(11.0, -4.45), (11.05, -4.0), (10.95, -4.0)]
        for (x, y), (ex, ey) in zip(pts, expected, strict=True):
            self.assertAlmostEqual(x, ex)
            self.assertAlmostEqual(y, ey)

    def test_rect_helper(self):
        pts = decode_ring(rect(10, 20, 30, 40, 0), Grid.from_coords(frame()["coords"]))
        self.assertEqual([(round(x, 6), round(y, 6)) for x, y in pts],
                         [(10, 30.05), (20, 30.05), (20, 40.05), (10, 40.05)])
        big = decode_ring(rect(0, 100, 0, 99, 0), Grid.from_coords(frame()["coords"]))
        corners = {(0, 0.05), (100, 0.05), (100, 99.05), (0, 99.05)}
        self.assertLessEqual(corners, {(round(x, 6), round(y, 6)) for x, y in big})

    def test_bad_offset_digit(self):
        grid = Grid.from_coords(frame()["coords"])
        with self.assertRaises(DecodeError):
            decode_ring({"i": 2, "j": 1, "o": "5x", "d": "NN", "l": 0}, grid)

    def test_missing_key(self):
        grid = Grid.from_coords(frame()["coords"])
        with self.assertRaises(DecodeError):
            decode_ring({"i": 2, "j": 1, "o": "5"}, grid)


class PointInRingTest(unittest.TestCase):
    def test_square(self):
        sq = [(0, 0), (10, 0), (10, 10), (0, 10)]
        self.assertTrue(point_in_ring(5, 5, sq))
        self.assertFalse(point_in_ring(15, 5, sq))
        self.assertFalse(point_in_ring(5, -1, sq))


class ModeBTest(unittest.TestCase):
    """Every ring is filled on its own; holes take the previous area's colour."""

    def setUp(self):
        self.f = Frame.from_json(frame(
            (LIGHT, [[rect(10, 90, 10, 90, 0)]]),
            (MEDIUM, [[rect(20, 80, 20, 80, 1), rect(40, 60, 40, 60, 2)]]),
            ("ffffff", [[rect(12, 15, 12, 15, 1)]]),
            ("333e48", [[rect(85, 88, 85, 88, 1)]]),
        ))

    def test_mode(self):
        self.assertEqual(self.f.mode, "B")

    def test_bands(self):
        self.assertIsNone(self.f.band_at(5, 5))                # outside all shapes
        self.assertEqual(self.f.band_at(11, 50), BANDS[0])     # light only
        self.assertEqual(self.f.band_at(30, 50), BANDS[1])     # medium
        self.assertIsNone(self.f.band_at(13, 13))              # white hole: dry
        self.assertIsNone(self.f.band_at(86, 86))              # dark hole: dry

    def test_hole_takes_previous_area_colour(self):
        # The hole ring of the MEDIUM area is drawn with LIGHT, the area before it.
        self.assertEqual(self.f.color_at(50, 50), LIGHT)
        self.assertEqual(self.f.band_at(50, 50), BANDS[0])

    def test_hole_colour_is_by_file_order_not_geometry(self):
        # The previous area (MEDIUM) lies elsewhere, but the hole still gets its colour.
        # (The site's "ffffff for the first area" case can't occur in mode B: a hole
        # in the first area switches the frame to mode A.)
        f = Frame.from_json(frame((MEDIUM, [[rect(20, 30, 20, 30, 0)]]),
                                  (LIGHT, [[rect(60, 80, 60, 80, 0), rect(65, 70, 65, 70, 1)]])))
        self.assertEqual(f.mode, "B")
        self.assertEqual(f.color_at(67, 67), MEDIUM)
        self.assertEqual(f.color_at(62, 62), LIGHT)

    def test_level_beats_file_order(self):
        f = Frame.from_json(frame((HEAVY, [[rect(10, 50, 10, 50, 1)]]),
                                  (LIGHT, [[rect(30, 70, 30, 70, 0)]])))
        self.assertEqual(f.color_at(40, 40), HEAVY)  # level 1 drawn after level 0
        self.assertEqual(f.color_at(60, 60), LIGHT)

    def test_same_level_later_area_wins(self):
        f = Frame.from_json(frame((LIGHT, [[rect(10, 50, 10, 50, 0)]]),
                                  (HEAVY, [[rect(30, 70, 30, 70, 0)]])))
        self.assertEqual(f.color_at(40, 40), HEAVY)


class ModeATest(unittest.TestCase):
    """If the first area has a shape with holes, whole shapes are drawn and holes stay transparent."""

    def test_hole_is_transparent(self):
        f = Frame.from_json(frame(
            (LIGHT, [[rect(10, 90, 10, 90, 0), rect(40, 60, 40, 60, 1)]]),
            (HEAVY, [[rect(45, 55, 45, 55, 0)]]),
        ))
        self.assertEqual(f.mode, "A")
        self.assertIsNone(f.color_at(42, 42))         # in the hole, nothing below
        self.assertEqual(f.color_at(50, 50), HEAVY)   # later area at same level, inside the hole
        self.assertEqual(f.color_at(20, 20), LIGHT)

    def test_shape_level_is_ring_zero(self):
        f = Frame.from_json(frame(
            (LIGHT, [[rect(10, 90, 10, 90, 2), rect(80, 85, 80, 85, 0)]]),
            (HEAVY, [[rect(20, 30, 20, 30, 1)]]),
        ))
        self.assertEqual(f.color_at(25, 25), LIGHT)   # LIGHT shape at level 2 covers HEAVY


class FrameErrorsTest(unittest.TestCase):
    def test_missing_coords(self):
        with self.assertRaises(DecodeError):
            Frame.from_json({"areas": []})

    def test_not_a_dict(self):
        with self.assertRaises(DecodeError):
            Frame.from_json([])  # type: ignore[arg-type]

    def test_bad_coords(self):
        with self.assertRaises(DecodeError):
            Frame.from_json({"coords": {"x_min": 0}, "areas": []})
        bad = frame()
        bad["coords"]["x_count"] = 1
        with self.assertRaises(DecodeError):
            Frame.from_json(bad)

    def test_bad_colour(self):
        with self.assertRaises(DecodeError):
            Frame.from_json(frame(("nothex", [[rect(1, 2, 1, 2, 0)]])))

    def test_missing_level(self):
        r = rect(1, 2, 1, 2, 0)
        del r["l"]
        with self.assertRaises(DecodeError):
            Frame.from_json(frame((LIGHT, [[r]])))

    def test_empty_frame_is_dry(self):
        f = Frame.from_json(frame())
        self.assertIsNone(f.band_at(50, 50))
        f = Frame.from_json({"coords": frame()["coords"]})
        self.assertIsNone(f.band_at(50, 50))

    def test_empty_shape_is_skipped(self):
        f = Frame.from_json(frame((LIGHT, [[], [rect(10, 20, 10, 20, 0)]])))
        self.assertEqual(f.band_at(15, 15), BANDS[0])

    def test_outside_grid(self):
        f = Frame.from_json(frame())
        for x, y in ((-1, 50), (101, 50), (50, -0.1), (50, 100.1)):
            with self.assertRaises(ValueError):
                f.band_at(x, y)
            with self.assertRaises(ValueError):
                f.covered_at(x, y)


class CoveredAtTest(unittest.TestCase):
    def test_type_frame(self):
        f = Frame.from_json(frame(("c1dddc", [[rect(10, 50, 10, 50, 0)]]),
                                  ("ffffff", [[rect(20, 25, 20, 25, 1)]])))
        self.assertTrue(f.covered_at(30, 30))
        self.assertFalse(f.covered_at(22, 22))
        self.assertFalse(f.covered_at(70, 70))


class RasterizeTest(unittest.TestCase):
    def test_matches_color_at(self):
        f = Frame.from_json(frame(
            (LIGHT, [[rect(10, 90, 10, 90, 0)]]),
            (MEDIUM, [[rect(20, 80, 20, 80, 1), rect(40, 60, 40, 60, 2)]]),
            (HEAVY, [[ring([(40, 61, 3), (100, 61, 7), (70, 121, 1)], 2)]]),  # triangle
        ))
        x0, y_top, step, w, h = 0.0, 100.0, 0.7, 143, 143
        raster = f.rasterize(x0, y_top, step, w, h)
        self.assertEqual((len(raster), len(raster[0])), (h, w))
        for r in range(h):
            for c in range(w):
                x, y = x0 + (c + 0.5) * step, y_top - (r + 0.5) * step
                self.assertEqual(raster[r][c], f.color_at(x, y), (r, c))

    def test_view_outside_shapes(self):
        f = Frame.from_json(frame((LIGHT, [[rect(10, 20, 10, 20, 0)]])))
        raster = f.rasterize(50.0, 100.0, 1.0, 10, 10)
        self.assertTrue(all(c is None for row in raster for c in row))

    def test_north_up(self):
        f = Frame.from_json(frame((LIGHT, [[rect(0, 100, 50, 99, 0)]])))  # northern half
        raster = f.rasterize(0.0, 100.0, 10.0, 10, 10)
        self.assertEqual(raster[0][0], LIGHT)
        self.assertIsNone(raster[9][0])


if __name__ == "__main__":
    unittest.main()
