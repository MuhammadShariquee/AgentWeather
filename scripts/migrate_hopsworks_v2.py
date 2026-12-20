import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import hopsworks
import pandas as pd

from src.utils.config import load_config

TABLES = (
    "aw_raw_openmeteo_weather",
    "aw_raw_openmeteo_air_quality",
)

settings = load_config(env=None)
kwargs = {"api_key_value": settings.secrets.hopsworks_api_key}

if settings.hopsworks_project:
    kwargs["project"] = settings.hopsworks_project

project = hopsworks.login(**kwargs)
fs = project.get_feature_store()

for name in TABLES:
    print(f"\n{'=' * 60}\n{name}")

    groups = fs.get_feature_groups(name=name)
    versions = [fg.version for fg in groups]

    if 2 in versions:
        raise RuntimeError(
            f"{name} version 2 already exists. Refusing to overwrite."
        )

    if 1 not in versions:
        raise RuntimeError(f"{name} version 1 not found.")

    source_fg = fs.get_feature_group(name=name, version=1)
    df = source_fg.read()

    if df.empty:
        raise RuntimeError(f"{name} version 1 is empty.")

    required = {"timestamp_utc", "fetched_at_utc"}
    missing = required - set(df.columns)

    if missing:
        raise RuntimeError(f"Missing columns: {sorted(missing)}")

    if df["timestamp_utc"].duplicated().any():
        raise RuntimeError("Duplicate timestamp_utc values found.")

    fetched = pd.to_datetime(
        df["fetched_at_utc"], utc=True, errors="coerce"
    )

    if fetched.isna().any():
        raise RuntimeError("Invalid fetched_at_utc values found.")

    df["precombine_seq"] = (
        fetched.dt.as_unit("us").astype("int64")
    )

    print(f"Source rows: {len(df)}")
    print(f"Columns: {list(df.columns)}")
    print("Creating version 2...")

    target_fg = fs.create_feature_group(
        name=name,
        version=2,
        description="Migrated from version 1 with numeric Hudi precombine sequence",
        online_enabled=False,
        time_travel_format="HUDI",
        primary_key=["timestamp_utc"],
        event_time="timestamp_utc",
        hudi_precombine_key="precombine_seq",
    )

    target_fg.insert(
        df,
        write_options={"wait_for_job": True},
    )

    print("Reading version 2 back for verification...")
    copied = target_fg.read()

    if len(copied) != len(df):
        raise RuntimeError(
            f"Row count mismatch: source={len(df)}, target={len(copied)}"
        )

    if "precombine_seq" not in copied.columns:
        raise RuntimeError("precombine_seq missing from version 2.")

    if copied["precombine_seq"].isna().any():
        raise RuntimeError("Null precombine_seq found in version 2.")

    if copied["timestamp_utc"].duplicated().any():
        raise RuntimeError("Duplicate timestamps found in version 2.")

    if set(df["timestamp_utc"]) != set(copied["timestamp_utc"]):
        raise RuntimeError("Timestamp values differ after migration.")

    print(f"SUCCESS: {name} version 2 verified ({len(copied)} rows).")
    print(f"Precombine metadata: {target_fg.hudi_precombine_key}")

print("\nALL MIGRATIONS COMPLETED AND VERIFIED.")
