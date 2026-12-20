"""Logic of scripts/check_hopsworks.py against a FAKE store (no Hopsworks involved)."""
import importlib.util
import sys
from pathlib import Path

import pandas as pd
import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "check_hopsworks.py"
spec = importlib.util.spec_from_file_location("check_hopsworks", SCRIPT)
check = importlib.util.module_from_spec(spec)
sys.modules["check_hopsworks"] = check
spec.loader.exec_module(check)


class FakeStore:
    def __init__(self, fail_on_commit=None, lose_updates=False):
        self.rows, self.commits = {}, 0
        self.fail_on_commit, self.lose_updates = fail_on_commit, lose_updates

    def upsert(self, table, df, key=None):
        self.commits += 1
        if self.fail_on_commit == self.commits:
            raise RuntimeError("HoodieUpsertException: Index 9 out of bounds for length 7")
        for row in df.to_dict("records"):
            if self.lose_updates and row["id"] in self.rows:
                continue          # a commit that "succeeds" but silently drops the update
            self.rows[row["id"]] = row["value"]
        return len(df)

    def read(self, table):
        return pd.DataFrame({"id": list(self.rows), "value": list(self.rows.values())})


def run(store, commits=4, table="connection_test_hudi"):
    return check.run_check(store, table, commits, poll_seconds=0, sleep=lambda s: None)


def test_commit_frames_contain_one_update_and_one_new_row_after_the_first():
    assert sorted(check.commit_frame(1, pd.Timestamp.now())["id"]) == [1, 2]
    second = check.commit_frame(2, pd.Timestamp.now())
    assert dict(zip(second["id"], second["value"], strict=False)) == {1: 102.0, 3: 3.0}
    third = check.commit_frame(3, pd.Timestamp.now())
    assert dict(zip(third["id"], third["value"], strict=False)) == {1: 103.0, 4: 4.0}


def test_all_commits_pass_and_row_count_grows_by_one():
    results = run(FakeStore())
    assert check.all_passed(results, 4)
    assert [r.rows_seen for r in results] == [2, 3, 4, 5]


def test_a_failing_commit_stops_the_run_and_keeps_the_error_text():
    results = run(FakeStore(fail_on_commit=3))
    assert len(results) == 3 and not check.all_passed(results, 4)
    assert "Index 9 out of bounds for length 7" in results[2].insert_error
    assert results[0].ok and results[1].ok


def test_silently_lost_updates_are_detected():
    results = run(FakeStore(lose_updates=True))
    assert not check.all_passed(results, 4)
    assert any("id 1: expected 102.0, got 1.0" in m for m in results[1].mismatches)


def test_only_disposable_tables_are_allowed():
    for production in ("features_hourly", "raw_openmeteo_weather", "ingestion_runs"):
        with pytest.raises(ValueError, match="refusing"):
            check.run_check(FakeStore(), production, 1)


def test_report_shows_verdict_and_failure_reason():
    results = run(FakeStore(fail_on_commit=2))
    text = check.render(results, 4, {"table format tested": "HUDI"}, "connection_test_hudi")
    assert "FAIL" in text and "Index 9 out of bounds" in text


def test_job_log_helper_never_raises_on_a_store_without_job_api():
    assert "could not fetch" in check.fetch_job_log(FakeStore(), "connection_test_hudi")
