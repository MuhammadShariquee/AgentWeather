# AgentWeather

Agentic weather and air-quality forecasting system. It predicts six headline metrics for
**Lahore, Pakistan** over the next 24 hours (8 prediction targets, 9 model output columns), with a LangGraph agent
layer for alerts, news-style reports and drift monitoring, and a Streamlit dashboard.

> **Status: Phase 2 of 10 code complete; live API verification still pending (needs your keys).**
> The API clients exist and pass offline tests, but nothing has been run against the real APIs yet. Sections below marked *(planned)* describe the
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
| 2 | API integrations (OpenWeather, AQICN, Open-Meteo), verify Lahore station | Code done; live verification pending |
| 3 | Live ingestion, features, local storage, hourly GitHub Action | Next |
| 4 | Historical backfill and targets | |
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

Phase 3 adds tests that enforce rules 1 to 3.

## Known limitations

- Alert thresholds in `config.yaml` are starting points and must be reviewed.
- The Groq model name and Open-Meteo history coverage dates are unverified.
- Nothing has been tested against live APIs yet; see `reports/api_findings.md` for what is only documented.
