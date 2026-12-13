"""Verify the Hopsworks connection with a tiny write/read round trip.

Usage:  python scripts/check_hopsworks.py [--format default|HUDI|DELTA] [--keep]

Needs HOPSWORKS_API_KEY in .env (and HOPSWORKS_PROJECT if you have several projects).
Creates a throwaway feature group 'aw_connection_test', writes two rows, reads them back,
checks timestamps survive as UTC, then deletes it (unless --keep). Prints PASS/FAIL per step.
"""
from __future__ import annotations

import argparse
import importlib.util
import sys
import time
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from src.storage.hopsworks_store import HopsworksStore  # noqa: E402
from src.utils.config import ConfigError, load_config  # noqa: E402
from src.utils.logging_utils import setup_logging  # noqa: E402

TABLE = "connection_test"


def step(label: str, ok: bool, detail: str = "") -> bool:
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}" + (f" - {detail}" if detail else ""))
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keep", action="store_true", help="do not delete the test group")
    parser.add_argument("--format", default="default", choices=["default", "HUDI", "DELTA"],
                        help="feature group table format to test (default: library default)")
    args = parser.parse_args()
    try:
        settings = load_config(env=None)
    except ConfigError as exc:
        print(f"Config error: {exc}")
        return 1
    setup_logging(level="WARNING", secrets=settings.secrets.values())
    key = settings.secrets.hopsworks_api_key
    if not key:
        print("HOPSWORKS_API_KEY is not set in .env")
        return 1

    fmt = None if args.format == "default" else args.format
    try:
        version = metadata.version("hopsworks")
    except metadata.PackageNotFoundError:
        version = "not installed"
    print(f"Hopsworks connection check | hopsworks {version} | table format: {args.format} | "
          f"deltalake importable: {importlib.util.find_spec('deltalake') is not None}")
    try:
        store = HopsworksStore(key, settings.hopsworks_project,
                               str(settings.get("hopsworks.table_prefix", "aw_")),
                               int(settings.get("hopsworks.feature_group_version", 1)),
                               time_travel_format=fmt)
    except Exception as exc:  # noqa: BLE001
        step("login", False, f"{type(exc).__name__}: {exc}")
        return 1
    step("login + feature store", True)

    sent = pd.DataFrame({
        "id": [1, 2],
        "timestamp_utc": pd.to_datetime(["2026-12-13T00:00:00Z", "2026-12-13T01:00:00Z"]),
        "value": [1.5, 2.5], "flag": [True, False]})
    ok = True
    try:
        started = time.perf_counter()
        store.upsert(TABLE, sent, key=["id"])
        ok &= step("insert", True, f"{time.perf_counter() - started:.1f}s")
    except Exception as exc:  # noqa: BLE001
        step("insert", False, f"{type(exc).__name__}: {exc}")
        return 1

    got = pd.DataFrame()
    waited = 0.0
    for _ in range(12):  # the offline store can lag behind the insert
        got = store.read(TABLE)
        if len(got) >= 2:
            break
        time.sleep(5)
        waited += 5
    ok &= step("read back 2 rows", len(got) == 2, f"got {len(got)} after waiting {waited:.0f}s")
    if len(got) == 2:
        got = got.sort_values("id").reset_index(drop=True)
        ok &= step("values intact", got["value"].tolist() == [1.5, 2.5])
        same = (got["timestamp_utc"] == sent["timestamp_utc"]).all()
        ok &= step("timestamps preserved as UTC", bool(same), str(got["timestamp_utc"].tolist()))
    if not args.keep:
        try:
            store.delete_table(TABLE)
            step("cleanup", True)
        except Exception as exc:  # noqa: BLE001
            step("cleanup", False, f"{type(exc).__name__}: {exc}")
    print("\nALL CHECKS PASSED" if ok else "\nSOME CHECKS FAILED: paste this output back")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
