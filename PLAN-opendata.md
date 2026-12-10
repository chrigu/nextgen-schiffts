# Plan: MeteoSwiss open data as a second source (phase 2)

Research done 2026-12-10, against the live STAC API and the docs at
opendatadocs.meteoswiss.ch. Throwaway scripts and downloads used for the checks
were not kept in the repo.

## Summary
- **Measurements: yes.** The radar rain rate (RZC, "PRECIP") is open data every
  5 min, about 1 min after its time. It is the same field the website map is
  drawn from: the website band matched at **22,077 of 22,077** sampled grid cells.
  It gives exact mm/h instead of bands.
- **Nowcast: no.** The INCA-CH nowcast (5-min rate and precipitation type, 6 h)
  is "data on request" only, and it's not on the roadmap. Nothing open replaces
  the website's 5-min forecast or its snow/sleet/freezing-rain frames.
- **Coarse forecast: yes, but heavy.** "Local forecasting" gives hourly
  precipitation per postcode (INCA/ICON/ECMWF mix, up to +192 h). It is the same
  forecast as the MeteoSwiss app, but it comes as one 32 MB CSV per hourly run
  for all 5,729 points.
- **No dependencies needed.** RZC files are HDF5, but each holds the grid as one
  zlib stream. Stdlib `zlib` + `struct` read it, with results identical to
  `h5py` on 4 files. This replaces the assumption in PLAN.md that open data
  would need `h5py`/`numpy`.

**Recommendation:** keep the website as the default source; it's the only one
with the 5-min forecast and precipitation types. Add open data in two steps:
1. RZC measurements, used for `--source ogd` and as an automatic fallback for the
   measured part when the website fails or changes format.
2. Optional: the hourly local forecast for `--source ogd`, if partial downloads
   (below) prove reliable.

## What's available (checked 2026-12-10)

| Data | STAC collection | Format | Step / delay | Use for schiffts |
|---|---|---|---|---|
| PRECIP (RZC): rain rate | `ch.meteoschweiz.ogd-radar-precip` | ODIM HDF5, 120–260 KB | 5 min / ~1 min | **Yes:** measurements |
| PRECIP-SV (TZC): RZC + side views | same | HDF5 | 5 min | No |
| CombiPrecip (CPC): radar + gauges | same | HDF5 | hourly totals, every 10 min | No (hourly sums, not "now") |
| INCA-CH nowcast (RP rate, NT type, PN snowfall) | none: on request | NetCDF, 1–60 MB | 5 min, 6 h | Not available |
| Local forecasting (point data) | `ch.meteoschweiz.ogd-local-forecasting` | CSV, 32 MB per parameter and run | hourly, +0…192 h | Maybe: hourly forecast |
| ICON-CH1-EPS | `ch.meteoschweiz.ogd-forecasting-icon-ch1` | GRIB2 | every 3 h, 33 h | No: GRIB decoding, big files |

- **Licence:** CC-BY (STAC `license`). The docs say: "may be used without
  restriction; the source must be cited", with the text **"Source: MeteoSwiss"**.
  The terms-of-use page (opendatadocs.meteoswiss.ch/general/terms-of-use) has
  **not been read yet**; do that before release, in particular for any rate or
  fair-use limits.
- **Retention:** 14 days for radar files. Each day is one STAC item
  (`YYYYMMDD-ch`) with ~865 assets. The item JSON is 220 KB, isn't compressed,
  and has `max-age=10`.
- **Server:** CloudFront, `Accept-Ranges: bytes`, no gzip on either JSON or CSV.
  RZC files have `max-age=10`, but a file doesn't change once written.

## RZC format
- **URL:** `https://data.geo.admin.ch/ch.meteoschweiz.ogd-radar-precip/<YYYYMMDD>-ch/rzc<yy><jjj><HHMM>vl.001.h5`.
  `jjj` is the day of the year, times are UTC, and the date folder is the UTC date.
- **Changing name part:** the docs say the `vl` part ("KK, reserved") may change
  when radar sites are down. So don't rely on the name alone: try the expected
  name, and on 404 look the time up in the day's STAC item (prefix `rzc` +
  `yyjjjHHMM`).
- **Time:** the file time is the **end** of the 5-min interval: `what/starttime
  183500`, `endtime 184000` for file `…1840…`. The website frame
  `radar_rzc.20261210_1840.json` is the same measurement.
- **Data:** `dataset1/data1/data` holds 640 rows × 710 columns of big-endian
  float64 mm/h (`quantity RATE`). `undetect` = 0.0 (dry), `nodata` = NaN
  (no radar coverage). Saturation is at 118 mm/h.
- **Grid:** the same as the website: LV95 1 km cells. Row 0 is the north edge
  (y = 479.5 km in LV03); column 0 is x = 255.5 km. So
  `row = round(479.5 − y)` and `col = round(x − 255.5)`, matching `geo.RADAR_GRID`.
  The corner coordinates in `where` match the grid corners computed in step 5.
- **Reading without h5py:** in all 4 files tested (00:00, 09:05, 12:00 and
  18:40, two days), the grid is the only zlib stream, starting at byte 15600.
  Decompressing it gives exactly 640·710·8 bytes, identical to `h5py`.
  - Robust version: scan for a zlib header that decompresses to exactly that
    size; don't hard-code the offset.
  - Checks: exactly one such stream; the file contains `ODIM_H5/V2_4` and
    `CHRZC`; at least one value is 0.0.
  - On any failure, raise `SourceError("unexpected RZC format")`.
  - Optional later: a minimal HDF5 walker (superblock → object header → layout
    message) if the scan ever breaks.
- **Volume:** a 30-min window is 7 files, about 1–1.5 MB cold, against ~65 KB
  per website frame. Files never change after writing, so cache them like
  website frames.

## Local forecasting format (for step 2)
- **Files:** `<YYYYMMDD>-ch/vnut12.lssw.<YYYYMMDDHH00>.rre150h0.csv`, one run per
  hour (the 18:00 run was published at 18:02 UTC). Parameter `rre150h0` is the
  hourly precipitation total in mm, which equals the mean mm/h over the hour.
  Other useful parameters:
  - `rp0003i0`: probability of precipitation over 3 h, in %
  - `rreq10h0`/`rreq90h0`: the 10 % and 90 % quantiles of the hourly total
  - `zprfr0hs`: freezing level, which could hint at snow
- **Columns:** `point_id;point_type_id;Date;rre150h0`; latin-1, `;`-separated.
  Each run file also includes some past hours (the 18:00 run starts at 22:00 the
  previous day).
- **Points:** `ogd-local-forecasting_meta_point.csv` (830 KB, latin-1, changes
  rarely) lists every point with LV95 and WGS84 coordinates:
  - type 1: stations
  - type 2: postcodes, with `point_id = postcode·100 + n`, e.g. 8004 → `800400`
  - type 3: mountain POIs

  Use the nearest type-2 point to the place.
- **Size problem:** 32 MB per run, and it isn't served compressed (gzip would
  make it 3 MB). Rows are grouped by point, and the **type-2 block is sorted by
  `point_id`** (stations and POIs are not). A binary search with HTTP `Range`
  requests over the type-2 block needs about 13 reads of 4 KB, plus one ~6 KB
  read for the point's 219 rows: roughly 60 KB instead of 32 MB.
  - This relies on an ordering the docs don't promise. Check the order of what
    is read, and fall back to "forecast unavailable" (not a full download) if it
    breaks.
- **Open question:** whether `Date` labels the start or the end of the hour.
  Check by comparing past hours of a run against RZC measurements summed per
  hour.

## Integration

### Interface
- Add `source_ogd.py` with an `OgdSource` class that has the same
  `timeline(x, y, now, past_h, hours_h, types)` → `list[Sample]` as `WebSource`.
- Extend `Sample` with an optional `rate: float | None` (exact mm/h; `None` from
  the website). `band` stays, derived from `rate` with the legend bands, so
  `forecast.py` and the CLI rows work unchanged.
- `--json` frames get an additional `rate` field (`null` for website frames).
  That is backwards compatible.
- The text output shows `2.8 mm/h` instead of `2–4 mm/h` when `rate` is set.

### Source selection
`--source web|ogd|auto`, default `auto`:

| Source | Measurements | Forecast | Precipitation types |
|---|---|---|---|
| `web` | website | website (5 min, ~28 h) | yes |
| `ogd` | RZC | local forecasting (hourly) | no |
| `auto` | website, or RZC if the website fails | website | yes |

With `auto`, if the website fails completely, it uses `ogd` with a warning.

### Hourly forecasts
- The summary needs no new rules: spells, start and stop work on any step. The
  precision note changes, though: an hourly step means "from 20:00" really means
  "during 20:00–21:00".
- Keep `kind="forecast"`. Add a `step` field to `Sample` (seconds) so the CLI
  and summary can say "hourly forecast" and pick the row step.
- An hourly total of 0.1 mm is below the 0.2 mm/h dry threshold, so it counts
  as dry, consistent with the website.

### Config and attribution
- Add `[source] name = "auto"` to the config.
- Credit "Source: MeteoSwiss" in the README and in `--json` (`"source"` field),
  and in the text output footer when OGD data was used.

## Steps
1. **RZC reader:** `ogd_rzc.py` with `read_rzc(bytes) -> Grid of floats` (stdlib),
   the checks above, and `rate_at(x, y)`. Fixtures: 2–3 RZC files (≈150 KB each;
   pick a rainy, a dry and a partial-coverage one) plus `h5py`-free snapshot
   values. Test that a corrupted file or a second zlib stream raises.
2. **OgdSource measurements:** URL construction, STAC fallback for name changes,
   cache (immutable files; the STAC item for 60 s), and `timeline()` for
   measurements. The forecast part returns nothing for now.
3. **`Sample.rate`, `--source`, `auto` fallback:** CLI, JSON `rate` and
   `source`, the text output, the config key, README.
4. **Cross-check test (network, opt-in):** a script that compares the website and
   RZC for the same time at sampled cells (expect 100 %). It doubles as a format
   canary for both sources.
5. **Local forecasting (optional):** postcode lookup from `meta_point`
   (cached for 7 days), the range-request binary search, the hourly `Sample`s,
   and resolving the start-vs-end-of-hour question. Then `--source ogd` gives a
   forecast too.
6. **Terms of use:** read them, and record any limits in this plan and the README.

## Not planned
- **ICON-CH1/CH2 GRIB2:** a GRIB2 decoder, big files and a 3-hourly update aren't
  worth it when local forecasting has the same models already reduced to points.
- **Nowcasting with `pysteps`** (extrapolating our own forecast from RZC): it's
  possible in principle, but needs numpy/scipy and gives a worse forecast than
  INCA. Revisit only if the website source disappears.
- **Requesting INCA data from MeteoSwiss:** not open data, so not for a public
  tool.
