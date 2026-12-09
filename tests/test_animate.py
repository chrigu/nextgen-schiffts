import re
import unittest

from framekit import load_fixture

from schiffts.animate import Layout, render_map, select_pictures, timeline

ANIM = load_fixture("animation_20261209_2031.json")
PICS = ANIM["map_images"][0]["pictures"]
LAST_MEAS = max(p["timestamp"] for p in PICS if p["data_type"] == "measurement")


class SelectPicturesTest(unittest.TestCase):
    def test_window_and_merge(self):
        now = LAST_MEAS + 300
        sel = select_pictures(PICS, now, past_h=1, hours_h=2)
        ts = [p["timestamp"] for p in sel]
        self.assertEqual(ts, sorted(ts))
        meas = [p for p in sel if p["data_type"] == "measurement"]
        fc = [p for p in sel if p["data_type"] == "forecast"]
        self.assertTrue(all(now - 3600 <= p["timestamp"] <= LAST_MEAS for p in meas))
        self.assertEqual(meas[-1]["timestamp"], LAST_MEAS)
        # forecasts start after the latest measurement and stop at now + 2 h
        self.assertTrue(all(LAST_MEAS < p["timestamp"] <= now + 7200 for p in fc))
        self.assertTrue(fc)

    def test_latest_measurement_always_included(self):
        sel = select_pictures(PICS, LAST_MEAS + 60, past_h=0, hours_h=0)
        self.assertEqual([p["timestamp"] for p in sel], [LAST_MEAS])

    def test_stale_measurement_is_followed_by_forecasts_up_to_now(self):
        now = LAST_MEAS + 3 * 3600
        sel = select_pictures(PICS, now, past_h=0, hours_h=0)
        self.assertEqual(sel[0]["timestamp"], LAST_MEAS)
        self.assertTrue(all(p["data_type"] == "forecast" and LAST_MEAS < p["timestamp"] <= now
                            for p in sel[1:]))
        self.assertTrue(sel[1:])

    def test_empty(self):
        self.assertEqual(select_pictures([], 0, 1, 1), [])


class LayoutTest(unittest.TestCase):
    def test_fits_terminal(self):
        for cols, rows in ((80, 24), (200, 60), (40, 10)):
            lay = Layout(cols, rows)
            self.assertLessEqual(lay.w, cols)
            self.assertLessEqual(lay.h // 2, rows)
            self.assertEqual(lay.h % 2, 0)

    def test_cell(self):
        lay = Layout(100, 40)
        self.assertEqual(lay.cell(480.01, 299.99), (0, 0))
        self.assertIsNone(lay.cell(470, 200))
        self.assertIsNone(lay.cell(600, 310))


class RenderTest(unittest.TestCase):
    def test_render_map(self):
        px = [["22272e", "9e849a"], ["2a00fa", "22272e"]]
        lines = render_map(px, {(0, 1): ("Z", "e6edf3")})
        self.assertEqual(len(lines), 1)
        text = re.sub(r"\x1b\[[0-9;]*m", "", lines[0])
        self.assertEqual(text, "▀Z")

    def test_timeline_marks_current_frame(self):
        pics = [{"data_type": "measurement"}] * 3 + [{"data_type": "forecast"}] * 3
        bar = re.sub(r"\x1b\[[0-9;]*m", "", timeline(pics, 4, 80))
        self.assertEqual(bar, "───┄●┄")


if __name__ == "__main__":
    unittest.main()
