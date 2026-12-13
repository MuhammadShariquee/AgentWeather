"""Local development backend: Parquet tables + a SQLite run log. No credentials needed."""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pandas as pd

from src.storage.tables import RUNS, TABLE_KEYS


class LocalStore:
    name = "local"

    def __init__(self, raw_dir: Path, processed_dir: Path, sqlite_path: Path) -> None:
        self.raw_dir = Path(raw_dir)
        self.processed_dir = Path(processed_dir)
        self.sqlite_path = Path(sqlite_path)
        for folder in (self.raw_dir, self.processed_dir, self.sqlite_path.parent):
            folder.mkdir(parents=True, exist_ok=True)

    def _path(self, table: str) -> Path:
        folder = self.raw_dir if table.startswith("raw_") else self.processed_dir
        return folder / f"{table}.parquet"

    def read(self, table: str) -> pd.DataFrame:
        path = self._path(table)
        return pd.read_parquet(path) if path.exists() else pd.DataFrame()

    def upsert(self, table: str, df: pd.DataFrame, key: Sequence[str] | None = None) -> int:
        """Insert rows, replacing existing rows with the same key. Idempotent."""
        key = list(key or TABLE_KEYS[table])
        missing = [k for k in key if k not in df.columns]
        if missing:
            raise ValueError(f"{table}: key columns missing from data: {missing}")
        existing = self.read(table)
        combined = pd.concat([existing, df], ignore_index=True) if len(existing) else df.copy()
        combined = combined.drop_duplicates(subset=key, keep="last")
        combined = combined.sort_values(key).reset_index(drop=True)
        path = self._path(table)
        temp = path.with_suffix(".tmp")
        combined.to_parquet(temp, index=False)
        os.replace(temp, path)  # atomic: a crash never leaves a half-written table
        return len(df)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.sqlite_path)
        conn.execute(
            f"CREATE TABLE IF NOT EXISTS {RUNS} (run_id TEXT PRIMARY KEY, started_at_utc TEXT, "
            "finished_at_utc TEXT, status TEXT, details TEXT)"
        )
        return conn

    def log_run(self, record: dict[str, Any]) -> None:
        with self._connect() as conn:
            conn.execute(
                f"INSERT OR REPLACE INTO {RUNS} VALUES (?, ?, ?, ?, ?)",
                (record["run_id"], record["started_at_utc"], record["finished_at_utc"],
                 record["status"], json.dumps(record.get("details", {}), default=str)),
            )

    def read_runs(self, limit: int = 50) -> pd.DataFrame:
        with self._connect() as conn:
            return pd.read_sql_query(
                f"SELECT * FROM {RUNS} ORDER BY started_at_utc DESC LIMIT ?", conn, params=(limit,)
            )
