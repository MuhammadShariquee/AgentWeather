# Changelog

One integrated project. Each phase updates this codebase in place; nothing is split into
separate phase folders. Newest phase first.

## Phase 3 fixes after the first live run (13 Dec 2026)

**Result of the first real run:** `run_hourly.py` worked (4 sources checked, 73 hourly rows,
148 feature columns). `check_hopsworks.py` logged in but failed on insert: Hopsworks 5.x defaults
to DELTA tables, which need a library that was not installed.

**Fixed / added**
- `hopsworks.time_travel_format` (default: library choice) and `hopsworks.wait_for_job` in config.
- `check_hopsworks.py --format default|HUDI|DELTA`, prints hopsworks version, whether `deltalake`
  is importable, insert time, and read-back wait.
- Per-insert timing in the logs.
- `FutureWarning` in imputation removed.
- 6 tests for the Hopsworks adapter against a fake `hopsworks` module (97 tests total).

## Phase 3: live ingestion and features (code complete; live run pending)

**Added**
- `src/ingestion/live.py`: collects every source independently (failures recorded, never fatal);
  future Open-Meteo hours are discarded; stale AQICN readings (>180 min) are ignored and logged.
- `src/features/`: `schema.py`, `validation.py`, `fusion.py` (source priority, `<var>_source`,
  `ow_*`/`aqicn_*` columns), `imputation.py` (short gaps only, precipitation never imputed),
  `engineering.py` (time, wind, lag, rolling, difference features; no future leakage).
- `src/storage/`: `LocalStore` (Parquet + SQLite run log, atomic idempotent upserts),
  `HopsworksStore` (untested without your key), table definitions, `get_store(settings)`.
- `src/pipelines/hourly.py` and `scripts/run_hourly.py`: one idempotent hourly cycle.
- `scripts/check_hopsworks.py`: write/read/timestamp round-trip test for Hopsworks.
- `.github/workflows/hourly_ingest.yml` (not yet active) and `requirements-ingest.txt`.
- 34 tests (91 total): fusion, imputation, validation, features (including a no-leakage test),
  storage, and end-to-end pipeline runs against a fake network. Mutation-checked: deliberately
  breaking gap filling, the assumed-zero flag, lag direction and the future-hours filter makes
  tests fail.

**Modified**
- `config.yaml`: `ingestion`, `fusion`, `imputation`, `validation`, `features` sections.
- `config.py`: optional `HOPSWORKS_PROJECT`. `.env.example`: new optional line.
- README: Phase 3 section, status, roadmap, data-contract enforcement notes.
- `reports/api_findings.md`: decisions marked accepted; design choices recorded.

**Not yet done**
- No real API, Hopsworks or GitHub Actions run has happened.
- Targets and backfill (Phase 4).

## Phase 2 live verification fixes (first live run, 7 Dec 2026)

**Fixed**
- `verify_apis.py` reported a ~657-day-old AQICN station as PASS. Stale data now shows as
  `info`/`fail`; new required probe `aqicn_fresh_station_available`.
- `openmeteo_archive_uv_index` passed even though every value was null. Now `info` with counts.
- `openmeteo_archive_latest_available` now flags archive values for hours in the future.
- AQICN station distance was missing from the comparison table (search results carry coordinates).

**Added**
- AQICN discovery probes: city feed, nearest-station (geo) feed, ~110 km map box, keywords
  "Lahore"/"Pakistan"/"Punjab". `AqicnClient.feed_city`, `station_time_utc` in map results.
- UV and PM2.5 coverage check at the first available Open-Meteo air-quality date.
- Tests: stale-station regression test; fake network updated to the observed API behaviour (57 tests).

**Changed**
- `reports/api_findings.md` rewritten with live results and proposed decisions.

## Pre-Phase 3 corrections

**Fixed**
- README counted "eight model outputs" while the target table implied nine. Now stated
  explicitly everywhere: 6 headline metrics, 8 prediction targets, 9 model output columns
  (wind direction = 1 target, 2 columns: sin and cos). The only occurrences were in `README.md`.

**Added**
- README "Data contracts for later phases": confirmed zero precipitation and
  assumed-zero (field omitted by the API) must stay distinguishable through ingestion,
  fusion, imputation, features and labels. Enforced by tests in Phase 3.

## Phase 2: API integrations (code complete; live verification pending)

**Added**
- `src/ingestion/http.py`: shared HTTP layer (timeouts, retries with backoff, `Retry-After`,
  exception hierarchy, secret-free error messages).
- `src/ingestion/openweather.py`, `aqicn.py`, `openmeteo.py`: one client per data source,
  UTC timestamps, `source` column, nulls preserved.
- `src/ingestion/coverage.py`: finds the first date Open-Meteo air quality has data.
- `scripts/verify_apis.py`: live probes with your keys; writes `reports/api_verification.md/json`;
  ranks nearby AQICN stations; `--set-station <uid>` writes the chosen station to `config.yaml`.
- `reports/api_findings.md`: documented provider findings vs. unverified items, decisions pending.
- Tests: HTTP layer, three clients, coverage bisection, and an offline smoke test of the
  verification script (fake network only; does not prove real APIs behave the same).

**Modified**
- `config.yaml`: added `api.openmeteo_chunk_days`.
- `README.md`: Phase 2 section, roadmap status, limitations.

**Not yet done**
- No real API call has been made. Run `python scripts/verify_apis.py` with your keys.

## Phase 1: Foundation

**Added**
- Project layout, `config.yaml`, `.env.example`, `.gitignore`, requirements files, `pyproject.toml`.
- `src/utils/config.py` (validated settings, local/cloud mode) and `src/utils/logging_utils.py`
  (structured logging with secret redaction).
- `scripts/check_setup.py`, tests for config and logging, initial `README.md`.
