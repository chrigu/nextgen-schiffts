# schiffts

*Schifft's?* (Swiss German: "is it pouring?"). Rain now and the forecast for one
place in Switzerland, in the terminal, from MeteoSwiss radar data.

```
$ schiffts
Zürich (ZH) — 19:45 (radar 19:40)
Dry. Rain expected from 20:30 until 20:50, peak 1–2 mm/h (partly snow).

19:30  measured  -
19:40  measured  -                    ← now
19:45  forecast  -
19:50  forecast  -
...
20:20  forecast  -
20:30  forecast  1–2 mm/h   ▮▮
20:40  forecast  1–2 mm/h   ▮▮        snow
20:50  forecast  -
...
```

> [!WARNING]
> **Unofficial.** schiffts reads the data behind the precipitation map on
> [meteoschweiz.admin.ch](https://www.meteoschweiz.admin.ch). That is an internal
> website format, not a public API: it can change or disappear without notice,
> and schiffts will then fail with an error until it is updated. It is not
> affiliated with or endorsed by MeteoSwiss. For warnings and anything that
> matters, use MeteoSwiss itself. Data: MeteoSwiss; place search:
> swisstopo (geo.admin.ch).

## Install

Python 3.11 or newer; no other dependencies.

```sh
pipx install .        # or: uv tool install .
```

This installs two commands: `schiffts` and `schiffts-radar`.

## Usage

Set your place once:

```sh
schiffts config set-place "Zürich"           # town, postcode, address or landmark
schiffts config set-place --lat 47.37 --lon 8.54 --name Home
schiffts config show
```

The place search uses the first match from geo.admin.ch and always prints what it
found ("Wien" finds a street in Münchenstein, for example), so check the name.

Then:

```sh
schiffts                          # summary and timeline: past 30 min, next 2 h
schiffts --hours 6 --past 1       # another window (forecast up to 30 h, past up to 6 h)
schiffts --place "Bern"           # another place, once
schiffts --lat 46.95 --lon 7.44   # coordinates (WGS84), once
schiffts --short                  # the summary line only
schiffts --json                   # machine-readable
schiffts --step 30                # one row per 30 min
```

### What the output means

- **Rates are bands**, such as 0.2–1 or 1–2 mm/h: the map has colours, not exact
  values.
- **Dry** means below 0.2 mm/h, the lowest band.
- **"Now"** is the latest radar measurement. It is usually 5–10 minutes old, so
  the time is always shown ("as of 19:40", "radar 19:40").
- **Measured** rows are radar measurements; **forecast** rows are the MeteoSwiss
  nowcast (INCA). Where both exist, the measurement is used.
- **Rows** come every 10 minutes (30 or 60 for long windows; change it with
  `--step`). Each row shows the heaviest frame within its time, so a short
  shower is never skipped.
- **Start and stop times** are as accurate as the frames: 5 minutes for the
  next ~6 h, 10 minutes after that. A dry break shorter than 15 minutes doesn't
  count as the rain stopping.
- **Snow, sleet, freezing rain** are shown when the forecast says so
  ("…peak 1–2 mm/h (snow)"). Measurements don't carry a type.

### Config file

`~/.config/schiffts/config.toml` (or `$XDG_CONFIG_HOME/schiffts/config.toml`, or
the path in `$SCHIFFTS_CONFIG`):

```toml
[place]
name = "Zürich (ZH)"
lat = 47.3769
lon = 8.5417

[display]
hours = 2     # forecast hours
past = 0.5    # hours of measurements
```

`schiffts config set-place` rewrites the file with these keys only, so comments
and other keys are not kept.

### JSON

`schiffts --json` prints (frames shortened):

```json
{
  "place": {"name": "Zürich (ZH)", "lat": 47.3769, "lon": 8.5417},
  "generated_at": "2026-12-10T19:45:12+01:00",
  "now": {"as_of": "2026-12-10T19:40:00+01:00", "measured": true, "wet": false, "min": null, "max": null},
  "summary": "Dry. Rain expected from 20:30 until 20:50, peak 1–2 mm/h (partly snow).",
  "dry_below": 0.2,
  "frames": [
    {"t": "2026-12-10T19:40:00+01:00", "kind": "measurement", "min": null, "max": null, "type": null},
    {"t": "2026-12-10T20:30:00+01:00", "kind": "forecast", "min": 1, "max": 2, "type": null},
    {"t": "2026-12-10T20:40:00+01:00", "kind": "forecast", "min": 1, "max": 2, "type": "snow"}
  ],
  "warnings": []
}
```

- **Times** are ISO 8601 in Swiss time (Europe/Zurich).
- **`min`/`max`** are the band in mm/h. Both are `null` when dry; `max` is also
  `null` for the open top band (> 60 mm/h), so test `min` to tell wet from dry.
- **`type`** is `"snow"`, `"sleet"`, `"freezing rain"` or `null`.
- **`frames`** holds every frame in the window, not the thinned rows.
- **`now.measured`** is `false` if no radar measurement was available; the first
  forecast frame then stands in for "now".

### Exit codes

| Code | Meaning |
|---|---|
| 0 | OK |
| 1 | Data error: MeteoSwiss or geo.admin.ch not reachable, unexpected data, place not found, or place outside the radar area |
| 2 | Usage error: bad options, no place configured, or an invalid config file |

Warnings (for example when MeteoSwiss can't be reached and cached data is used)
go to stderr, or into `warnings` with `--json`.

### Cache

Downloads are cached in `~/.cache/schiffts/` (or `$SCHIFFTS_CACHE_DIR`). The
frame list is refreshed after 60 seconds; frames never change and are deleted
after two days. A warm run takes well under a second; a cold one a few seconds.

## Radar animation

`schiffts-radar` plays the radar measurements and then the forecast over
Switzerland in the terminal (24-bit colour):

```sh
schiffts-radar                                         # past 2 h, next 3 h; Ctrl-C to quit
schiffts-radar --lat 47.37 --lon 8.54 --name Zürich    # mark a place
schiffts-radar --once                                  # just the latest measurement
schiffts-radar --ascii                                 # characters instead of colour blocks
```

`--ascii` draws the map with characters, denser for heavier rain
(`. : - = + * # % @` from 0.2 to over 60 mm/h), tinted with the 16 standard
terminal colours. Use it in terminals without 24-bit colour or over SSH. With
`--no-color`, `NO_COLOR` set, or output that isn't a terminal, it's plain text.

See `schiffts-radar --help` for speed, size and window options.

## HTTP API

`schiffts-api` serves the same answer over HTTP, for a small project such as an
ESP32 (private use: every request needs a secret token). Install with
`pip install '.[api]'`, then:

```sh
export SCHIFFTS_API_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')
schiffts-api &
curl "localhost:8080/v1/rain.txt?place=Zürich&token=$SCHIFFTS_API_TOKEN"
curl "localhost:8080/v1/esp?lat=47.37&lon=8.54&token=$SCHIFFTS_API_TOKEN"
curl "localhost:8080/v1/weather?place=Zürich&token=$SCHIFFTS_API_TOKEN"   # weather and icon links
```

Endpoints, the compact ESP format and how to deploy it on a server with HTTPS:
[docs/deploy.md](docs/deploy.md).

## Development

```sh
mise exec -- python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/python -m unittest discover -s tests
```

The tests need no network. `tests/fixtures/` holds real frames; to capture new
ones (for example after a format change), run
`schiffts --dump-frames DIR` and copy what you need from `DIR`.
`PLAN.md` describes the data format and the design decisions.
[docs/glossary.md](docs/glossary.md) explains the terms used in the code and docs.
