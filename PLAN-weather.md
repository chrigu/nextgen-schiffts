# Plan: Local weather forecast and icon links

**Yes.** Add a general forecast for the same place as the rain nowcast, with
links to condition icons. Keep the two products separate: schiffts still uses
MeteoSwiss radar for minute-by-minute rain; the new forecast answers broader
questions such as “What will the weather be like tomorrow?”

## Source and scope

- Start with [Open-Meteo](https://open-meteo.com/en/docs) for the private,
  non-commercial deployment. A live request for Zürich returned current
  temperature, WMO condition code and day/night flag, plus three days of
  condition codes and temperature highs/lows in `Europe/Zurich`. Current
  conditions are modeled, not a station observation. Include attribution and
  check the [service terms](https://open-meteo.com/en/terms) before broader use.
- If matching MeteoSwiss's own forecast is a requirement, investigate that
  separately. Its website index advertises a versioned local-forecast product,
  but the point schema, stability and reuse rights are not verified. The OGD
  approach in [PLAN-opendata.md](PLAN-opendata.md) is heavier and is not needed
  for this MVP. Don't hotlink MeteoSwiss pictograms or depend on an internal URL.

## API

Add `GET /v1/weather?place=Zürich` (or `?lat=47.3769&lon=8.5417`). Reuse the
existing place resolution, coordinate validation, authentication and rate
limit. Extract shared location parsing from the rain-specific `hours`/`past`
handling. Return current conditions and a three-day outlook (today plus the next
two days). Example response shape, shortened to one daily entry:

```json
{
  "place": {"name": "Zürich (ZH)", "lat": 47.3769, "lon": 8.5417},
  "current": {
    "valid_at": "2026-12-14T21:00:00+01:00",
    "code": 3, "condition": "Overcast", "temperature_c": 6.9,
    "icon_url": "/icons/weather/overcast.svg"
  },
  "daily": [
    {
      "date": "2026-12-15", "code": 61, "condition": "Light rain",
      "low_c": 4.0, "high_c": 9.7, "icon_url": "/icons/weather/rain.svg"
    }
  ],
  "attribution": "Weather data by Open-Meteo",
  "stale": false
}
```

## Implementation

1. **Fetch independently.** Add a small `src/schiffts/weather.py` provider with
   injectable fetch and clock. Request only the required fields; send coordinates
   but no place names or schiffts tokens to the provider. Cache responses separately
   from radar, keyed by rounded coordinates, with a bounded cache, a ~15-minute
   TTL and a short request timeout. Don't reuse yesterday's day list after Swiss
   midnight. On failure serve a still-valid cached result with `stale: true` for
   at most one hour after fetch; otherwise return `503 weather_unavailable`.
   Weather requests do not refresh radar. Rain routes and `/healthz` are unchanged.
2. **Own the icon links.** *(Done differently: the icons are original shapes defined in
   `icons.py` and rendered to SVG and 1-bit bitmaps, so there is nothing to license or
   bundle. A compact `/v1/weather.esp` with icon IDs and `deploy/weather_icons.h` serve the
   e-paper display; no PNG route.)* Map WMO codes to plain-language labels and an SVG set. Use day/night variants for
   current conditions where useful and a generic icon for unrecognized codes.
   Serve only known filenames from `/icons/weather/` with cache headers and no
   token; the URLs are relative to the API origin. Keep license notices in the
   repo and wheel. Use the condition text as alt text. Add PNGs later only if a
   client needs them (e.g. an ESP32 display without SVG support).
3. **Test and document.** Use offline fixtures for code mapping, day/night,
   unknown codes, missing or malformed data, Swiss midnight and DST, cache expiry,
   and provider failures. Exercise both location inputs, auth, live icon routes
   and unchanged radar endpoints. Check that an installed wheel serves its assets,
   then document a Zürich example and attribution in `docs/deploy.md`.

**Later, if useful:** a combined rain + weather response, hourly forecasts, or
CLI/ESP32 presentation. None is needed to ship the first endpoint.
