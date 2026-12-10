import re
import unittest

from schiffts.animate import (ANSI16, ASCII_RAMP, LABEL_FG, PLACE_FG, Layout, legend_ascii, level_of,
                              render_ascii, render_map, strip_ansi, timeline)
from schiffts.legend import BANDS, COLORS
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


class AsciiTest(unittest.TestCase):
    def test_level_of(self):
        self.assertEqual(level_of(None), 0)
        self.assertEqual(level_of("333e48"), 0)
        self.assertEqual(level_of("ffffff"), 0)  # dry hole, not 6–10 mm/h
        for color, band in COLORS.items():
            self.assertEqual(level_of(color), band.level)

    def test_ramp_and_colours_cover_all_bands(self):
        self.assertEqual(len(ASCII_RAMP), len(BANDS) + 1)
        self.assertEqual(ASCII_RAMP[0], " ")
        self.assertEqual(len(set(ASCII_RAMP)), len(ASCII_RAMP))
        self.assertEqual(set(ANSI16), {b.level for b in BANDS})

    def test_heavier_pixel_of_the_cell_wins(self):
        levels = [[0, 1, 9, 0],
                  [0, 3, 2, 0]]
        self.assertEqual(render_ascii(levels, {}, color=False), [" -@"])  # trailing dry trimmed

    def test_labels(self):
        levels = [[1, 1, 1, 1], [1, 1, 1, 1]]
        lines = render_ascii(levels, {(0, 1): ("X", PLACE_FG), (0, 2): ("B", LABEL_FG)}, color=False)
        self.assertEqual(lines, [".XB."])

    def test_colour_codes(self):
        levels = [[2, 2, 0, 5], [0, 0, 0, 0]]
        (line,) = render_ascii(levels, {}, color=True)
        self.assertEqual(strip_ansi(line), ":: +")
        # one code per run of the same colour, none for dry cells, reset at the end
        self.assertEqual(line, f"\x1b[0;{ANSI16[2]}m:: \x1b[0;{ANSI16[5]}m+\x1b[0m")

    def test_no_colour_has_no_escapes(self):
        levels = [[k for k in range(10)], [0] * 10]
        (line,) = render_ascii(levels, {(0, 0): ("Z", LABEL_FG)}, color=False)
        self.assertNotIn("\x1b", line)
        self.assertEqual(line, "Z" + ASCII_RAMP[1:])

    def test_legend(self):
        self.assertEqual(strip_ansi(legend_ascii()),
                         ". 0.2  : 1  - 2  = 4  + 6  * 10  # 20  % 40  @ 60  mm/h")

    def test_ascii_timeline(self):
        pics = [Picture(k, "measurement", "") for k in range(2)] + [Picture(2, "forecast", "")]
        self.assertEqual(strip_ansi(timeline(pics, 2, 80, "-.O")), "--O")


if __name__ == "__main__":
    unittest.main()
