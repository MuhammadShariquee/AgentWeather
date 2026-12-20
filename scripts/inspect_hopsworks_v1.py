"""Read-only inspection of AgentWeather Hopsworks Feature Groups, version 1."""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.utils.config import load_config
from src.utils.logging_utils import setup_logging

TABLES = (
    "raw_openmeteo_weather",
    "raw_openmeteo_air_quality",
)


def main() -> int:
    settings = load_config(env=None)
    setup_logging(level="WARNING", secrets=settings.secrets.values())

    api_key = settings.secrets.hopsworks_api_key
    if not api_key:
        print("ERROR: HOPSWORKS_API_KEY is missing.")
        return 1

    import hopsworks

    kwargs = {"api_key_value": api_key}
    if settings.hopsworks_project:
        kwargs["project"] = settings.hopsworks_project

    project = hopsworks.login(**kwargs)
    fs = project.get_feature_store()

    failed = False

    for table in TABLES:
        name = f"{settings.get('hopsworks.table_prefix', 'aw_')}{table}"

        print(f"\n{'=' * 65}")
        print(f"FEATURE GROUP: {name} | VERSION 1")

        try:
            fg = fs.get_feature_group(name=name, version=1)
            print("Primary key:", fg.primary_key)
            print("Event time:", fg.event_time)
            print("Hudi precombine key:", fg.hudi_precombine_key)
            print("Time travel format:", fg.time_travel_format)

            df = fg.read()
        except Exception as exc:
            print(f"ERROR: {type(exc).__name__}: {exc}")
            failed = True
            continue

        print("Rows:", len(df))
        print("Columns:", list(df.columns))

        if "fetched_at_utc" not in df.columns:
            print("ERROR: fetched_at_utc column is missing.")
            failed = True
            continue

        fetched = pd.to_datetime(
            df["fetched_at_utc"], utc=True, errors="coerce"
        )

        invalid = int(fetched.isna().sum())
        print("Invalid fetched_at_utc:", invalid)

        if not fetched.empty and fetched.notna().any():
            print("Fetched timestamp minimum:", fetched.min())
            print("Fetched timestamp maximum:", fetched.max())

            seq = fetched.dropna().dt.as_unit("us").astype("int64")
            print("Derived precombine_seq dtype:", seq.dtype)
            print("Derived sequence minimum:", int(seq.min()))
            print("Derived sequence maximum:", int(seq.max()))

        if invalid or df.empty:
            failed = True

        if "timestamp_utc" in df.columns:
            event = pd.to_datetime(
                df["timestamp_utc"], utc=True, errors="coerce"
            )
            print("Event timestamp minimum:", event.min())
            print("Event timestamp maximum:", event.max())

    print(f"\n{'=' * 65}")
    print("INSPECTION FAILED" if failed else "ALL READ-ONLY CHECKS PASSED")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
