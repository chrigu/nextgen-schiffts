"""The answer for one place, as plain data: shared by the CLI (`--json`) and the API."""

from __future__ import annotations

from datetime import datetime

from schiffts.forecast import TYPE_RANK, TZ, Summary
from schiffts.geo import Place
from schiffts.legend import BANDS, Band
from schiffts.source_web import Sample

DRY_BELOW = BANDS[0].min  # mm/h


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).isoformat(timespec="seconds")


def band_json(band: Band | None) -> dict:
    return {"min": band.min if band else None, "max": band.max if band else None}


def document(place: Place, summary: Summary, samples: list[Sample], generated: float,
             warnings: list[str]) -> dict:
    """The `schiffts --json` document."""
    return {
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


# Precipitation type as a small number for microcontrollers.
TYPE_CODE = {None: 0, "sleet": 1, "snow": 2, "freezing rain": 3}


def compact(summary: Summary, generated: float) -> dict:
    """A few integers for a microcontroller (`/v1/esp`):

    wet   1 if it is raining now
    lvl   intensity now, 0 (dry) to 9 (see the legend)
    out   minutes until the current rain stops; -1 = dry now, or not within the data
    in    minutes until the next rain starts; -1 = none within the data
    peak  strongest level of the current or next rain, 0 = none
    ty    precipitation type of the current or next rain: 0 none, 1 sleet, 2 snow, 3 freezing rain
    """
    def minutes(ts: int) -> int:
        return max(0, round((ts - generated) / 60))

    spells = list(summary.spells)
    current = spells.pop(0) if summary.wet and spells else None
    upcoming = spells[0] if spells else None
    focus = current or upcoming
    types = focus.types if focus else ()
    ty = max((TYPE_CODE[t] for t in types), default=0)
    return {
        "wet": int(summary.wet),
        "lvl": summary.now.level if summary.now else 0,
        "out": minutes(current.end) if current and current.end is not None else -1,
        "in": minutes(upcoming.start) if upcoming else -1,
        "peak": focus.peak.level if focus else 0,
        "ty": ty,
    }
