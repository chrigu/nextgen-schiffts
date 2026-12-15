"""Weather icons: every icon renders, is not blank, and the committed header is current."""

import re
import unittest
from pathlib import Path

from schiffts import icons

HEADER = Path(__file__).parent.parent / "deploy" / "weather_icons.h"


class IconsTest(unittest.TestCase):
    def test_bitmap_layout_and_content(self):
        for name in icons.NAMES:
            for size in icons.SIZES:
                data = icons.bitmap(name, size)
                self.assertEqual(len(data), size * size // 8)
                black = sum(bin(b).count("1") for b in data)
                self.assertTrue(0.05 < black / (size * size) < 0.6, (name, size, black))

    def test_icons_are_all_different(self):
        self.assertEqual(len({icons.bitmap(n, 48) for n in icons.NAMES}), len(icons.NAMES))

    def test_svg_is_well_formed(self):
        import xml.dom.minidom
        for name in icons.NAMES:
            xml.dom.minidom.parseString(icons.svg(name))

    def test_header_matches_the_generator(self):
        self.assertEqual(HEADER.read_text(), icons.c_header(),
                         "run: python -m schiffts.icons > deploy/weather_icons.h")

    def test_header_has_an_entry_per_icon(self):
        text = icons.c_header()
        self.assertEqual(len(re.findall(r"^  \{  // ", text, re.M)), 2 * len(icons.NAMES))
        self.assertIn("#define WEATHER_ICON_THUNDERSTORM 11", text)


if __name__ == "__main__":
    unittest.main()
