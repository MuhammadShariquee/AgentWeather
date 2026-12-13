"""Run one hourly ingestion cycle: fetch, store raw, fuse, impute, build features, store.

Usage:
    python scripts/run_hourly.py          # uses AGENTWEATHER_MODE from .env (local by default)
    python scripts/run_hourly.py --show   # also print what was stored

Exit code: 0 for ok/partial, 1 if the run failed (so GitHub Actions turns red).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from src.ingestion.http import HttpClient  # noqa: E402
from src.pipelines.hourly import run_hourly  # noqa: E402
from src.storage import get_store, tables  # noqa: E402
from src.utils.config import ConfigError, load_config  # noqa: E402
from src.utils.logging_utils import setup_logging  # noqa: E402

SHOW_COLUMNS = ["timestamp_utc", "temperature_c", "humidity_pct", "precip_mm",
                "precip_assumed_zero", "wind_speed_ms", "us_aqi", "pm2_5", "uv_index"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--show", action="store_true", help="print the latest stored rows")
    args = parser.parse_args()

    try:
        settings = load_config()
    except ConfigError as exc:
        print(f"Config error: {exc}")
        return 1
    setup_logging(level=settings.get("logging.level", "INFO"),
                  json_logs=bool(settings.get("logging.json", False)),
                  secrets=settings.secrets.values())

    store = get_store(settings)
    http = HttpClient.from_settings(settings)
    print(f"Mode: {settings.mode} (store: {store.name}) | city: {settings.location.city}")
    result = run_hourly(settings, store, http)

    print(f"\nRun {result.run_id[:8]} -> {result.status.upper()}")
    for s in result.statuses:
        print(f"  {s.name:24} {s.status:8} rows={s.rows} {s.detail}")
    d = result.details
    print(f"\nRows written: {result.rows_written}")
    if "latest_observation_utc" in d:
        print(f"Latest hour: {d['latest_observation_utc']} (age {d['data_age_minutes']} min)")
        print(f"Out-of-range values nulled: {d['validation']['out_of_range'] or 'none'}")
        print(f"Imputed in last 24h: {d['imputed_last_24h'] or 'none'}")
        print(f"Assumed-zero share of precip (last 24h): {d['assumed_zero_share_last_24h']}")
    if result.error:
        print(f"\nERROR: {result.error}")

    if args.show:
        features = store.read(tables.FEATURES)
        if len(features):
            with pd.option_context("display.width", 200, "display.max_columns", 20):
                print("\nLatest rows in features_hourly "
                      f"({len(features)} rows, {features.shape[1]} columns):")
                print(features[[c for c in SHOW_COLUMNS if c in features]].tail(6).to_string())
    return 0 if result.status != "failed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
