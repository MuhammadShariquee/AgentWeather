"""Hopsworks write-path diagnostic: several commits on a DISPOSABLE feature group.

Usage:
    python scripts/check_hopsworks.py --format HUDI  --commits 4
    python scripts/check_hopsworks.py --format DELTA --commits 4

SAFETY: this only ever creates, writes and deletes feature groups named ``aw_connection_test_*``.
It refuses any other table name, so production feature groups can never be touched.

What it proves (per commit): the write returned without error, the row count is right, and the
updated row has its NEW value (a commit that "succeeds" but loses updates is reported as a failure).
On a failed HUDI commit it also tries to download the Hopsworks job's driver log, so the real
exception is printed here instead of having to be copied from the Hopsworks UI.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import re
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from src.utils.config import ConfigError, load_config  # noqa: E402
from src.utils.logging_utils import setup_logging  # noqa: E402

SAFE_PREFIX = "connection_test"
KEY = ["id"]
LOG_HINTS = re.compile(r"Exception|ERROR|Caused by|Error during|FAILED", re.I)


@dataclass
class CommitResult:
    number: int
    rows_expected: int = 0
    insert_seconds: float | None = None
    insert_error: str | None = None
    rows_seen: int | None = None
    mismatches: list[str] = field(default_factory=list)
    job_log: str | None = None

    @property
    def ok(self) -> bool:
        return (self.insert_error is None and self.rows_seen == self.rows_expected
                and not self.mismatches)


def expected_state(commit: int) -> dict[int, float]:
    """id -> value after ``commit`` commits (each later commit updates id 1 and adds one id)."""
    state = {1: 1.0, 2: 2.0}
    for k in range(2, commit + 1):
        state[1] = 100.0 + k
        state[k + 1] = float(k + 1)
    return state


def commit_frame(commit: int, now: datetime) -> pd.DataFrame:
    """Only the rows this commit adds or changes (commit 1: 2 new rows; later: 1 update + 1 new)."""
    state, before = expected_state(commit), (expected_state(commit - 1) if commit > 1 else {})
    base = pd.Timestamp("2026-12-13", tz="UTC")
    rows = [{"id": i, "timestamp_utc": base + pd.Timedelta(hours=i), "value": v,
             "flag": i % 2 == 0, "fetched_at_utc": pd.Timestamp(now)}
            for i, v in state.items() if before.get(i) != v]
    return pd.DataFrame(rows)


def verify(observed: pd.DataFrame, expected: dict[int, float]) -> list[str]:
    if observed is None or len(observed) == 0:
        return ["table is empty"]
    problems = []
    if observed["id"].duplicated().any():
        problems.append("duplicate ids")
    seen = {int(i): float(v) for i, v in zip(observed["id"], observed["value"], strict=False)}
    for i, value in expected.items():
        if i not in seen:
            problems.append(f"id {i} missing")
        elif abs(seen[i] - value) > 1e-9:
            problems.append(f"id {i}: expected {value}, got {seen[i]}")
    extra = sorted(set(seen) - set(expected))
    if extra:
        problems.append(f"unexpected ids {extra}")
    return problems


def fetch_job_log(store: Any, table: str, max_lines: int = 25) -> str | None:
    """Best effort: driver-log lines of the latest materialization job of ``table``."""
    try:
        name = f"{store._fg_name(table)}_{store._version}_offline_fg_materialization"
        job = store._project.get_jobs_api().get_job(name)
        executions = job.get_executions()
        if not executions:
            return f"(job {name} has no executions)"
        latest = max(executions, key=lambda e: e.id)
        paths = [p for p in latest.download_logs() if p]
        lines: list[str] = []
        for path in paths:
            text = Path(path).read_text(errors="replace")
            lines += [ln.strip() for ln in text.splitlines() if LOG_HINTS.search(ln)]
        shown = lines[-max_lines:] or ["(no exception lines found in the downloaded logs)"]
        return f"job {name}, execution {latest.id}:\n" + "\n".join(shown)
    except Exception as exc:  # noqa: BLE001 - diagnostics must never crash the diagnostic
        return f"(could not fetch the job log automatically: {type(exc).__name__}: {exc})"


def run_check(
    store: Any, table: str, commits: int, poll_seconds: float = 90.0, poll_every: float = 5.0,
    clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
    now_fn: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> list[CommitResult]:
    if not table.startswith(SAFE_PREFIX):
        raise ValueError(f"refusing to touch '{table}': only '{SAFE_PREFIX}*' tables are allowed")
    results: list[CommitResult] = []
    for number in range(1, commits + 1):
        expected = expected_state(number)
        result = CommitResult(number, rows_expected=len(expected))
        started = clock()
        try:
            store.upsert(table, commit_frame(number, now_fn()), key=KEY)
            result.insert_seconds = clock() - started
        except Exception as exc:  # noqa: BLE001 - the failure IS the finding
            result.insert_seconds = clock() - started
            result.insert_error = f"{type(exc).__name__}: {exc}"
            result.job_log = fetch_job_log(store, table)
            results.append(result)
            break
        deadline = clock() + poll_seconds
        while True:  # the offline store can lag behind a finished job
            observed = store.read(table)
            result.rows_seen = 0 if observed is None else len(observed)
            result.mismatches = verify(observed, expected)
            if not result.mismatches or clock() >= deadline:
                break
            sleep(poll_every)
        results.append(result)
        if not result.ok:
            break
    return results


def all_passed(results: list[CommitResult], commits: int) -> bool:
    return len(results) == commits and all(r.ok for r in results)


def environment(fmt: str, settings: Any) -> dict[str, str]:
    def version(name: str) -> str:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return "not installed"
    return {
        "python": platform.python_version(), "platform": platform.platform(),
        "hopsworks": version("hopsworks"), "hsfs": version("hsfs"),
        "hops-deltalake": version("hops-deltalake"),
        "deltalake importable": str(importlib.util.find_spec("deltalake") is not None),
        "table format tested": fmt, "feature group version": str(
            settings.get("hopsworks.feature_group_version", 1)),
        "github actions": str(os.environ.get("GITHUB_ACTIONS") == "true"),
    }


def render(results: list[CommitResult], commits: int, env: dict[str, str], table: str) -> str:
    verdict = "PASS" if all_passed(results, commits) else "FAIL"
    lines = [f"## Hopsworks write check: {verdict}", "", f"Disposable table: `{table}`", "",
             "| setting | value |", "|---|---|", *[f"| {k} | {v} |" for k, v in env.items()], "",
             "| commit | write | rows | result |", "|---|---|---|---|"]
    for r in results:
        seconds = "n/a" if r.insert_seconds is None else f"{r.insert_seconds:.1f}s"
        rows = "n/a" if r.rows_seen is None else f"{r.rows_seen}/{r.rows_expected}"
        detail = r.insert_error or ("; ".join(r.mismatches) or "ok")
        verdict_cell = f"{'PASS' if r.ok else 'FAIL'}: {detail[:200]}"
        lines.append(f"| {r.number} | {seconds} | {rows} | {verdict_cell} |")
    if len(results) < commits and (not results or results[-1].ok):
        lines.append(f"\n{commits - len(results)} commit(s) not run.")
    for r in results:
        if r.job_log:
            lines += ["", f"### Hopsworks job log for commit {r.number}", "```", r.job_log, "```"]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--format", default="HUDI", choices=["default", "HUDI", "DELTA"])
    parser.add_argument("--commits", type=int, default=4)
    parser.add_argument("--keep", action="store_true",
                        help="do not delete the test group afterwards")
    parser.add_argument("--poll-seconds", type=float, default=90.0)
    args = parser.parse_args()
    if not 1 <= args.commits <= 10:
        parser.error("--commits must be between 1 and 10")

    try:
        settings = load_config(env=None)
    except ConfigError as exc:
        print(f"Config error: {exc}")
        return 1
    setup_logging(level="INFO", secrets=settings.secrets.values())
    if not settings.secrets.hopsworks_api_key:
        print("HOPSWORKS_API_KEY is not set")
        return 1

    from src.storage.hopsworks_store import HopsworksStore

    fmt = None if args.format == "default" else args.format
    table = f"{SAFE_PREFIX}_{args.format.lower()}"
    try:
        store = HopsworksStore(
            settings.secrets.hopsworks_api_key, settings.hopsworks_project,
            str(settings.get("hopsworks.table_prefix", "aw_")),
            int(settings.get("hopsworks.feature_group_version", 1)),
            time_travel_format=fmt, wait_for_job=True)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL login: {type(exc).__name__}: {exc}")
        return 1

    def cleanup(label: str) -> None:
        try:
            store.delete_table(table)
            print(f"{label}: removed disposable table {table}")
        except Exception as exc:  # noqa: BLE001 - e.g. it did not exist
            print(f"{label}: nothing to remove ({type(exc).__name__})")

    cleanup("pre-clean")  # a leftover test group could silently use another table format
    results = run_check(store, table, args.commits, poll_seconds=args.poll_seconds)
    if not args.keep:
        cleanup("cleanup")

    report = render(results, args.commits, environment(args.format, settings), table)
    print("\n" + report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(report)
    passed = all_passed(results, args.commits)
    if not passed and os.environ.get("GITHUB_ACTIONS") == "true":
        bad = next((r for r in results if not r.ok), None)
        reason = "not all commits ran"
        if bad:
            reason = bad.insert_error or "; ".join(bad.mismatches)
        print(f"::error title=Hopsworks {args.format} check failed::{reason[:300]}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
