# Plan: a light HTTP API (`schiffts-api`)

Goal: the same answer as `schiffts --json`, over HTTP, for any point in
Switzerland. It should be cheap to run (one small server) and gentle on
MeteoSwiss (one shared fetcher instead of one per user).

## Summary
- **One small Python process.** A background thread follows the MeteoSwiss data
  version. Requests are answered from memory and never wait on MeteoSwiss in the
  common case.
- **Store rasters, not polygons.** A decoded website frame takes 2–9 MB
  (measured on the fixtures), so a full day of ~280 frames would need ~1 GB.
  Each frame is therefore rasterized once to the 640 × 710 grid at cell centres:
  one byte per 1 km cell holding the band level and the precipitation type,
  454 KB per frame and ~130 MB for everything.
  - **Lookups:** a lookup becomes an array index (µs) instead of a polygon test
    (0.1–0.5 ms).
  - **Accuracy:** at cell centres the website polygons equal the radar data
    (100 % agreement with RZC, see `PLAN-opendata.md`), so nothing real is lost.
  - **Speed:** rasterizing takes 3–15 ms per frame with the existing
    `Frame.rasterize(255.0, 480.0, 1, 710, 640)`.
- **Same core, new front.** The API reuses `geo`, `forecast.summarize` and the
  JSON layout of `cli.render_json`. It adds a WSGI app (stdlib only) and an
  in-memory frame store.
- **Deployment:** one container behind a TLS reverse proxy on a 1 vCPU / 1 GB
  server. The only runtime dependency is a production WSGI server (`waitress`,
  pure Python), in an optional extra `schiffts[api]`. The CLI stays stdlib-only.

> [!IMPORTANT]
> **Data rights decide what a public instance may serve.** The website JSON is an
> internal format with no stated licence. Serving it to the public is
> redistribution, which the CLI (one user fetching for themselves) is not.
> - **Private use** (yourself, family, a home dashboard) is the same use as the CLI.
> - **Public instance:**
>   - use the open-data RZC measurements (CC-BY, "Source: MeteoSwiss"; see
>     `PLAN-opendata.md`)
>   - serve the website forecast **only after asking MeteoSwiss**
>     (opendata@meteoswiss.ch or the contact form). The alternative is the hourly
>     open-data forecast.
>
> The API is designed so that the source per part (`measurement`, `forecast`)
> is configuration, not code.

## API

Version prefix `/v1`, GET only, JSON with UTF-8 and CORS `*`.

### `GET /v1/rain`
Query parameters:

| Parameter | Meaning |
|---|---|
| `lat`, `lon` | WGS84 (required unless `place`) |
| `place` | town, postcode, address or landmark (geocoded via geo.admin.ch, cached) |
| `hours` | forecast hours, 0 < h ≤ 30, default 2 |
| `past` | hours of measurements, 0 ≤ h ≤ 6, default 0.5 |
| `lang` | later; English only for now |

The response is the `--json` schema unchanged, plus:
- `data_version`: the MeteoSwiss animation version
- `source`: e.g. `{"measurement": "meteoswiss-web", "forecast": "meteoswiss-web"}`
- `attribution`: `"Source: MeteoSwiss"`
- `cell`: `{x, y}` LV03 km of the grid cell used
- `stale`: true if the data couldn't be refreshed for more than 15 min

### `GET /v1/rain.txt`
The same parameters; returns the summary line as `text/plain`. Meant for
`curl`, shell prompts, iOS Shortcuts and status bars.

### `GET /v1/status`
`data_version`, the latest measurement time, the last successful refresh, the
number of frames held, warnings, and `ok | degraded | down`.

### `GET /healthz`
200 if the process is up and the data is not older than 30 min; otherwise 503.
Used by the container health check and uptime monitoring.

### Errors
JSON `{"error": {"code": "...", "message": "..."}}`. The messages are the same
as the CLI's.

| Status | Code | When |
|---|---|---|
| 400 | `bad_request` | missing or invalid parameters (`check_hours`, `check_past`, coordinates) |
| 404 | `place_not_found` | geocoding found nothing (with the suggestions) |
| 422 | `outside_area` | point outside the radar grid |
| 429 | `rate_limited` | over the per-IP limit, with `Retry-After` |
| 503 | `no_data` | no data loaded yet, or MeteoSwiss unreachable with nothing cached |

### Caching for clients
- `Cache-Control: public, max-age=60`.
- `ETag` = hash of (data version, cell, hours, past). A conditional request is
  answered with 304 without computing anything.
- Coordinates are snapped to the 1 km cell before computing, so nearby requests
  share results. An LRU cache keyed by (version, cell, hours, past) holds ~10,000
  entries.

## Server design

```
src/schiffts/
├── store.py      # FrameStore: rasters per frame, refresh thread, versioning
├── api.py        # WSGI app: routing, validation, rendering, rate limit
└── cli.py        # unchanged; JSON building moves to a shared helper
```

### FrameStore (`store.py`)
- **Raster per frame:** `bytes` of 640 × 710. The low 4 bits hold the band level
  (0 = dry, 1–9) and bits 4–5 the precipitation type (0 none, 1 sleet, 2 snow,
  3 freezing rain; the same priority as `TYPE_ORDER`). The raster is built once
  from the rain frame plus, for forecasts, its three type frames.
- **Snapshot:** an immutable `Snapshot(version, pictures, rasters: dict[url, bytes])`.
  Requests read the current snapshot reference, so there are no locks on the
  read path. The refresher builds the next snapshot and swaps the reference.
- **Refresh loop**, every 60 s (the `versions.json` max-age):
  1. Fetch `versions.json`. If the version is unchanged, stop.
  2. Fetch the new `animation.json`.
  3. Reuse the rasters of frames whose URL is unchanged. Measurements keep their
     URL; forecast URLs change with each INCA run.
  4. Build the missing rasters with the existing `WebSource.frames` (8 workers)
     and its disk cache.
  5. Swap in the new snapshot. Drop rasters no longer listed.
- **Load on MeteoSwiss:** about one new measurement frame every 5 min, plus a
  full forecast set per INCA run. The full set is ~200 rate and ~600 type frames,
  ~20–40 MB. To limit this:
  - **Eager:** frames up to +3 h (covers the default window and most requests).
  - **Lazy:** frames beyond +3 h only when a request needs them, built once per
    version and then shared. Those requests are slower the first time (~1–3 s).
  - Measure the real forecast-version cadence and volume in step 1, and set the
    eager horizon from that.
- **Failure:** keep serving the last snapshot and set `stale` after 15 min.
  `status` becomes `degraded`, and decode errors are logged as a format alarm.
  With the open-data source in place, fall back to RZC for measurements, as
  `auto` in `PLAN-opendata.md`.

### Changes to existing code
- **`WebSource`:** `animation()` caches its answer for the lifetime of the
  object. That's fine for the CLI but wrong for a server. Add `refresh()`, or
  have the store use a new `WebSource` per refresh (they share the disk cache).
  Also stop the `_frames` dict from growing without bound.
- **`Sample` lookup from rasters:** the store builds `Sample`s directly
  (`timeline_from_rasters(snapshot, cell, now, past, hours)`). It reuses
  `select_window`, so the merge rules stay in one place.
- **JSON:** move the body of `cli.render_json` to a `report.py` used by both
  the CLI and the API.

### WSGI app (`api.py`)
- Plain WSGI, with no framework: about 5 routes and query parsing via
  `urllib.parse`.
- **Development and tests:** `wsgiref.simple_server`, or calling the app
  directly with a fake environ.
- **Production:** `waitress-serve --threads 8 schiffts.api:app`. `http.server`
  is explicitly not meant for production, and waitress is small and pure Python.
- **Rate limit:** an in-process token bucket per IP (e.g. 60 requests/min,
  burst 20), using `X-Forwarded-For` only from the trusted proxy.
  `place=` lookups cost more (geocoding), so they get a lower limit, and their
  results are cached for 30 days.
- **Limits:** query string ≤ 512 bytes, GET/HEAD only (others get 405), and
  no request bodies.
- **Logs:** one line per request with the path, status and duration. Truncate
  IPs to /24 or /48: there's no need to store who asked about which place.

## Deployment
- **Container:**
  - base `python:3.12-slim`; `pip install .[api]`
  - runs as a non-root user
  - health check: `curl -f localhost:8080/healthz`
  - `SCHIFFTS_CACHE_DIR` on a small volume (~200 MB), so restarts are warm
- **Reverse proxy:** Caddy, for automatic TLS, gzip/zstd (the JSON compresses
  ~10×) and access logs.
- **Host:** one small server, ideally in Switzerland or nearby. 1 vCPU / 1 GB
  RAM is enough: ~130 MB of rasters plus Python. Serverless (Lambda, Cloud Run
  with scale-to-zero) doesn't fit well, because every cold start would refetch
  and rasterize frames. Use it only with min-instances = 1.
- **Monitoring:**
  - an uptime check on `/healthz`
  - an alert when `/v1/status` reports `degraded` for more than 30 min (usually a
    MeteoSwiss format change: the canary from `test_fixtures.py`, now live)
- **Expected capacity** (to verify in step 5): cached answers are ~1 ms, and
  uncached ones need ~50–150 index lookups plus `summarize`, well under 10 ms.
  One vCPU should serve hundreds of requests per second, far more than the rate
  limit allows per client.

## Clients
- **The CLI:** `--source api` with `SCHIFFTS_API_URL`. It gets the same output
  without downloading frames, which is useful on slow connections. The CLI
  already renders from `Sample`s, so the API source only has to turn `frames` in
  the JSON back into `Sample`s.
- **Notifications** (the reason `--json` exists): a cron job or Home Assistant
  `rest` sensor polling `/v1/rain?…&hours=1`. A push "rain starts in 20 min"
  service is a separate project on top of this.

## Steps
1. **Measure first:** log the `versions.json` changes for a day (cadence of new
   measurements and new forecast runs), plus the frames and bytes per forecast
   run. This sets the eager horizon and checks the load estimate on MeteoSwiss.
2. **FrameStore:** rasters with packed types, snapshots, the refresh thread, and
   eager plus lazy loading. Tests: a raster lookup equals `Frame.band_at` at
   cell centres on all fixtures; a version swap; stale data on fetch failure;
   eviction.
3. **Shared JSON** (`report.py`) and `timeline_from_rasters`. The CLI output must
   stay byte-identical (the existing CLI tests cover it).
4. **WSGI app:** the routes, validation, errors, ETag/304, LRU, rate limit and
   logging. Tests call the app directly with the fake source, so they need no
   network.
5. **Load test** locally with `hey` or `wrk`: cached and uncached requests, and
   a version swap under load.
6. **Container and deploy:** a Dockerfile, a Caddyfile example and a README
   section (self-hosting, data rights, attribution).
7. **Data rights:** decide private-only versus a public instance. For public:
   use open-data measurements (`PLAN-opendata.md`, steps 1–3) and ask MeteoSwiss
   about the forecast.
8. **Optional:** `--source api` in the CLI, and a Home Assistant example.

## Not planned
- **Accounts or API keys:** not needed at this scale; add them only if the rate
  limit isn't enough.
- **Map tiles or images:** the API answers point questions. A map is
  `schiffts-radar`'s job, or the MeteoSwiss website's.
- **A database:** everything is either derived from MeteoSwiss (rebuilt on
  start from the disk cache) or a cache.
