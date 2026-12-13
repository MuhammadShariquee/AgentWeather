# API findings (Phase 2)

**Evidence levels**
- **Live-tested**: observed in a real run of `scripts/verify_apis.py` (first run: 7 Dec 2026,
  report generated 11:41 UTC, from the project owner's machine in Pakistan).
- **Documented**: read in provider documentation; not confirmed by a live run.
- **Unverified**: neither.

## Live results (first run, 7 Dec 2026)

### OpenWeather: works (free key)
| Item | Result |
|---|---|
| Current weather | Pass. Fresh (under 1 minute old). Sample: 20.0 °C, 45% humidity, wind 4.6 m/s from 350°, 40% cloud |
| Forecast | Pass. 40 entries, 3-hour steps, `pop` present. **Only 1 of 40 entries carried a rain field**, so 39 are assumed zeros under the data contract in the README |
| Current precipitation | No `rain` field, so reported as `0.0` with `precip_assumed_zero=True` (this is the case the data contract protects) |
| Air Pollution endpoint | Pass. Live PM2.5 77.5 and PM10 104.6 µg/m³, plus NO2, O3, SO2, CO, NH3. Uses OpenWeather's own 1 to 5 index (it showed 5), not US AQI. How the values are produced (station vs model) is **unverified** |
| UV index (One Call 3.0) | **Not available on this key.** HTTP 401: One Call 3.0 needs a separate subscription |

### AQICN: no usable live Lahore station found so far
| Item | Result |
|---|---|
| Token / API | Works (search, feed and map endpoints responded) |
| Search "Lahore" | 1 result: `@11765` "Lahore US Embassy, Pakistan" |
| Station freshness | **About 657 days old** (age 946,001 minutes; last update around February 2025). Its `aqi: 34` is an old reading, not a current one |
| Pollutants on that station | PM2.5 only (plus temperature, humidity, pressure, wind) |
| Stations with current data within about 30 km (map bounds) | **0** |
| Cause of the stale feed | Unknown. Not investigated |
| Not yet probed | City feed (`feed/lahore/`), nearest-station geo feed, a ~110 km search box, keywords "Pakistan"/"Punjab". The updated script now probes these. Re-run `python scripts/verify_apis.py --only aqicn` |

The first version of the script reported this stale station as **PASS**. That was a script bug,
fixed in the same phase: stale data now shows as `info`/`fail`, and a required probe,
`aqicn_fresh_station_available`, passes only if a station updated within 180 minutes with PM2.5
is found.

### Open-Meteo: works
| Item | Result |
|---|---|
| Archive weather (3 days, Jan 2024) | Pass. 72 of 72 rows, no nulls in any of the 5 variables |
| **Archive "latest" data** | The archive returned non-null values through 23:00 UTC on the day of the run, i.e. **hours that had not happened yet**. Its most recent days are therefore not observations or reanalysis. Backfills must stop several days before today (exact margin to be measured in Phase 4) |
| **UV in archive** | **Not available.** `uv_index` is accepted but every value is null |
| Air quality, last 7 days | Pass. 168 of 168 non-null for `us_aqi`, `pm2_5`, `pm10`, NO2, SO2, ozone, CO and `uv_index` |
| **Air quality history start** | **2022-08-05** (found by bisection in 14 requests), about 4.3 years of hourly data. Assumes no gaps afterwards: **to be checked in Phase 4** |
| 365-day requests | Both APIs returned 8,760 rows. In the first run one request hit a 20 s read timeout and needed a retry; a later run was fast (about 1 to 2 s). **Latency is variable**: keep retries and moderate chunk sizes |

## Documented only (not live-tested)
- OpenWeather free plan: 60 calls/min, 1,000,000/month. One Call 3.0 has 1,000 free calls/day but needs a card.
- Open-Meteo air quality is CAMS-**modelled** data; the global model is listed at roughly 45 km resolution and 3-hourly. Attribution to CAMS and Open-Meteo is required.
- Open-Meteo free-tier rate limits were not checked.
- Groq (Phase 8) and Hopsworks (Phase 7) were not touched.

## AQICN terms of use
The terms restrict use in paid apps and "redistribution as cached or archived data", and
require attribution to the World Air Quality Index project and the originating agency. This
matters less if AQICN is not used for live data, but it still applies to anything stored from it.
Not legal advice; mention it to your instructor.

## Decisions (accepted 13 Dec 2026, implemented in Phase 3)

1. **UV and AQI source: Open-Meteo air quality (`us_aqi`, `uv_index`)** for both history and live.
   The report must say plainly that the AQI target is a CAMS-modelled value (about 45 km), not a
   ground-station measurement. Whether UV has history back to 2022-08-05 is checked in Phase 4.
2. **AQICN is kept** but a reading older than 180 minutes is treated as unavailable and logged
   (`stale`). If a fresh station appears it is used automatically, as its own `aqicn_*` columns.
3. **Hopsworks is used from Phase 3** (cloud mode) so the hourly job has persistent storage.
4. **Tell your instructor** that AQICN has no live Lahore station and what replaced it.

**Design choice made by the assistant (change if you disagree):** model-facing WEATHER variables
also use Open-Meteo first (OpenWeather only as fallback and as separate `ow_*` columns), not just
AQI and UV. Reason: it is the only source with history for every variable, so training and live
data share one definition (no training/serving skew). Cost: the newest Open-Meteo hours may be
model output rather than reanalysis. Switchable in `config.yaml` under `fusion.priority`.
