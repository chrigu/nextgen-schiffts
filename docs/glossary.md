# Glossary

Terms that mean something specific in this project.

| Term | Meaning |
|---|---|
| **Schifft's?** | Swiss German for "is it pouring?". The project's name. |
| **Band** | A rain-rate range such as 1–2 mm/h. There are nine; the top one (> 60) is open. The data has colours, not exact values. |
| **Level** | A band's number, 1–9 (0 = dry). Used for bars, the `--ascii` ramp and `lvl` in `/v1/esp`. |
| **Dry** | Below 0.2 mm/h, the lowest band. Anything in a band is **wet**. |
| **Now** | The latest radar *measurement*, not the wall clock. Usually 5–10 min old, so the CLI says "as of HH:MM". |
| **Measurement / forecast** | The two kinds of frame. Measurements are radar (every 5 min, about 6 h back). Forecasts are the nowcast. Where both exist, the measurement wins. |
| **INCA** | The MeteoSwiss nowcast behind the forecast frames (5 min steps for 6 h, then 10 min, up to about 28 h). Not open data. |
| **RZC** | The radar rain-rate product. The open-data version matches the website's measurement frames exactly. |
| **Web source** | The default data source: the internal JSON behind the precipitation map on meteoschweiz.admin.ch. Unofficial, can change without notice. |
| **OGD** | MeteoSwiss Open Government Data (CC-BY). Planned as a second source for measurements; see `PLAN-opendata.md`. |
| **Version** | An id like `20261207_1830` from `versions.json`. Everything under a version never changes, so it caches forever. |
| **Frame** | One map for one point in time, stored as coloured polygons, not a bitmap. |
| **Type frame** | A forecast frame for snow, sleet or freezing rain. Only coverage counts, not colour. |
| **Ring / hole** | A polygon outline is ring 0; further rings in the same shape are holes. |
| **Chain code** | How a ring is encoded in the frame JSON. See `decode_ring` and `PLAN.md`. |
| **Mode A / mode B** | The two drawing modes copied from the site's renderer. Every frame seen so far uses B. |
| **Dry hole** | The colours `333e48` and `ffffff`. Both mean dry. `ffffff` is not in the legend, so nearest-colour matching would wrongly read it as rain. |
| **Grid** | The radar grid: 710 × 640 cells of 1 km, in LV03 km. A place outside it is an error, never "dry". |
| **Cell** | One 1 km grid square. The API snaps a place to its cell. |
| **LV03 / LV95** | Swiss coordinate systems. Frame files say `LV95` but the values are LV03. |
| **Spell** | A run of wet samples. Dry stretches under 15 min inside it are bridged. |
| **Peak** | The heaviest band in a spell. |
| **Partly** | "(partly snow)": only some wet frames of the spell carry that type. |
| **Window** | The time range shown: `--past` hours of measurements plus `--hours` of forecast. |
| **Row** | One timeline line, `--step` minutes wide. It shows the heaviest frame inside, so thinning never hides rain. |
| **Fixture** | A real frame saved in `tests/fixtures/`. Capture new ones with `schiffts --dump-frames DIR`. |
| **Canary test** | A test in `test_fixtures.py` that fails when the site's format changes. |
| **ESP format** | The compact `/v1/esp` answer for a microcontroller: six integers, about 60 bytes. |
| **Stale** | The API couldn't refresh for more than 15 min, so it serves the last snapshot and says so. |
| **Token** | The shared secret every `/v1` API request needs. The API is for private use only, since the website data has no redistribution licence. |
