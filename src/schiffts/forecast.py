"""Timeline → summary: is it raining now, when does rain start or stop, how heavy.

Works on the `Sample`s a data source returns (see source_web.Sample), so it needs
no network and is the same for every source. Rules (PLAN.md, "Timeline rules"
and "Summary rules"):

- "Now" is the latest measurement, not the wall clock (it is 5–10 min old).
  Without any measurement, the first forecast sample stands in for it.
- Dry means below 0.2 mm/h (the lowest band); `Sample.band is None`.
- A spell is a run of wet samples. Dry stretches shorter than MIN_DRY_GAP
  between wet samples are bridged, so one dry frame inside a shower does not
  split it. A spell ends at the first sample of a dry stretch: that is the
  stop time, accurate to the frame step.
- Times are shown in Europe/Zurich, whatever the machine's timezone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from schiffts.legend import Band
from schiffts.source_web import TYPE_ORDER, Sample

TZ = ZoneInfo("Europe/Zurich")
MIN_DRY_GAP = 15 * 60  # seconds; shorter dry stretches inside rain are bridged
COVERAGE_SLACK = 15 * 60  # data ending this much before the window end is fine
TYPE_RANK = {name: k for k, (name, _) in enumerate(TYPE_ORDER)}


def hhmm(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%H:%M")


@dataclass(frozen=True)
class Spell:
    """A run of wet samples (with short dry stretches bridged)."""

    start: int              # first wet sample
    end: int | None         # first sample of the following dry stretch; None = still wet at the last sample
    peak: Band
    types: tuple[str, ...]  # precipitation types seen, most hazardous first
    partly_typed: bool      # some wet forecast samples had no type


@dataclass(frozen=True)
class Summary:
    as_of: int                    # time of "now": the latest measurement (or first forecast)
    measured: bool                # False if no measurement was available
    now: Band | None              # rate now; None = dry
    spells: tuple[Spell, ...] = field(default=())  # from now on, in time order
    until: int = 0                # last sample: how far the data reaches
    text: str = ""

    @property
    def wet(self) -> bool:
        return self.now is not None


def clean(samples: list[Sample]) -> list[Sample]:
    """Sorted by time; forecasts at or before the latest measurement dropped
    (measurements win where they overlap)."""
    samples = sorted(samples, key=lambda s: (s.timestamp, s.kind != "measurement"))
    meas = [s.timestamp for s in samples if s.kind == "measurement"]
    last = max(meas) if meas else None
    out, seen = [], set()
    for s in samples:
        if last is not None and s.kind == "forecast" and s.timestamp <= last:
            continue
        if s.timestamp in seen:
            continue
        seen.add(s.timestamp)
        out.append(s)
    return out


def find_spells(samples: list[Sample]) -> list[Spell]:
    """Spells in time-ordered samples."""
    spells: list[Spell] = []
    k, n = 0, len(samples)
    while k < n:
        if samples[k].band is None:
            k += 1
            continue
        start, wet = k, [samples[k]]
        k += 1
        end: int | None = None
        while k < n:
            if samples[k].band is not None:
                wet.append(samples[k])
                k += 1
                continue
            # A dry stretch: bridge it if rain resumes within MIN_DRY_GAP.
            j = k
            while j < n and samples[j].band is None:
                j += 1
            if j < n and samples[j].timestamp - samples[k].timestamp < MIN_DRY_GAP:
                k = j
                continue
            end = samples[k].timestamp
            k = j
            break
        fc = [s for s in wet if s.kind == "forecast"]
        types = tuple(sorted({s.ptype for s in fc if s.ptype}, key=TYPE_RANK.get))
        spells.append(Spell(
            start=samples[start].timestamp,
            end=end,
            peak=max((s.band for s in wet), key=lambda b: b.level),
            types=types,
            partly_typed=bool(types) and any(s.ptype is None for s in fc),
        ))
    return spells


def _types(spell: Spell) -> str:
    if not spell.types:
        return ""
    return f" ({'partly ' if spell.partly_typed else ''}{', '.join(spell.types)})"


def _hours(h: float) -> str:
    return f"{h:g} h"


def summarize(samples: list[Sample], hours: float) -> Summary:
    """The summary for a timeline; `hours` is the forecast window asked for
    (only used in "no rain expected in the next N h")."""
    samples = clean(samples)
    if not samples:
        raise ValueError("no samples to summarize")
    meas = [s for s in samples if s.kind == "measurement"]
    current = meas[-1] if meas else samples[0]
    ahead = [s for s in samples if s.timestamp >= current.timestamp]
    spells = find_spells(ahead)
    until = samples[-1].timestamp
    as_of = f"as of {hhmm(current.timestamp)}" + ("" if meas else ", forecast")

    parts: list[str] = []
    later = spells
    if current.band is not None:
        spell = spells[0]  # starts at `current`
        later = spells[1:]
        now_txt = f"It's raining ({current.band.label()}, {as_of})"
        if spell.peak.level > current.band.level:
            now_txt += f", peak {spell.peak.label()}"
        parts.append(now_txt + ".")
        if spell.end is None:
            parts.append(f"Expected to continue beyond {hhmm(until)}{_types(spell)}.")
        else:
            parts.append(f"Expected to stop at {hhmm(spell.end)}{_types(spell)}.")
    elif spells:
        spell = spells[0]
        later = spells[1:]
        until_txt = f"until {hhmm(spell.end)}" if spell.end is not None else f"until after {hhmm(until)}"
        parts.append(f"Dry. Rain expected from {hhmm(spell.start)} {until_txt}, "
                     f"peak {spell.peak.label()}{_types(spell)}.")
    else:
        horizon = current.timestamp + hours * 3600
        if until < horizon - COVERAGE_SLACK:
            parts.append(f"Dry. No rain expected until {hhmm(until)} "
                         f"(the forecast ends there).")
        else:
            parts.append(f"Dry. No rain expected in the next {_hours(hours)}.")
    if later:
        more = later[0]
        parts.append(f"More rain from {hhmm(more.start)}, peak "
                     f"{max((s.peak for s in later), key=lambda b: b.level).label()}"
                     f"{_types(more) if len(later) == 1 else ''}.")
    if not meas:
        parts.append("No current radar measurement.")

    return Summary(as_of=current.timestamp, measured=bool(meas), now=current.band,
                   spells=tuple(spells), until=until, text=" ".join(parts))
