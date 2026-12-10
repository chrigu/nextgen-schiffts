# Plan: schiffts – rain now and forecast for one place (CLI)

## Decisions
| Topic | Decision |
|---|---|
| Interface | CLI first |
| Language | Python 3.11+, no runtime dependencies (stdlib only) |
| Place | One place in a config file; can be overridden with `--place` |
| Output language | English |
| Default horizon | 2 h forecast (plus a short look at the past); `--hours` up to ~30 h |
| Data | MeteoSwiss website JSON first; open data as a second source **after** the CLI is done |
| Display timezone | `Europe/Zurich` via `zoneinfo`, whatever the machine's timezone |

### Why Python
- The stdlib covers HTTP, JSON, TOML (`tomllib`) and parallel downloads.
- A prototype (now removed) decoded frames in Python; its decoder was checked against real rainy frames.
- Open data (HDF5 radar files via `h5py`/`numpy`) and nowcasting (`pysteps`) are Python libraries.
- Install with `pipx install .` / `uv tool install .`; easy to schedule with cron/launchd later.

## Data source (reverse-engineered from meteoschweiz.admin.ch "Niederschlag")
1. `GET /product/output/versions.json` → `["precipitation/animation"]` = version, e.g. `20261207_1830`
2. `GET /product/output/precipitation/animation/version__<v>/en/animation.json` → `map_images[0].pictures[]`, each with:
   - `timestamp` (Unix), `data_type` (`measurement` | `forecast`)
   - `radar_url`; forecast frames also have `snow_url`, `snowrain_url`, `freezingrain_url`
3. Frames:
   - Measurement: `/product/output/radar/rzc/radar_rzc.YYYYMMDD_HHMM.json` (every 5 min, ~6 h back)
   - Forecast: `/product/output/inca/precipitation/rate/version__…/rate_YYYYMMDD_HHMM.json` (every 5 min for ~6 h, then every 10 min, ~28 h ahead; checked 2026-12-09)
   - Times in file names are **UTC**.
4. `/en/animation.json` is used. It exists, and `de`/`en`/`fr` list identical frame URLs; only labels like `timepoint` differ (checked 2026-12-09).
5. Server cache headers: `versions.json` has `max-age=60`, frames `max-age=86400`. `animation.json` lives under `version__…`, so it never changes.

### Frame format
- `coords`: LV03 grid in km (the file says `system: "LV95"`, but the values are LV03 km), `x_min=255.5 … x_max=964.5` (710 cells), `y_min=-159.5 … y_max=479.5` (640 cells).
- `areas[]`: `{color, shapes[]}`; each `shape` is a list of rings (ring 0 is the outline, further rings are holes). Typical file order: rain bands from light to heavy, then `ffffff`, then `333e48`.
- Ring `{i, j, o, d, l}`:
  - start at `(i, j)` on a half-cell grid;
  - `d` holds the steps as character pairs (`ord(c) - 77`);
  - each digit of `o` is a sub-cell offset (`digit/10 + 0.05`);
  - `l` is the drawing level (per ring: holes have their own level).
  - Vertex: if `i` is even, `x = x_min + sx·i/2` and `y = y_min + sy·((j-1)/2 + u)`; otherwise the same with x and y swapped.
- Drawing order: taken from the site's renderer (function `Zc`, JS chunk 131, read 2026-12-09). Levels ascending, areas in file order within a level; **the last polygon covering a point wins**. Two modes:
  - **Mode A** (some shape of the first area has holes): whole shapes at the level of ring 0, holes transparent.
  - **Mode B** (otherwise; every frame seen so far): every ring is filled on its own at its own level. Ring 0 takes the area's colour, further rings take the **previous area's** colour (`ffffff` for the first area).
  - On 7 real frames × 19,425 points, mode B and the simple "transparent holes" model gave identical results; the decoder still follows the site exactly.
- The legend is also in `animation.json` → `legend[]` (`min`, `max`, `color`); it lists the forecast colours, only up to the highest band present.
- Colours (mm/h):

| Colour | Rate (mm/h) |
|---|---|
| `9e849a` / `9a7e95` | 0.2–1 |
| `2a00fa` / `0001fc` | 1–2 |
| `2a933b` / `058c2d` | 2–4 |
| `49ff36` / `05ff05` | 4–6 |
| `fcff2d` / `feff01` | 6–10 |
| `faca1e` / `ffc703` | 10–20 |
| `f87c00` | 20–40 |
| `f70c00` | 40–60 |
| `ac00db` | > 60 |
| `333e48` | dry hole (anywhere on the map) |
| `ffffff` | dry hole (inside Switzerland). **Not** in the legend: nearest match would read it as 6–10 mm/h, and the prototype did; 0.3–4 % of Swiss points were affected in the test frames |

  First colour of a pair = radar measurement, second = INCA forecast. Forecast colours above 10–20 mm/h have not been seen yet. Unknown colours map to the nearest legend colour.

- Precipitation-type frames (`snow_url`, `snowrain_url`, `freezingrain_url`): same format, mode B, one colour each plus the dry holes. Only coverage counts: snow `c1dddc`, sleet (`snowrain`) `6beaff`, freezing rain `5aa2ff`.

> [!WARNING]
> This is an internal website format, not an official API: it can change without notice. Keep decoding in one module, cache aggressively, and fail with a clear error message.

## Project structure
```
schiffts/
├── PLAN.md
├── pyproject.toml            # [project.scripts] schiffts = "schiffts.cli:main"
├── src/schiffts/
│   ├── cli.py                # argparse, output
│   ├── config.py             # TOML config load/save (~/.config/schiffts/config.toml)
│   ├── geo.py                # geocoding (api3.geo.admin.ch SearchServer), WGS84 → LV03
│   ├── source_web.py         # versions/animation/frames, parallel fetch, cache
│   ├── decode.py             # chain code → rings, point-in-polygon, drawing-order replay
│   ├── legend.py             # colour → mm/h band
│   └── forecast.py           # timeline → summary
└── tests/
    ├── fixtures/             # saved frames (dry, rainy, frames with holes, forecast colours)
    └── test_*.py
```

## CLI design
```
schiffts                          # configured place: summary + timeline (past 30 min, next 2 h)
schiffts --hours 6 --past 1       # custom window
schiffts --place "Bern"           # one-off override
schiffts --lat 46.95 --lon 7.44   # one-off coordinates
schiffts --short                  # one line: "Dry. Rain expected from 21:40 (0.2–1 mm/h)."
schiffts --json                   # machine-readable (for later notifications)
schiffts config set-place "Zürich"
schiffts config show
```

Config file:
```toml
[place]
name = "Zürich (ZH)"
lat = 47.3769
lon = 8.5417

[display]
hours = 2
past = 0.5
```

Example output:
```
Zürich (ZH) — 19:45
Dry. Rain expected from 20:30 until 21:10, peak 1–2 mm/h.

19:30  measured   -
19:40  measured   -
19:50  forecast   -
...
20:30  forecast   0.2–1 mm/h  ▮
20:40  forecast   1–2 mm/h    ▮▮
```

Timeline rules:
- **Merging:** use measurements up to the latest measured timestamp; drop forecast frames at or before it.
- **Latest measurement:** always fetch the newest measured frame, even with `--past 0`. "Now" is based on it, and it can be 5–10 min old, so show its time ("as of 19:40").
- **Rows:** one row per frame. Both measured and forecast rows come every 5 min near now; show every second row (10 min) by default. Forecasts beyond ~6 h come every 10 min.
- **Precision:** start and end times are accurate to the frame step (5–10 min), so plain "HH:MM" is fine; "around" is only for the stop time when rain is still falling at the window's end.
- **Outside the grid:** if the point is outside `coords`, exit with code 1 and a clear message instead of reporting "dry".
- **Dry** means below 0.2 mm/h (the lowest legend band). Say so in the README and `--json`.

Summary rules:
- **Raining now:** the latest measurement is wet → "It's raining (X mm/h, as of HH:MM). Expected to stop around HH:MM." (or "…continues beyond the window").
- **Dry now, rain forecast:** "Dry. Rain expected from HH:MM [until HH:MM], peak X."
- **Dry throughout:** "Dry. No rain expected in the next N h."
- **Precipitation type:** if a snow / sleet / freezing-rain frame covers the point, add "(snow)" etc. Forecast frames only: measurements have no type URLs. Format checked 2026-12-09 (see Frame format); use `Frame.covered_at`, not the rate legend.

## Status
| Step | State |
|---|---|
| Plan review (timeline rules, timezone, JSON schema, open questions) | ✅ done 2026-12-09 |
| 1. Scaffold | ✅ done 2026-12-09 |
| 2. Decoder and legend | ✅ done 2026-12-09 |
| 3. Tests | ✅ done 2026-12-09 (53 tests) |
| 4. Data access | ✅ done 2026-12-09 |
| 5. Geo and config | ✅ done 2026-12-10 (106 tests) |
| 6. Summary | ✅ done 2026-12-10 (127 tests) |
| 7. CLI | ✅ done 2026-12-10 (155 tests) |
| 8. Cleanup and README | ✅ done 2026-12-10 |
| Phase 2: open data plan | ✅ written 2026-12-10, see `PLAN-opendata.md` |
| Phase 3: HTTP API plan | ✅ written 2026-12-10, see `PLAN-api.md` |

Run the tests with `.venv/bin/python -m unittest discover -s tests` (stdlib `unittest`, no dev dependencies).

Notes from step 1:
- Python 3.12 is pinned with `mise.toml`. Dev setup: `mise exec -- python3 -m venv .venv && .venv/bin/pip install -e .`; the `schiffts` command is then `.venv/bin/schiffts`.
- The prototype `schiffts.py` was removed early (2026-12-09). Port the decoder in step 2 from the description in this plan (Frame format section).
- `git init` done; one commit per step.

Notes from step 2:
- `legend.py`: `Band(min, max, level)`, `band_for(color)`, `is_dry(color)`, `COLORS`, `DRY_COLORS`, `TYPE_COLORS`.
- `decode.py`: `Frame.from_json(data)` decodes once (5–25 ms); `band_at(x, y)` (0.1–0.5 ms) and `covered_at(x, y)` for type frames; both raise `ValueError` outside the grid. `DecodeError` for malformed frames.
- Checked against the prototype algorithm on live frames: 0 differences, apart from the `ffffff` fix.

Notes from step 5:
- `geo.py`: `Place(name, lat, lon)` with `lv03_km()`; `geocode(query)` returns the first SearchServer result (`type=locations`, `sr=4326`); labels are cleaned of HTML and the `<i>category</i>` prefix. The SearchServer answers nonsense with random "fuzzy" results (e.g. `xyzzyqq` → Seuzach): a fuzzy answer counts as no match, and the `GeocodeError` lists up to 3 as suggestions. "First result" can surprise (`Wien` → a street in Münchenstein), so the CLI must print the resolved label.
- `check_coordinates(lat, lon)`: `ValueError` for impossible values, `OutOfAreaError` outside a rough WGS84 box (42–51 N, 1–14 E, where the LV03 formula is meaningful) or outside `RADAR_GRID` (the known frame grid, checked against every fixture). The data source still checks the grid of the frames it gets.
- `http_get(url, service=...)` names the server in errors ("could not reach geo.admin.ch"). `GeocodeError` is a `SourceError`, so the CLI maps all of these to exit code 1.
- `config.py`: path `$SCHIFFTS_CONFIG`, else `$XDG_CONFIG_HOME/schiffts/config.toml`, else `~/.config/schiffts/config.toml`. `load()` gives defaults (no place) when the file is missing; `ConfigError` names the file. `check_hours` (0 < h ≤ 30) and `check_past` (0–6) are for the CLI too. `save()` writes atomically and keeps only the known keys (unknown keys and comments are dropped). `toml_string` escapes `"`, `\` and control characters.

Notes from step 6:
- `forecast.py`: `summarize(samples, hours) -> Summary(as_of, measured, now, spells, until, text)` (`wet` is a property); `find_spells` gives `Spell(start, end, peak, types, partly_typed)`; `hhmm` formats in Europe/Zurich. Pure functions over `Sample`s, no network.
- `clean()` re-applies the merge rule (sorted, forecasts at or before the latest measurement dropped), so the summary doesn't rely on the source doing it.
- Spells bridge dry stretches shorter than 15 min (`MIN_DRY_GAP`), so one dry 5- or 10-min frame inside a shower doesn't produce "stops at 20:05". The stop time is the first frame of the dry stretch.
- Wording decisions (the plan was ambiguous):
  - "Expected to stop at HH:MM", not "around": the time is accurate to the frame step. When still wet at the last frame: "Expected to continue beyond HH:MM" / "Rain expected from HH:MM until after HH:MM".
  - "(as of HH:MM)" only in the raining case; the CLI header shows it otherwise.
  - Types go after the spell: "…peak 1–2 mm/h (snow)", "(partly sleet)" when only some wet forecast frames carry the type, several as "(freezing rain, snow)".
  - Further spells: "More rain from HH:MM, peak X." Past rain (before the latest measurement) is ignored.
  - No measurement at all: the first forecast stands in for "now" ("as of HH:MM, forecast") and "No current radar measurement." is appended.
  - Data ending more than 15 min before the requested window: "No rain expected until HH:MM (the forecast ends there)" instead of "in the next N h".
- Live check 2026-12-10 (6 h window): Zürich raining 2–4, peak 6–10; Davos "(snow)"; Lugano dry; Genève rain from 18:50.

Notes from step 7:
- `cli.py`: `schiffts [--place NAME | --lat --lon [--name]] [--hours H] [--past H] [--step MIN] [--short | --json]`, plus `schiffts config show` and `schiffts config set-place NAME | --lat --lon [--name]` (a separate parser, chosen when the first argument is `config`). `set-place` keeps the configured window.
- Exit codes: 0 ok; 1 data error (network, format, place not found or outside the radar area, including a configured place outside it); 2 usage error, invalid coordinates, no place configured, or a bad config file.
- Rows: one per `--step` minutes (default 10 up to a 6 h window, 30 up to 12 h, 60 beyond). Each row shows the **heaviest** frame in its step, so thinning never hides rain. Measured and forecast frames never share a row, and the latest measurement gets its own row marked `← now`, so its time matches "as of". A date line (`Fri 11.12.`) appears when the day changes. Bars are coloured with the radar colours when stdout is a terminal (off with `NO_COLOR` or `TERM=dumb`). Precipitation types appear after the bar.
- The resolved label is always shown: in the header, in `--json`, and on stderr (`Place: …`) for `--short --place`, so stdout stays one line.
- `--json` follows the schema below, with three additions: `now.measured`, `dry_below` (0.2) and `warnings`. `frames` lists every frame (not thinned). Wet ⇔ `min` is not null (`max` is null for the open > 60 band too). Times are ISO 8601 in Europe/Zurich.
- Source warnings (stale data) go to stderr, or into `warnings` with `--json`.
- `--dump-frames DIR` (hidden): `WebSource(dump_dir=…)` writes animation.json and every frame it decodes, named like the fixtures (`source_web.fixture_name`: type frames get `type_` in front).
- Tests: `test_cli.py` patches `cli.WebSource`, `cli.geocode` and `cli.clock`; dump-frames runs against `FakeSite` from `test_source_web.py`.

## Implementation steps
1. ✅ **Scaffold:** `pyproject.toml` (setuptools, `requires-python >= 3.11`, no dependencies), `src/schiffts/` with `__init__.py`, `__main__.py` and a placeholder `cli.py` (`--version` only), `tests/fixtures/`, stub `README.md`, `.gitignore`, `git init`.
2. ✅ **Decoder and legend:** `decode.py` / `legend.py`, following the site's renderer (modes A/B), with a bounding box per ring, `ffffff` as dry, the forecast colours, and type-frame coverage.
3. ✅ **Tests:** `tests/` with `framekit.py`, a helper that builds synthetic frames in the chain-code format.
   - `test_decode.py`: the ring formula, modes A/B, hole colours, level vs file order, errors, the grid bounds check, `covered_at`, and `rasterize` vs `color_at`.
   - `test_fixtures.py`: format canaries on the real frames (they all decode, use the known grid, have no unknown colours, and type frames carry one type colour), plus a snapshot of town values.
   - `test_legend.py`, `test_geo.py` (swisstopo reference point), and `test_animate.py` (frame selection, layout, timeline).
   - Mutation check: making white "wet", giving holes their own colour, or drawing in file order each makes tests fail.
   - The hidden `--dump-frames DIR` option moves to step 7, since it needs the CLI.
4. ✅ **Data access:** `source_web.py`.
   - `http_get`: User-Agent `schiffts/<version>`, 15 s timeout, 2 retries on network errors and 5xx; no retry on 4xx.
   - `WebSource`: `pictures()`, `cities()`, `frame(path)`, `frames(paths)` (parallel, 8 workers), and `timeline(x, y, now, past_h, hours_h, types=True)`, which returns `Sample(timestamp, kind, band, ptype)`. That is the common interface for a later `source_ogd.py`.
   - `select_window` implements the merge rules (measurements win; the latest measurement is always included). Only frames in the window are fetched, and type frames only for wet forecast samples. Precipitation-type priority: freezing rain > snow > sleet.
   - Disk cache in `~/.cache/schiffts/` (or `$SCHIFFTS_CACHE_DIR`): `versions.json` for 60 s, everything else until pruned after 2 days. Writes are atomic. If MeteoSwiss can't be reached, a stale `versions.json` is used with a warning in `WebSource.warnings`. Decoded frames are kept in memory for the life of a `WebSource`.
   - Errors: `SourceError`, with `OutOfAreaError` for points outside the grid.
   - Measured live: a cold start for 2 places (3 h window) took 4.9 s and 152 downloads; warm, 1 place took 0.4 s. A 3 h window for 2 places uses ~10 MB of cache.
   - `schiffts-radar` now uses `WebSource`.
5. ✅ **Geo and config:** geocode (geo.admin.ch, first result, error if nothing found; always print the resolved label); WGS84 → LV03 with the swisstopo approximation; check the point lies inside the grid. TOML read (`tomllib`) and a minimal writer for the fixed keys that escapes `"` and `\` in strings.
6. ✅ **Summary:** start/end/peak, the precipitation-type flags, and the edge cases (rain at the end of the window, gaps between frames, measured/forecast overlap, no measurement in the window). Follow the timeline rules above.
7. ✅ **CLI:** options and output as above, `--json`, `--short`, hidden `--dump-frames DIR` (saves the fetched frames as new fixtures); exit codes (0 = ok, 1 = data error, 2 = usage error).
   - `--json` schema (keep stable): `{place: {name, lat, lon}, generated_at, now: {as_of, wet, min, max}, summary, frames: [{t, kind, min, max, type}]}`, with times in ISO 8601 and `min`/`max` in mm/h (`null` when dry).
8. ✅ **Cleanup:** ~~remove the prototype~~ (done early); README with install, usage, how to read the output (bands, dry < 0.2 mm/h, "now", row thinning, precision), config file, JSON schema, exit codes, cache, `schiffts-radar`, development, and the "unofficial source" disclaimer. The README examples are real output from `cli.render_text`. Checked: `pip install .` into a fresh venv gives working `schiffts` and `schiffts-radar` commands.

## Side project: `schiffts-radar` (terminal animation) — ✅ first version 2026-12-09
- `src/schiffts/animate.py`, entry point `schiffts-radar`. It plays measurements, then the forecast, over Switzerland. Each character cell holds two pixels (`▀` with 24-bit colours), and playback speed is proportional to the time between frames.
- Options: `--past`/`--hours`, `--speed` (weather minutes per second), `--lat/--lon/--name` to mark a place (with its rate in the header), `--once` (static, also used when not a TTY), `--loops`, `--width`, `--no-labels`.
- Uses `Frame.rasterize` (a scanline fill in `decode.py`; 3–15 ms per frame, matches `color_at` exactly on all fixtures) and `geo.wgs84_to_lv03_km`.
- Fetching goes through `WebSource`, so frames are cached (since step 4).
- `--ascii` (2026-12-10): one character per cell from the ramp ` .:-=+*#%@` (band level 0–9; the heavier of the cell's two pixels), tinted with the 16 standard ANSI colours (`ANSI16`; no standard orange, so 20–40 mm/h is bright red). City names are drawn without a marker (`·` would look like rain) and the place is `X`. Colour only on a terminal; `--no-color` or `NO_COLOR` gives plain text (and also switches the default 24-bit mode to plain `--ascii`). Frames are now kept as band levels, and both modes render from them.
- Ideas: a Swiss border/lake outline (no map data yet), snow overlay from the type frames, keyboard controls (pause, step).

## Phase 2 (after the CLI): MeteoSwiss open data
➡️ Written: **`PLAN-opendata.md`** (2026-12-10). Main findings: RZC measurements are open and readable with the stdlib, and they match the website exactly; the INCA nowcast is **not** open data, so the website stays the default source.

Original brief:
- **What's available:** radar precipitation products (e.g. CombiPrecip/RZC as HDF5), update rate and delay, whether an INCA/nowcast forecast exists, license and attribution, how to access it (STAC / data.geo.admin.ch).
- **Integration:** a `source_ogd.py` behind the same interface as `source_web.py`, giving `(timestamp, kind, mm/h)` for the point; select it with `--source web|ogd`.
- **Benefits:** exact values instead of colour bands; an official, stable source.
- **Cost:** dependencies (`h5py`, `numpy`), larger downloads.
