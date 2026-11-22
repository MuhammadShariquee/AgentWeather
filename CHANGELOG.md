# Changelog

One integrated project. Each phase updates this codebase in place; nothing is split into
separate phase folders. Newest phase first.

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
