import re
import unittest

from schiffts.animate import Layout, render_map, timeline
from schiffts.source_web import Picture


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
        pics = [Picture(k, "measurement", "") for k in range(3)] + \
               [Picture(k, "forecast", "") for k in range(3, 6)]
        bar = re.sub(r"\x1b\[[0-9;]*m", "", timeline(pics, 4, 80))
        self.assertEqual(bar, "───┄●┄")


if __name__ == "__main__":
    unittest.main()
