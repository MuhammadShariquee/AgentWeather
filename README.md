# AgentWeather

Agentic weather and air-quality forecasting system. It predicts six headline metrics for
**Lahore, Pakistan** over the next 24 hours (8 prediction targets, 9 model output columns), with a LangGraph agent
layer for alerts, news-style reports and drift monitoring, and a Streamlit dashboard.

> **Status: Phase 3 of 10 code complete (hourly ingestion + features).**
> It passes 91 offline tests against fake APIs. It has **not yet been run against the real APIs,
> Hopsworks or GitHub Actions**: run `python scripts/run_hourly.py` and
> `python scripts/check_hopsworks.py` and report the output (see Phase 3 below). Sections below marked *(planned)* describe the
> target design, not working features.

## Headline metrics, targets and output columns

There are **6 headline metrics**, **8 prediction targets** and **9 model output columns**.
Wind direction is one target but is predicted as two columns (sin and cos), which is why the
two counts differ.

| # | Headline metric | Prediction target | Output column(s) | Task |
|---|---|---|---|---|
| 1 | AQI | AQI | `aqi` | Regression |
| 2 | Temperature | Temperature °C | `temperature_c` | Regression |
| 3 | Precipitation | Precipitation mm | `precip_mm` | Regression |
| 4 | Precipitation | Rain probability | `rain_probability` (from a rain-event label) | Classification |
| 5 | Humidity | Relative humidity % | `humidity_pct` | Regression |
| 6 | UV Index | UV Index | `uv_index` | Regression |
| 7 | Wind | Wind speed | `wind_speed_ms` | Regression |
| 8 | Wind | Wind direction | `wind_dir_sin`, `wind_dir_cos` (2 columns) | Regression |

Totals: 8 targets = 7 regression targets + 1 classification target. 9 output columns = 8
regression columns + 1 classification column. Predicted sin/cos are converted back to degrees
(`atan2`) for display. Column names are provisional until Phase 3 fixes the schema.

## Architecture *(planned)*

```
OpenWeather + AQICN (live, hourly) ─┐
Open-Meteo (historical backfill) ───┴─► feature pipeline ─► Feature Store (Parquet/SQLite local,
                                                             Hopsworks cloud)
Feature Store ─► training pipeline (daily) ─► Model Registry
Feature Store + Model Registry ─► LangGraph: Forecast → Alert → Weather Report → Drift
All logs ─► Feature Store ─► Streamlit dashboard
```

Two storage modes share one interface: **local** (Parquet + SQLite, no credentials needed)
and **cloud** (Hopsworks). Select with `AGENTWEATHER_MODE`.

## Data integrity rules

- Open-Meteo air quality is **modelled**, not station-measured. It will never be silently
  blended with AQICN station readings; every row carries a `source` column.
- No fabricated observations. Synthetic data lives in `data/synthetic/` for tests only.
- All stored timestamps are UTC. `Asia/Karachi` is used for display only.

## Setup

Requires Python 3.11+.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt  # full stack (large); see note below
cp .env.example .env                 # then fill in keys (Phase 2 onward)
python scripts/check_setup.py
python -m pytest
ruff check .
```

Phase 1 only needs `pyyaml python-dotenv tzdata pytest ruff`. The heavy packages (Hopsworks,
LangGraph, SHAP, Streamlit) are listed in `requirements.txt` but **have not been installed or
tested yet**. They are first used in later phases, and the Hopsworks version constraints are
checked in Phase 7. The deep-learning library (PyTorch or TensorFlow) is chosen in Phase 6.

## Configuration

- `config.yaml`: location, horizon, thresholds, paths (no secrets).
- `.env`: API keys and mode. Never committed. In GitHub Actions use repository Secrets.
- `src/utils/config.py` validates everything at startup (coordinates, timezone, mode,
  cloud-mode credentials).
- `src/utils/logging_utils.py` provides structured logging that masks API keys, including
  inside exception tracebacks.

## Project layout

```
app/dashboard/   Streamlit UI (Phase 9)
src/ingestion/   API clients (Phase 2-3)       src/models/       training (Phase 6)
src/features/    feature engineering (Phase 3)  src/forecasting/  inference (Phase 6-8)
src/backfill/    historical data (Phase 4)      src/agents/       LangGraph (Phase 8)
src/eda/         analysis (Phase 5)             src/monitoring/   drift + logs (Phase 8)
src/storage/     local + Hopsworks (Phase 3/7)  src/utils/        config, logging (done)
configs/ data/ models/ notebooks/ reports/ scripts/ tests/ .github/workflows/
```

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Scaffolding, config, logging | Done |
| 2 | API integrations (OpenWeather, AQICN, Open-Meteo), verify Lahore station | Done; AQICN station stale |
| 3 | Live ingestion, features, storage (local + Hopsworks), hourly GitHub Action | Code done; live run pending |
| 4 | Historical backfill and targets | Next |
| 5 | EDA | |
| 6 | Models (baseline, classical, SARIMAX, LSTM) | |
| 7 | Hopsworks | |
| 8 | LangGraph agents | |
| 9 | Dashboard | |
| 10 | CI/CD, deployment, report | |

## Phase 2: API verification

Clients live in `src/ingestion/` (`http.py`, `openweather.py`, `aqicn.py`, `openmeteo.py`).
They share one HTTP layer with timeouts, retries/backoff, `Retry-After` handling and
secret-free error messages. Provider findings are in `reports/api_findings.md`.

Run the live check with your keys in `.env`:

```bash
pip install requests pandas numpy
python scripts/verify_apis.py            # or --only openweather | aqicn | openmeteo
python scripts/verify_apis.py --set-station <uid>   # after choosing a verified Lahore station
```

It writes `reports/api_verification.md` and `.json` (secret-free). Unit tests use hand-written
fake payloads; they check parsing and failure handling, not that the real APIs match.

**Attribution/terms:** AQICN requires attribution and restricts caching/redistribution;
Open-Meteo requires crediting CAMS and Open-Meteo. See `reports/api_findings.md`.

## Phase 3: hourly ingestion and features

```
Open-Meteo weather ─┐
Open-Meteo air/UV ──┤  collect (each source independent; failures recorded, never fatal)
OpenWeather ────────┤        │
AQICN (if fresh) ───┘        ▼
                      raw_* tables (upsert)  ──►  fuse ► validate ► impute ► features
                                                         │
                         observations_hourly + features_hourly (upsert, last 72 h) + ingestion_runs
```

Run it (local mode needs only `.env` keys, no Hopsworks):

```powershell
python scripts/run_hourly.py --show     # one cycle; prints status per source and the latest rows
python scripts/check_hopsworks.py       # Hopsworks write/read round trip (needs HOPSWORKS_API_KEY)
python scripts/check_hopsworks.py --format HUDI   # same, forcing the HUDI table format
```

**Fusion (source priority, never averaged).** Model-facing columns take the first source with a
value; the winner is recorded in `<var>_source`.

| Variables | Priority | Why |
|---|---|---|
| temperature, humidity, precipitation, wind speed/direction | Open-Meteo archive, then OpenWeather | Open-Meteo is the only source with history, so training and live data use the same definition |
| `us_aqi`, `uv_index` | Open-Meteo air quality only | Only source with history; modelled (about 45 km), not a station reading |
| PM2.5, PM10, NO2, SO2, O3, CO | Open-Meteo air quality, then OpenWeather | Fallback only |

Every source also keeps its own columns (`ow_*`, `aqicn_*`) for comparison and drift checks.
AQICN is fetched every run, but a reading older than 180 minutes is ignored and logged as
`stale` (the only Lahore station found has been silent for about 660 days).

**Imputation.** The series is reindexed to a complete hourly range. Gaps of up to 3 consecutive
hours with valid values on both sides are linearly interpolated (wind direction in sin/cos
space); longer gaps stay null (no partial fill, no extrapolation). Precipitation is never
imputed. Filled values are flagged (`<var>_imputed`) and tagged `imputed_interpolation`.

**Validation.** Timestamps must be timezone-aware UTC; duplicates are dropped (latest wins);
out-of-range values become null and are counted, never clipped.

**Features** (one code path for live and backfill; every feature at hour *t* uses data up to *t*
only): cyclical hour/day-of-week/month, `is_smog_season`, wind direction sin/cos, lags
(1, 3, 6, 24 h), trailing rolling mean/std (3, 6, 24 h) and 1 h / 3 h differences for 7 key variables.
Targets (future values) are Phase 4.

**Tables** (local: `data/raw/*.parquet`, `data/processed/*.parquet`, run log in SQLite; cloud:
Hopsworks feature groups named `aw_<table>`): `raw_openweather`, `raw_openmeteo_weather`,
`raw_openmeteo_air_quality`, `raw_aqicn`, `observations_hourly`, `features_hourly`,
`ingestion_runs`. All writes are upserts on a primary key, so re-runs never duplicate rows.

**Hourly GitHub Action:** `.github/workflows/hourly_ingest.yml` (cron at minute 17, manual
dispatch, no overlapping runs). It is written but **not active**: it needs a GitHub repository
and these secrets: `OPENWEATHER_API_KEY`, `AQICN_TOKEN`, `HOPSWORKS_API_KEY` (and optionally
`HOPSWORKS_PROJECT`). It runs in cloud mode because Actions machines do not keep files between runs.

**Hopsworks table format.** Hopsworks 5.x creates feature groups in DELTA format by default, which
needs an extra library (`hops-deltalake`, possibly unavailable on Windows). If the check fails with
"delta library is not installed", set `hopsworks.time_travel_format: HUDI` in `config.yaml`. HUDI
writes start a Hopsworks job each time, so check the insert time printed by `check_hopsworks.py`:
the hourly run makes about 6 inserts.

**Phase 3 limitations**
- The newest Open-Meteo hours may be model output rather than reanalysis; EDA must compare them
  with OpenWeather before they are trusted as training data.
- Open-Meteo hours are re-fetched every run and the latest values win, so earlier (possibly
  forecast-based) versions of an hour are not kept.
- Each run reads the whole raw tables from storage; fine for weeks of data, to be revisited
  once the multi-year backfill exists.
- The Hopsworks backend and the workflow are untested until you run them.

## Data contracts for later phases

**Precipitation: confirmed zero vs assumed zero.** OpenWeather omits its `rain` field when
nothing fell, so a missing field is *not* proof of zero. The Phase 2 client reports `0.0`
with `precip_assumed_zero=True`; a reported value, including a reported `0`, has the flag
`False`. Every later phase must keep the two cases distinguishable:

1. The flag travels through raw observations, cleaned data and feature tables (never dropped).
2. Source fusion and imputation must not merge, average or overwrite it, and must not turn a
   missing precipitation value into `0`. Gaps stay null (or are filled by a documented
   strategy that records that it did so).
3. Rain-event labels and rain-probability metrics must be able to report how many positive and
   negative labels rest on assumed zeros, and EDA must show that share.
4. Open-Meteo precipitation is a modelled value, so a `0` there is a modelled zero, not an
   API-omitted one. Its `source` column keeps that distinction.

Enforced by tests in `tests/test_fusion.py`, `tests/test_imputation.py` and
`tests/test_pipeline.py`. Rule 3 is implemented as the per-run metric
`assumed_zero_share_last_24h` (stored in `ingestion_runs`); the label-level report arrives with
the labels in Phase 4.

## Known limitations

- Alert thresholds in `config.yaml` are starting points and must be reviewed.
- The Groq model name and Open-Meteo history coverage dates are unverified.
- AQICN's only found Lahore station has not updated for about 657 days, so live AQI cannot come from AQICN unless the extended probe finds another.
- Open-Meteo air quality (planned AQI/UV source) is modelled at roughly 45 km resolution, not station data.
- Open-Meteo's archive returns values for hours that have not happened yet; backfills must stop before today.


Due to my FINALS couldnt properly work on this currenlty working a little somehow on my end but still not doing much as of my Finlas are going on 
