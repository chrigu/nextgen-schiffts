"""Command-line interface: `schiffts` (rain now and forecast) and `schiffts config`.

Exit codes: 0 = ok, 1 = data error (network, format, place not found or
outside the radar area), 2 = usage or config-file error.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from schiffts import __version__, config
from schiffts.config import Config, ConfigError
from schiffts.forecast import TYPE_RANK, TZ, Summary, hhmm, summarize
from schiffts.geo import Place, check_coordinates, geocode
from schiffts.legend import BANDS, COLORS, Band
from schiffts.source_web import Sample, SourceError, WebSource

PROG = "schiffts"
DRY_BELOW = BANDS[0].min  # mm/h
STEPS = (5, 10, 15, 20, 30, 60)  # row steps in minutes
clock = time.time  # replaced in tests


class UsageError(Exception):
    """Exit code 2."""


# --- rows ---------------------------------------------------------------------
@dataclass(frozen=True)
class Row:
    """Samples of one kind within one row step: shows the heaviest band, so
    thinning the rows never hides rain."""

    t: int                  # first sample in the row
    kind: str
    band: Band | None
    types: tuple[str, ...]
    now: bool               # holds the latest measurement


def auto_step(span_h: float) -> int:
    """Row step in minutes for a window of `span_h` hours (past + forecast)."""
    return 10 if span_h <= 6 else 30 if span_h <= 12 else 60


def make_rows(samples: list[Sample], step_min: int, as_of: int) -> list[Row]:
    def key(s: Sample):
        # The latest measurement ("now") always gets a row of its own, so the
        # row time matches the "as of" time of the summary.
        return ("now",) if s.timestamp == as_of else (s.kind, s.timestamp // (step_min * 60))

    rows: list[list[Sample]] = []
    for s in samples:
        if rows and key(rows[-1][0]) == key(s):
            rows[-1].append(s)
        else:
            rows.append([s])
    out = []
    for group in rows:
        wet = [s.band for s in group if s.band]
        types = {s.ptype for s in group if s.ptype}
        out.append(Row(t=group[0].timestamp, kind=group[0].kind,
                       band=max(wet, key=lambda b: b.level) if wet else None,
                       types=tuple(sorted(types, key=TYPE_RANK.get)),
                       now=any(s.timestamp == as_of for s in group)))
    return out


# --- output -------------------------------------------------------------------
RADAR_COLOR = {}
for _c, _b in COLORS.items():
    RADAR_COLOR.setdefault(_b.level, _c)  # first colour per band = the radar colour


def use_color(stream) -> bool:
    return stream.isatty() and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"


def bar(band: Band | None, color: bool) -> str:
    if band is None:
        return ""
    text = "▮" * band.level
    if not color:
        return text
    r, g, b = (int(RADAR_COLOR[band.level][k:k + 2], 16) for k in (0, 2, 4))
    return f"\x1b[38;2;{r};{g};{b}m{text}\x1b[0m"


def render_text(place: Place, summary: Summary, samples: list[Sample], generated: float,
                step_min: int, color: bool) -> str:
    radar = f"radar {hhmm(summary.as_of)}" if summary.measured else "no radar measurement"
    lines = [f"{place.name} — {hhmm(generated)} ({radar})", summary.text, ""]
    rows = make_rows(samples, step_min, summary.as_of)
    day = datetime.fromtimestamp(generated, TZ).date()
    for row in rows:
        d = datetime.fromtimestamp(row.t, TZ)
        if d.date() != day:
            day = d.date()
            lines.append(d.strftime("%a %d.%m."))
        kind = "measured" if row.kind == "measurement" else "forecast"
        rate = row.band.label() if row.band else "-"
        level = row.band.level if row.band else 0
        cells = [f"{hhmm(row.t)}  {kind}  {rate:<11}", bar(row.band, color) + " " * (len(BANDS) - level)]
        if row.types:
            cells.append(" " + ", ".join(row.types))
        if row.now:
            cells.append(" ← now")
        lines.append("".join(cells).rstrip())
    return "\n".join(lines)


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).isoformat(timespec="seconds")


def band_json(band: Band | None) -> dict:
    return {"min": band.min if band else None, "max": band.max if band else None}


def render_json(place: Place, summary: Summary, samples: list[Sample], generated: float,
                warnings: list[str]) -> str:
    doc = {
        "place": {"name": place.name, "lat": place.lat, "lon": place.lon},
        "generated_at": iso(generated),
        "now": {"as_of": iso(summary.as_of), "measured": summary.measured, "wet": summary.wet,
                **band_json(summary.now)},
        "summary": summary.text,
        "dry_below": DRY_BELOW,
        "frames": [{"t": iso(s.timestamp), "kind": s.kind, **band_json(s.band), "type": s.ptype}
                   for s in samples],
        "warnings": warnings,
    }
    return json.dumps(doc, ensure_ascii=False, indent=2)


# --- main command -------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog=PROG,
        description="Rain now and forecast for one place in Switzerland (MeteoSwiss radar, unofficial).",
        epilog=f"Set the default place with `{PROG} config set-place NAME`; "
               f"see `{PROG} config --help`. Dry means below {DRY_BELOW:g} mm/h.")
    where = ap.add_argument_group("place (default: the configured place)")
    where.add_argument("--place", metavar="NAME", help="town, postcode, address or landmark")
    where.add_argument("--lat", type=float, help="latitude (WGS84), with --lon")
    where.add_argument("--lon", type=float, help="longitude (WGS84), with --lat")
    where.add_argument("--name", help="label for --lat/--lon")
    ap.add_argument("--hours", type=float, metavar="H",
                    help=f"forecast hours (default from config, else {config.DEFAULT_HOURS:g}; "
                         f"up to {config.MAX_HOURS:g})")
    ap.add_argument("--past", type=float, metavar="H",
                    help=f"hours of measurements to show (default from config, else "
                         f"{config.DEFAULT_PAST:g}; up to {config.MAX_PAST:g})")
    ap.add_argument("--step", type=int, choices=STEPS, metavar="MIN",
                    help="minutes per row; a row shows its heaviest frame "
                         "(default: 10, 30 or 60 by window length)")
    out = ap.add_mutually_exclusive_group()
    out.add_argument("--short", action="store_true", help="only the one-line summary")
    out.add_argument("--json", action="store_true", help="machine-readable output")
    ap.add_argument("--dump-frames", type=Path, metavar="DIR", help=argparse.SUPPRESS)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    return ap


def resolve_place(args, cfg: Config) -> Place:
    if args.place is not None:
        return geocode(args.place)
    if args.lat is not None:
        try:
            check_coordinates(args.lat, args.lon)
        except ValueError as e:
            raise UsageError(str(e)) from None
        return Place(args.name or f"{args.lat:.4f}, {args.lon:.4f}", args.lat, args.lon)
    if cfg.place:
        check_coordinates(cfg.place.lat, cfg.place.lon)
        return cfg.place
    raise UsageError(f"no place configured: run `{PROG} config set-place NAME` "
                     f"or use --place NAME or --lat/--lon")


def run(argv: list[str]) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if (args.lat is None) != (args.lon is None):
        ap.error("--lat and --lon go together")
    if args.place is not None and args.lat is not None:
        ap.error("use either --place or --lat/--lon")
    if args.name is not None and args.lat is None:
        ap.error("--name goes with --lat/--lon")
    try:
        hours = config.check_hours(args.hours) if args.hours is not None else None
        past = config.check_past(args.past) if args.past is not None else None
    except ValueError as e:
        ap.error(f"--{e}")

    try:
        cfg = config.load()
        hours = cfg.hours if hours is None else hours
        past = cfg.past if past is None else past
        place = resolve_place(args, cfg)
        if args.place is not None and args.short:
            print(f"Place: {place.name}", file=sys.stderr)
        source = WebSource(dump_dir=args.dump_frames)
        generated = clock()
        x, y = place.lv03_km()
        samples = source.timeline(x, y, now=generated, past_h=past, hours_h=hours)
        summary = summarize(samples, hours)
    except (UsageError, ConfigError) as e:
        print(f"{PROG}: {e}", file=sys.stderr)
        return 2
    except SourceError as e:  # includes OutOfAreaError and GeocodeError
        print(f"{PROG}: {e}", file=sys.stderr)
        return 1

    if args.json:
        print(render_json(place, summary, samples, generated, source.warnings))
    else:
        for w in source.warnings:
            print(f"{PROG}: warning: {w}", file=sys.stderr)
        if args.short:
            print(summary.text)
        else:
            step = args.step or auto_step(past + hours)
            print(render_text(place, summary, samples, generated, step, use_color(sys.stdout)))
    if args.dump_frames:
        print(f"{PROG}: frames saved to {args.dump_frames}", file=sys.stderr)
    return 0


# --- config command -----------------------------------------------------------
def config_main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog=f"{PROG} config", description="Show or change the config file.")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    sub.add_parser("show", help="print the config file path and settings")
    sp = sub.add_parser("set-place", help="set the default place (by name, or --lat/--lon)")
    sp.add_argument("query", nargs="?", metavar="NAME", help="town, postcode, address or landmark")
    sp.add_argument("--lat", type=float)
    sp.add_argument("--lon", type=float)
    sp.add_argument("--name", help="label for --lat/--lon")
    args = ap.parse_args(argv)
    path = config.config_path()

    try:
        if args.cmd == "show":
            exists = path.is_file()
            cfg = config.load(path)
            print(f"Config file: {path}" + ("" if exists else " (not created yet)"))
            if cfg.place:
                print(f"Place: {cfg.place.name} ({cfg.place.lat:.4f}, {cfg.place.lon:.4f})")
            else:
                print(f"Place: not set (`{PROG} config set-place NAME`)")
            print(f"Window: {cfg.past:g} h past, {cfg.hours:g} h forecast")
            return 0

        if (args.query is None) == (args.lat is None):
            sp.error("give either NAME or --lat/--lon")
        if (args.lat is None) != (args.lon is None):
            sp.error("--lat and --lon go together")
        if args.name is not None and args.lat is None:
            sp.error("--name goes with --lat/--lon")
        cfg = config.load(path)
        if args.query is not None:
            place = geocode(args.query)
        else:
            try:
                check_coordinates(args.lat, args.lon)
            except ValueError as e:
                sp.error(str(e))
            place = Place(args.name or f"{args.lat:.4f}, {args.lon:.4f}", args.lat, args.lon)
        config.save(Config(place, cfg.hours, cfg.past), path)
        print(f"Place set to {place.name} ({place.lat:.4f}, {place.lon:.4f}) in {path}")
        return 0
    except ConfigError as e:
        print(f"{PROG}: {e}", file=sys.stderr)
        return 2
    except SourceError as e:
        print(f"{PROG}: {e}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        if argv[:1] == ["config"]:
            return config_main(argv[1:])
        return run(argv)
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130
