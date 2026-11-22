# API findings (Phase 2)

**Evidence levels used below**
- **Documented**: read in official/provider documentation or provider pages during Phase 2 (21 Nov 2026).
  Documentation can be wrong or out of date.
- **Live-tested**: observed from a real call. **Nothing is live-tested yet.** The build
  environment could not reach any of the API hosts and had no credentials. Run
  `python scripts/verify_apis.py` on your machine; it writes `reports/api_verification.md/json`
  with the real results and is the only source for "Live-tested" claims.

## OpenWeather (live weather)

| Item | Finding | Evidence |
|---|---|---|
| Free plan (no card) | Current weather, 5-day/3-hour forecast, Air Pollution, Geocoding. 60 calls/min, 1,000,000 calls/month | Documented |
| UV index | Not in the free endpoints. Standalone UV API retired 2021; UV is in **One Call 3.0** | Documented |
| One Call 3.0 | Separate subscription; first 1,000 calls/day free; **requires card details** | Documented |
| Precipitation | Current weather reports `rain.1h` (mm) only when rain exists; forecast gives `pop` (0 to 1) and `rain.3h` | Documented; client treats a missing key as 0.0 and sets `precip_assumed_zero=True` |
| Air Pollution API | OpenWeather's own 1 to 5 AQI scale (not US AQI); history from 27 Nov 2020 | Documented |
| Forecast resolution | 3-hourly (hourly forecast is a paid plan) | Documented |

Consequence: with a free key, live UV must come from another source (see Decisions).

## AQICN / WAQI (live station-based air quality)

| Item | Finding | Evidence |
|---|---|---|
| Base / auth | `https://api.waqi.info`, free token as `token=` query parameter | Documented |
| Endpoints used | `/feed/@<uid>/`, `/feed/geo:<lat>;<lon>/`, `/search/?keyword=`, `/map/bounds/?latlng=` | Documented (bounds endpoint only partially confirmed) |
| Quota | Default 1,000 requests per second per token | Documented |
| Lahore station candidate | aqicn.org lists "Lahore US Embassy (ID: H11765)" with feed `https://api.waqi.info/feed/@11765/` | Documented. **Not live-tested; freshness, pollutants and reliability unknown** |
| Other Lahore stations | AQICN's Lahore map shows several; which ones expose PM2.5 and update reliably is unknown | Not verified. `verify_apis.py` ranks nearby stations |
| History | Not available through the JSON API (data-platform page only) | Documented |
| `iaqi` values | Per-pollutant AQI sub-indices, not concentrations | Documented |
| Data caveat | Provider states data are unvalidated and may be amended without notice | Documented |

**Terms of use (matters for this project).** The AQICN terms say the data cannot be used in
paid applications, cannot be "redistributed as cached or archived data", and require attribution
to the World Air Quality Index project and the originating agency. Hourly storage in a Feature
Store plus a public dashboard sits close to that line. For a non-commercial course project it
is probably acceptable, but this is not legal advice and not something I can settle. Mitigations
already planned: show attribution on the dashboard, do not offer raw AQICN data for download,
and mention this to your instructor. Decide before Phase 7.

## Open-Meteo (historical backfill)

| Item | Finding | Evidence |
|---|---|---|
| Historical weather | `https://archive-api.open-meteo.com/v1/archive`; `start_date`, `end_date` (yyyy-mm-dd) and `hourly` are the key parameters; reanalysis coverage back to 1940 | Documented |
| Air quality | `https://air-quality-api.open-meteo.com/v1/air-quality`; variables include `us_aqi`, `pm2_5`, `pm10`, gases and `uv_index`; `start_date`/`end_date` supported; `past_days` 0 to 92 | Documented |
| Air quality source | CAMS **modelled** data. A global model is listed at ~45 km resolution, 3-hourly, with history "August 2022 onwards"; the European reanalysis (2013 onwards) covers Europe only, not Lahore | Documented (the row naming the model was not visible in what I read; confirm with the probe) |
| Attribution | Required: credit CAMS ENSEMBLE data and Open-Meteo | Documented |
| UV index in archive | Unknown. UV is documented in the air-quality API, not confirmed for the archive | **Unverified**; probe `openmeteo_archive_uv_index` |
| Free-tier rate limits, max range per request, recent-day lag | I did not read these | **Unverified**; probes `openmeteo_long_range_requests`, `openmeteo_archive_latest_available` |

Consequence: modelled air quality for Lahore is coarse (tens of km) and likely to understate
local peaks compared with a ground station. History may only reach back to about mid-2022.

## Decisions needed (not made yet)

1. **Live UV source.** Options: Open-Meteo air-quality `uv_index` (modelled, keyless) or OpenWeather One Call 3.0
   (card required). Leaning to Open-Meteo for both live and history so UV is consistent. Decide in Phase 3 after the probe.
2. **Training AQI target.** Backfill can only be modelled (Open-Meteo), while live data is station-based (AQICN).
   The two are different quantities. Leaning to: train on one consistent definition, keep a `source` column,
   and measure the offset between them once a few weeks of live AQICN data exist. Decide in Phase 4.
3. **AQICN station.** Choose after seeing live results, then `python scripts/verify_apis.py --set-station <uid>`.
4. **AQICN terms handling.** See above.

## Not covered in Phase 2
Groq (Phase 8) and Hopsworks (Phase 7) were not touched.
