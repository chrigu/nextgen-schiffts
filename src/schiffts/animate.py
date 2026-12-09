"""schiffts-radar: rain radar animation in the terminal.

Side project next to the main CLI. Draws MeteoSwiss radar measurements followed by
the INCA forecast over Switzerland, two map pixels per character cell (`▀` with
24-bit foreground/background colours). Needs a terminal with true colour support.

Data comes from `source_web.WebSource`, so frames are cached on disk.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

from schiffts import __version__
from schiffts.geo import wgs84_to_lv03_km
from schiffts.legend import BANDS, band_for, is_dry
from schiffts.source_web import WORKERS, Picture, SourceError, WebSource, select_window

TZ = ZoneInfo("Europe/Zurich")

# Map view in LV03 km: Switzerland plus a small margin.
VIEW_X0, VIEW_X1 = 480.0, 840.0
VIEW_Y0, VIEW_Y1 = 72.0, 300.0

# One display colour per band (the radar palette), so measured and forecast frames,
# which use slightly different colours, look the same.
PALETTE = {
    1: "9e849a", 2: "2a00fa", 3: "2a933b", 4: "49ff36", 5: "fcff2d",
    6: "faca1e", 7: "f87c00", 8: "f70c00", 9: "ac00db",
}
BACKGROUND = "22272e"
LABEL_FG = "e6edf3"
PLACE_FG = "ff3b6b"


# --- rendering ----------------------------------------------------------------
def fg(hex_color: str) -> str:
    return f"\x1b[38;2;{int(hex_color[0:2], 16)};{int(hex_color[2:4], 16)};{int(hex_color[4:6], 16)}m"


def bg(hex_color: str) -> str:
    return f"\x1b[48;2;{int(hex_color[0:2], 16)};{int(hex_color[2:4], 16)};{int(hex_color[4:6], 16)}m"


RESET = "\x1b[0m"


def display_color(color: str | None) -> str:
    if is_dry(color):
        return BACKGROUND
    band = band_for(color)  # type: ignore[arg-type]
    return PALETTE[band.level] if band else BACKGROUND


class Layout:
    """Raster size and cell positions for a given terminal size."""

    def __init__(self, cols: int, rows: int):
        # Each cell is two square-ish pixels stacked vertically.
        step = max((VIEW_X1 - VIEW_X0) / cols, (VIEW_Y1 - VIEW_Y0) / (2 * rows))
        self.step = step
        self.w = max(10, int((VIEW_X1 - VIEW_X0) / step))
        self.h = max(4, int((VIEW_Y1 - VIEW_Y0) / step) // 2 * 2)

    def cell(self, x: float, y: float) -> tuple[int, int] | None:
        c = int((x - VIEW_X0) / self.step)
        r = int((VIEW_Y1 - y) / self.step) // 2
        return (r, c) if 0 <= c < self.w and 0 <= r < self.h // 2 else None


def place_labels(layout: Layout, cities: list[dict], place: tuple[str, float, float] | None):
    """(row, col) → (char, fg colour). Cities as '·Name', skipped where they'd collide."""
    labels: dict[tuple[int, int], tuple[str, str]] = {}

    def put(x: float, y: float, text: str, color: str, force: bool = False) -> None:
        pos = layout.cell(x, y)
        if pos is None:
            return
        r, c = pos
        span = [(r, c + k) for k in range(-1, len(text) + 1)]
        if not force and any(p in labels for p in span):
            return
        for k, ch in enumerate(text):
            if c + k < layout.w:
                labels[(r, c + k)] = (ch, color)

    if place:
        name, x, y = place
        put(x, y, "◉" + name, PLACE_FG, force=True)
    for city in sorted(cities, key=lambda c: c.get("min_zoom", 9)):
        try:
            put(city["coord_x"] / 1000, city["coord_y"] / 1000, "·" + city["city_name"], LABEL_FG)
        except (KeyError, TypeError):
            continue
    return labels


def render_map(pixels: list[list[str]], labels: dict) -> list[str]:
    lines = []
    for r in range(0, len(pixels), 2):
        top, bottom = pixels[r], pixels[r + 1]
        out, state = [], None
        for c in range(len(top)):
            label = labels.get((r // 2, c))
            if label:
                ch, color = label
                want = ("label", color, top[c])
                code = "\x1b[1m" + fg(color) + bg(top[c])
            else:
                ch, want = "▀", ("px", top[c], bottom[c])
                code = "\x1b[22m" + fg(top[c]) + bg(bottom[c])
            if want != state:
                out.append(code)
                state = want
            out.append(ch)
        lines.append("".join(out) + RESET)
    return lines


def legend_line() -> str:
    parts = []
    for band in BANDS:
        parts.append(f"{fg(PALETTE[band.level])}██{RESET} {band.min:g}")
    return "  ".join(parts) + "  mm/h"


def timeline(pics: list[Picture], idx: int, width: int) -> str:
    """One mark per frame, scaled to width: measured ─, forecast ┄, current ●."""
    n = len(pics)
    width = max(1, min(width, n))
    out = []
    for k in range(width):
        i = min(n - 1, k * n // width)
        here = (k * n // width) <= idx < ((k + 1) * n // width)
        if here:
            out.append("\x1b[1m●\x1b[22m")
        else:
            out.append("─" if pics[i].kind == "measurement" else "┄")
    return "".join(out)


def header(pic: Picture, now: float, here: str | None, place_name: str | None) -> str:
    t = dt.datetime.fromtimestamp(pic.timestamp, TZ)
    mins = round((pic.timestamp - now) / 60)
    rel = f"{'+' if mins >= 0 else '−'}{abs(mins) // 60}:{abs(mins) % 60:02d}"
    kind = "measured" if pic.kind == "measurement" else "forecast"
    color = "\x1b[36m" if kind == "measured" else "\x1b[33m"
    s = f"\x1b[1m{t:%a %d.%m. %H:%M}\x1b[22m  {color}{kind:<8}{RESET}  ({rel} h)"
    if place_name is not None:
        s += f"   {fg(PLACE_FG)}◉{RESET} {place_name}: {here or 'dry'}"
    return s


# --- main ---------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        prog="schiffts-radar",
        description="Rain radar animation in the terminal (MeteoSwiss radar + forecast). Ctrl-C to quit.")
    ap.add_argument("--past", type=float, default=2, help="hours of measurements to show (default 2)")
    ap.add_argument("--hours", type=float, default=3, help="hours of forecast to show (default 3, up to ~30)")
    ap.add_argument("--speed", type=float, default=30,
                    help="minutes of weather per second of animation (default 30)")
    ap.add_argument("--lat", type=float, help="mark a place (with --lon)")
    ap.add_argument("--lon", type=float)
    ap.add_argument("--name", default="here", help="label for the --lat/--lon place")
    ap.add_argument("--width", type=int, help="map width in columns (default: terminal width)")
    ap.add_argument("--loops", type=int, default=0, help="stop after N loops (default: until Ctrl-C)")
    ap.add_argument("--once", action="store_true",
                    help="print the latest measurement once, no animation (default when not a terminal)")
    ap.add_argument("--no-labels", action="store_true", help="don't draw city names")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)
    if (args.lat is None) != (args.lon is None):
        ap.error("--lat and --lon go together")

    term = shutil.get_terminal_size((100, 40))
    cols = args.width or term.columns
    layout = Layout(cols, max(6, term.lines - 4))

    place = None
    if args.lat is not None:
        x, y = wgs84_to_lv03_km(args.lat, args.lon)
        place = (args.name, x, y)

    source = WebSource()
    try:
        pictures = source.pictures()
        cities = source.cities()
    except SourceError as e:
        print(f"schiffts-radar: {e}", file=sys.stderr)
        return 1

    now = time.time()
    animate = not args.once and sys.stdout.isatty()
    pics = select_window(pictures, now, args.past, args.hours) if animate else \
        select_window(pictures, now, 0, 0)[:1]
    if not pics:
        print("schiffts-radar: no frames available", file=sys.stderr)
        return 1

    done = 0

    def load(pic: Picture):
        nonlocal done
        frame = source.frame(pic.rain_url)
        raster = frame.rasterize(VIEW_X0, VIEW_Y1, layout.step, layout.w, layout.h)
        here = None
        if place and frame.grid.contains(place[1], place[2]):
            band = frame.band_at(place[1], place[2])
            here = band.label() if band else None
        done += 1
        if sys.stderr.isatty():
            print(f"\rLoading frames {done}/{len(pics)}…", end="", file=sys.stderr, flush=True)
        return [[display_color(c) for c in row] for row in raster], here

    try:
        with ThreadPoolExecutor(WORKERS) as ex:
            loaded = list(ex.map(load, pics))
    except SourceError as e:
        print(f"\nschiffts-radar: {e}", file=sys.stderr)
        return 1
    if sys.stderr.isatty():
        print("\r\x1b[K", end="", file=sys.stderr)
    for warning in source.warnings:
        print(f"schiffts-radar: warning: {warning}", file=sys.stderr)

    labels = {} if args.no_labels else place_labels(layout, cities, place)
    if place and layout.cell(place[1], place[2]) is None:
        print(f"note: {place[0]} is outside the map view", file=sys.stderr)
    maps = [render_map(px, labels) for px, _ in loaded]
    footer = legend_line() + "   Data: MeteoSwiss (unofficial use)"
    place_name = place[0] if place else None

    def screen(i: int) -> str:
        head = header(pics[i], now, loaded[i][1], place_name)
        bar = timeline(pics, i, layout.w) if len(pics) > 1 else ""
        return "\n".join([head, bar, *maps[i], footer])

    if not animate:
        try:
            print(screen(0), flush=True)
        except BrokenPipeError:  # e.g. piped into `head`
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0

    out = sys.stdout
    out.write("\x1b[?1049h\x1b[?25l\x1b[2J")  # alternate screen, hide cursor
    try:
        loop = 0
        while True:
            for i in range(len(pics)):
                out.write("\x1b[H" + screen(i).replace("\n", "\x1b[K\n") + "\x1b[K")
                out.flush()
                if i + 1 < len(pics):
                    gap_min = (pics[i + 1].timestamp - pics[i].timestamp) / 60
                    time.sleep(min(1.0, max(0.05, gap_min / args.speed)))
            time.sleep(1.5)
            loop += 1
            if args.loops and loop >= args.loops:
                break
    except KeyboardInterrupt:
        pass
    finally:
        out.write(RESET + "\x1b[?25h\x1b[?1049l")
        out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
